"""Fast fitness of a whole population at once with PyTorch (design section 13, requirement 10).

`BatchScorer` gives the same fitness as `Evaluator.fast`, in float64, for many networks at a
time. The rail graph of each network is built on the CPU exactly as `metro.rail.rail_graph`
builds it; the shortest paths, access walks, zone-to-zone rail times and the logit run as
batched tensor operations on the device.

Shortest paths. In the graph of `station_times` a trip boards a vehicle node (a line, or a
set of common lines) at its first station, rides inside that vehicle's nodes, and changes
vehicle only by a transfer edge, which costs the boarding cost of the new vehicle plus the
transfer penalty. So the street-to-street time is a shortest path over legs: a leg s -> t
costs R[s, t] = min over vehicles v at s and t of (boarding cost of v at s + ride of v from s
to t), and each further leg adds the transfer penalty. The scorer finds

- the ride times inside each vehicle by repeated min-plus squaring of its padded node graph,
- R by a scatter-min of boarding cost + ride over all vehicles of a network,
- the closure C of (0 on the diagonal, R + transfer penalty elsewhere) by repeated min-plus
  squaring of the padded station graphs, and the station times R (min-plus) C.

This is the same model as the Dijkstra search on the CPU; only the order of the additions
differs, so the results agree to rounding. Access walks take the four nearest stations
within reach, as `access_times` does; zone pairs with no station in reach, or no rail route,
get inf rail time and so zero rail share.

The device is "cuda" or "cpu" (PyTorch on the CPU, used to check the scorer on a machine
without a GPU). Asking for "cuda" without a usable CUDA device raises `DeviceError`; the scorer
never falls back to the CPU.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
import numpy.typing as npt

from metro.evaluate import Evaluator
from metro.rail import rail_graph

if TYPE_CHECKING:
    import torch

FloatArray = npt.NDArray[np.float64]
IntArray = npt.NDArray[np.int64]

DEVICES: tuple[str, ...] = ("cuda", "cpu")
DEFAULT_MEMORY_MB = 2048.0  # working memory per batch on the device
INSTALL_HINT = "install it with `uv sync --extra gpu`"
FAR_M = 1e30  # position of padding stations, far beyond any access distance


class DeviceError(RuntimeError):
    """The requested device cannot be used."""


def import_torch() -> Any:
    """The torch module, or DeviceError with an install hint."""
    try:
        import torch
    except ImportError as exc:
        raise DeviceError(
            f"GPU scoring needs PyTorch, which is not installed; {INSTALL_HINT}"
        ) from exc
    return torch


def torch_device(device: str) -> torch.device:
    """The torch device for "cuda" or "cpu". Raises DeviceError if "cuda" is not usable."""
    if device not in DEVICES:
        raise ValueError(f"device must be one of {DEVICES}, got {device!r}")
    torch_mod = import_torch()
    if device == "cuda":
        if not torch_mod.cuda.is_available():
            raise DeviceError(
                "a CUDA GPU was requested but torch.cuda.is_available() is False "
                f"(torch {torch_mod.__version__}, built for CUDA {torch_mod.version.cuda}). "
                "Check the driver with nvidia-smi. Not falling back to the CPU."
            )
        try:
            torch_mod.ones(1, dtype=torch_mod.float64, device="cuda").add_(1).cpu()
        except RuntimeError as exc:
            raise DeviceError(
                f"a CUDA GPU was requested but a test calculation failed: {exc}"
            ) from exc
    result: torch.device = torch_mod.device(device)
    return result


@dataclass(frozen=True)
class Prepared:
    """One network's rail graph, ready for padding.

    station_xy: positions of the graph's stations (n x 2).
    vehicles: per vehicle, its node stations (local order), boarding minutes per node, and
    in-vehicle edges as (from local, to local, minutes).
    """

    station_xy: FloatArray
    vehicles: list[tuple[IntArray, FloatArray, list[tuple[int, int, float]]]]


class BatchScorer:
    """Fast fitness of many networks at once, the same as `Evaluator.fast` within rounding.

    The evaluator must have frozen car times (from `freeze` or a full baseline run) before the
    first `score`. `memory_mb` bounds the working memory of one batch on the device.
    """

    def __init__(
        self, evaluator: Evaluator, device: str, *, memory_mb: float = DEFAULT_MEMORY_MB
    ) -> None:
        self.ev = evaluator
        self.device_name = device
        self.device = torch_device(device)
        self.torch = import_torch()
        self.memory_bytes = memory_mb * 2**20
        self._fixed: dict[str, torch.Tensor] | None = None
        self._total_trips = float(evaluator.study.trips.sum())

    # ------------------------------------------------------------------ CPU side

    def prepare(self, lines: Sequence[Sequence[int]]) -> Prepared:
        """Build the network's rail graph on the CPU, as `Evaluator._rail_minutes` does."""
        p = self.ev.p
        rail_lines, node_xy, _ = self.ev._build(lines, with_s=True)
        n = node_xy.shape[0]
        graph = rail_graph(
            n,
            rail_lines,
            boarding_penalty_min=p["boarding_penalty_min"],
            transfer_penalty_min=p["transfer_penalty_min"],
        )
        groups: dict[tuple[str, tuple[int, ...]], list[int]] = {}
        for node, (_, key) in graph.vehicles.items():
            groups.setdefault(key, []).append(node)
        local: dict[int, tuple[int, int]] = {}
        stations: list[list[int]] = []
        boards: list[list[float]] = []
        edges: list[list[tuple[int, int, float]]] = []
        for g, nodes in enumerate(groups.values()):
            stations.append([])
            boards.append([])
            edges.append([])
            for j, node in enumerate(nodes):
                station = graph.vehicles[node][0]
                local[node] = (g, j)
                stations[g].append(station)
                boards[g].append(graph.edges[(station, node)])
        for (a, b), minutes in graph.edges.items():
            if a in local and b in local:
                ga, ja = local[a]
                gb, jb = local[b]
                if ga == gb and ja != jb:  # a ride; edges between vehicles are transfers
                    edges[ga].append((ja, jb, minutes))
        vehicles = [
            (np.asarray(s, dtype=np.int64), np.asarray(w, dtype=np.float64), e)
            for s, w, e in zip(stations, boards, edges, strict=True)
        ]
        return Prepared(node_xy, vehicles)

    # ------------------------------------------------------------------ device side

    def _tensor(self, array: npt.ArrayLike, dtype: Any = None) -> torch.Tensor:
        t = self.torch
        result: torch.Tensor = t.as_tensor(
            np.asarray(array), dtype=dtype or t.float64, device=self.device
        )
        return result

    def _fixed_parts(self) -> dict[str, torch.Tensor]:
        """Zone-pair data that is the same for every network, on the device, trip pairs only."""
        if self._fixed is None:
            ev = self.ev
            trips = ev.study.trips
            o, d = np.nonzero(trips > 0)
            times, constants = ev._modes(ev.frozen_car(), np.zeros_like(trips))
            fixed = {
                "o": self._tensor(o, self.torch.int64),
                "d": self._tensor(d, self.torch.int64),
                "trips": self._tensor(trips[o, d]),
                "zone_xy": self._tensor(ev.study.zone_xy),
            }
            for mode in ("walk", "cycle", "car"):
                fixed[mode] = self._tensor(times[mode][o, d] + constants[mode])
            self._fixed = fixed
        return self._fixed

    def _minplus(self, a: torch.Tensor, b: torch.Tensor) -> torch.Tensor:
        """Batched min-plus product: out[x, i, j] = min over k of a[x, i, k] + b[x, k, j]."""
        t = self.torch
        batch, rows, inner = a.shape
        cols = b.shape[2]
        out: torch.Tensor = t.full(
            (batch, rows, cols), math.inf, dtype=t.float64, device=self.device
        )
        per_k = max(1, batch * rows * cols * 8)
        step = max(1, min(inner, int(self.memory_bytes // (2 * per_k))))
        for k0 in range(0, inner, step):
            k1 = min(inner, k0 + step)
            part = (a[:, :, k0:k1, None] + b[:, None, k0:k1, :]).amin(dim=2)
            t.minimum(out, part, out=out)
        return out

    def _closure(self, a: torch.Tensor) -> torch.Tensor:
        """Shortest paths by repeated min-plus squaring; `a` must have 0 on the diagonal."""
        t = self.torch
        n = a.shape[1]
        for _ in range(max(1, math.ceil(math.log2(max(n, 2)))) + 1):
            nxt = self._minplus(a, a)
            if t.equal(nxt, a):
                return nxt
            a = nxt
        return a

    def _station_times(self, nets: Sequence[Prepared], n_max: int) -> torch.Tensor:
        """Street-to-street station minutes per network, (B, n_max, n_max), inf on the diagonal."""
        t = self.torch
        p = self.ev.p
        vehicles = [(b, v) for b, net in enumerate(nets) for v in net.vehicles]
        size = max(len(v[0]) for _, v in vehicles)
        count = len(vehicles)
        adj = np.full((count, size, size), np.inf, dtype=np.float64)
        idx = np.arange(size)
        adj[:, idx, idx] = 0.0
        station = np.full((count, size), -1, dtype=np.int64)
        board = np.full((count, size), np.inf, dtype=np.float64)
        owner = np.zeros(count, dtype=np.int64)
        for c, (b, (st, bw, edges)) in enumerate(vehicles):
            owner[c] = b
            station[c, : len(st)] = st
            board[c, : len(st)] = bw
            for i, j, w in edges:
                adj[c, i, j] = w

        # Rides inside each vehicle, in groups that fit the memory budget.
        rides = t.empty((count, size, size), dtype=t.float64, device=self.device)
        group = max(1, int(self.memory_bytes // (size**3 * 8 * 2)))
        for c0 in range(0, count, group):
            c1 = min(count, c0 + group)
            rides[c0:c1] = self._closure(self._tensor(adj[c0:c1]))

        # One leg: board a vehicle at s and ride it to t.
        st_t = self._tensor(station, t.int64)
        leg = self._tensor(board)[:, :, None] + rides
        valid = (st_t[:, :, None] >= 0) & (st_t[:, None, :] >= 0) & t.isfinite(leg)
        own = self._tensor(owner, t.int64)[:, None, None]
        flat = (own * n_max + st_t[:, :, None]) * n_max + st_t[:, None, :]
        batch = len(nets)
        legs = t.full((batch * n_max * n_max,), math.inf, dtype=t.float64, device=self.device)
        legs.scatter_reduce_(0, flat[valid], leg[valid], reduce="amin", include_self=True)
        legs = legs.view(batch, n_max, n_max)

        # Any number of further legs, each after a transfer.
        diag = t.arange(n_max, device=self.device)
        chain = legs + p["transfer_penalty_min"]
        chain[:, diag, diag] = 0.0
        times = self._minplus(legs, self._closure(chain))
        times[:, diag, diag] = math.inf  # boarding and alighting at one station is no trip
        return times

    def _score_batch(self, nets: Sequence[Prepared]) -> list[float]:
        t = self.torch
        p = self.ev.p
        fixed = self._fixed_parts()
        batch = len(nets)
        n_max = max(net.station_xy.shape[0] for net in nets)
        xy = np.full((batch, max(n_max, 1), 2), FAR_M, dtype=np.float64)
        for b, net in enumerate(nets):
            xy[b, : net.station_xy.shape[0]] = net.station_xy
        n_max = xy.shape[1]
        if all(not net.vehicles for net in nets):
            stations = t.full((batch, n_max, n_max), math.inf, dtype=t.float64, device=self.device)
        else:
            stations = self._station_times(nets, n_max)

        # Access walks: the four nearest stations within reach, as `access_times`.
        zone = fixed["zone_xy"]
        node = self._tensor(xy)
        dist = t.hypot(
            zone[None, :, None, 0] - node[:, None, :, 0],
            zone[None, :, None, 1] - node[:, None, :, 1],
        )
        k = min(4, n_max)
        near_m, near = t.topk(dist, k, dim=2, largest=False, sorted=True)
        walk_m = t.sqrt(near_m**2 + p["station_offset_m"] ** 2) * p["walk_detour_factor"]
        minutes = walk_m / (p["walk_kmh"] * 1000 / 60)
        access = t.where(near_m <= p["max_access_m"], minutes, math.inf)

        # Zone-to-zone rail minutes over the trip pairs, as `zone_times`.
        o, d = fixed["o"], fixed["d"]
        flat = stations.reshape(batch, n_max * n_max)
        rail = t.full((batch, o.shape[0]), math.inf, dtype=t.float64, device=self.device)
        near_o = [near[:, o, a] * n_max for a in range(k)]
        near_d = [near[:, d, b] for b in range(k)]
        acc_o = [access[:, o, a] for a in range(k)]
        acc_d = [access[:, d, b] for b in range(k)]
        for a in range(k):
            for b in range(k):
                total = t.gather(flat, 1, near_o[a] + near_d[b])
                total.add_(acc_o[a]).add_(acc_d[b])
                t.minimum(rail, total, out=rail)

        # Logit perceived time, as `shares_and_perceived_time`.
        theta = p["theta"]
        names = ("walk", "cycle", "car")
        stacked = [fixed[m].expand(batch, -1) for m in names] + [rail + 0.0]
        finite = [t.isfinite(c) for c in stacked]
        has = finite[0] | finite[1] | finite[2] | finite[3]
        best = stacked[0].where(finite[0], math.inf)
        for c, f in zip(stacked[1:], finite[1:], strict=True):
            best = t.minimum(best, c.where(f, math.inf))
        best = best.where(has, 0.0)
        total_w = t.zeros_like(best)
        for c, f in zip(stacked, finite, strict=True):
            total_w = total_w + t.where(f, t.exp(-theta * (c - best)), 0.0)
        log_total = t.log(total_w.where(has, 1.0))
        w = t.where(has, best - log_total / theta, math.inf)
        fitness = (fixed["trips"][None, :] * w).sum(dim=1) / self._total_trips
        values: list[float] = fitness.cpu().numpy().astype(np.float64).tolist()
        return values

    def _batch_size(self, n_max: int) -> int:
        """Networks per batch so that the largest tensors fit the memory budget."""
        pairs = int((self.ev.study.trips > 0).sum())
        zones = self.ev.study.zone_xy.shape[0]
        per_net = 8 * (12 * pairs + 3 * zones * max(n_max, 1) + 6 * max(n_max, 1) ** 2)
        return max(1, int(self.memory_bytes // per_net))

    def score(self, networks: Sequence[Sequence[Sequence[int]]]) -> list[float]:
        """Fast fitness of each network, in minutes, in input order."""
        if self.ev.study.trips.sum() <= 0:
            raise ValueError("no trips to evaluate")
        prepared = [self.prepare(net) for net in networks]
        if not prepared:
            return []
        n_max = max(net.station_xy.shape[0] for net in prepared)
        size = self._batch_size(n_max)
        out: list[float] = []
        with self.torch.no_grad():
            for b0 in range(0, len(prepared), size):
                out += self._score_batch(prepared[b0 : b0 + size])
        return out
