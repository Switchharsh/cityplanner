"""Fitness of a metro network: fast and full evaluation (design sections 4, 5, 6).

A network is a list of U-Bahn lines. Each line is a list of candidate ids in running order.
The S-Bahn is fixed and present in every network. `Evaluator.full` repeats mode choice and road
assignment until the mode shares settle. `Evaluator.fast` keeps the car times that the baseline's
full solution gave, so it only rebuilds rail times and mode shares.
"""

from __future__ import annotations

import json
import os
import statistics
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from metro.city import City
from metro.cost import NetworkCost, network_cost
from metro.demand import estimate_demand
from metro.modes import shares_and_perceived_time
from metro.rail import RailLine, access_times, station_times, zone_times
from metro.roads import Assignment, Network, all_or_nothing, assign, network_from_snapshot, od_times
from metro.snapshot import DEFAULT_CRS, load_config, metres, param, snapshot_crs

FloatArray = npt.NDArray[np.float64]
IntArray = npt.NDArray[np.int64]

MODES: tuple[str, ...] = ("walk", "cycle", "car", "rail")
MODE_SHARE_TOL = 1e-3  # largest change of any mode share over a trip pair, to stop
ROAD_GAP_TARGET = 1e-3  # relative gap of each road assignment
MAX_MODE_ITERATIONS = 100
STOP_MATCH_M = 500.0  # max distance from an edge end to its station; the spacing minimum

PARAMETERS: tuple[str, ...] = (
    "theta",
    "walk_kmh",
    "cycle_kmh",
    "car_constant_min",
    "cycle_constant_min",
    "car_occupancy",
    "max_access_m",
    "station_offset_m",
    "walk_detour_factor",
    "ubahn_speed_kmh",
    "ubahn_dwell_s",
    "ubahn_headway_min",
    "sbahn_speed_kmh",
    "sbahn_dwell_s",
    "sbahn_headway_min",
    "boarding_penalty_min",
    "transfer_penalty_min",
    "interchange_radius_m",
    "car_peak_time_factor",
)


@dataclass(frozen=True)
class SLine:
    """An S-Bahn line: station indices into `Study.s_xy` in running order, and track metres."""

    stations: tuple[int, ...]
    track_m: tuple[float, ...]


@dataclass(frozen=True, eq=False)
class Study:
    """Everything the evaluator reads from the data. Positions: metres, snapshot projection."""

    zone_xy: FloatArray  # n x 2
    zone_nodes: IntArray  # road node of each zone
    straight_km: FloatArray  # n x n, straight-line km
    trips: FloatArray  # n x n, trips in the peak hour, zero on the diagonal
    network: Network  # road network with the no-through rule
    candidate_xy: FloatArray  # m x 2, indexed by candidate id
    s_xy: FloatArray  # k x 2, S-Bahn stations
    s_lines: tuple[SLine, ...]
    real_u_lines: tuple[tuple[int, ...], ...]  # real U-Bahn lines as candidate ids
    real_shared_stations: int  # stations in rail.json that lie on both a U and an S line

    @classmethod
    def load(cls, snapshot_path: Path, rail_path: Path, config: Mapping[str, Any]) -> Study:
        snap = json.loads(snapshot_path.read_text(encoding="utf-8"))
        zones = sorted(snap["zones"], key=lambda zone: int(zone["id"]))
        n = len(zones)
        if [int(zone["id"]) for zone in zones] != list(range(n)):
            raise ValueError("zone ids must run from 0 to n-1")
        network_doc = snap["network"]
        road_nodes = int(network_doc["n_road_nodes"])
        if len(network_doc["nodes"]) != road_nodes + n:
            raise ValueError("zone nodes must follow the road nodes, one per zone")
        zone_nodes = road_nodes + np.arange(n, dtype=np.int64)
        crs = snapshot_crs(snap)
        zone_xy = np.asarray(
            metres([(float(z["lon"]), float(z["lat"])) for z in zones], crs), dtype=np.float64
        ).reshape(-1, 2)
        diff = zone_xy[:, None, :] - zone_xy[None, :, :]
        straight_km = np.hypot(diff[..., 0], diff[..., 1]) / 1000.0
        trips = estimate_demand(snapshot_path, config).trips

        cands = sorted(snap["candidates"], key=lambda cand: int(cand["id"]))
        if [int(cand["id"]) for cand in cands] != list(range(len(cands))):
            raise ValueError("candidate ids must run from 0 to m-1")
        candidate_xy = np.asarray(
            metres([(float(c["lon"]), float(c["lat"])) for c in cands], crs), dtype=np.float64
        ).reshape(-1, 2)

        rail = json.loads(rail_path.read_text(encoding="utf-8"))
        stations = {int(s["id"]): s for s in rail["stations"]}
        station_ids = list(stations)
        station_xy_list = metres(
            [(float(stations[i]["lon"]), float(stations[i]["lat"])) for i in station_ids], crs
        )
        xy_by_id = dict(zip(station_ids, station_xy_list, strict=True))

        s_index: dict[int, int] = {}
        s_lines: list[SLine] = []
        real_u: list[tuple[int, ...]] = []
        for line in rail["lines"]:
            if line["system"] not in ("S", "U"):
                raise ValueError(f"line {line['ref']} has unknown system {line['system']!r}")
            services = _running_orders(
                str(line["ref"]),
                [int(x) for x in line["stations"]],
                xy_by_id,
                line["edges"],
                crs,
            )
            for ids, tracks in services:
                if line["system"] == "S":
                    for sid in ids:
                        s_index.setdefault(sid, len(s_index))
                    s_lines.append(SLine(tuple(s_index[sid] for sid in ids), tracks))
                    continue
                cand_ids: list[int] = []
                for sid in ids:
                    cid = stations[sid].get("candidate_id")
                    if cid is None:
                        raise ValueError(f"U-Bahn station {sid} has no candidate_id")
                    cand = int(cid)
                    if not 0 <= cand < len(cands):
                        raise ValueError(f"candidate id {cand} out of range")
                    if not cand_ids or cand_ids[-1] != cand:
                        cand_ids.append(cand)
                real_u.append(tuple(cand_ids))

        u_refs = {str(x["ref"]) for x in rail["lines"] if x["system"] == "U"}
        s_refs = {str(x["ref"]) for x in rail["lines"] if x["system"] == "S"}
        shared = sum(
            1 for s in stations.values() if set(s["lines"]) & u_refs and set(s["lines"]) & s_refs
        )
        s_xy = np.asarray([xy_by_id[sid] for sid in s_index], dtype=np.float64).reshape(-1, 2)
        return cls(
            zone_xy=zone_xy,
            zone_nodes=zone_nodes,
            straight_km=straight_km,
            trips=np.asarray(trips, dtype=np.float64),
            network=network_from_snapshot(
                network_doc, peak_time_factor=param(config, "car_peak_time_factor")
            ),
            candidate_xy=candidate_xy,
            s_xy=s_xy,
            s_lines=tuple(s_lines),
            real_u_lines=tuple(real_u),
            real_shared_stations=shared,
        )


Graph = tuple[dict[tuple[int, int], float], dict[int, list[int]]]
Service = tuple[list[int], tuple[float, ...]]


def _line_graph(
    ref: str,
    station_ids: list[int],
    xy_by_id: Mapping[int, tuple[float, float]],
    edges: list[dict[str, Any]],
    crs: str,
) -> Graph:
    """Track metres per station pair, and neighbours, by index into station_ids.

    Each edge joins the stations nearest to its two path ends.
    """
    n = len(station_ids)
    xy = np.asarray([xy_by_id[sid] for sid in station_ids], dtype=np.float64)
    track: dict[tuple[int, int], float] = {}
    adjacent: dict[int, list[int]] = {i: [] for i in range(n)}
    for edge in edges:
        path = metres([(float(p[0]), float(p[1])) for p in edge["path"]], crs)
        ends: list[int] = []
        for point in (path[0], path[-1]):
            dist = np.hypot(xy[:, 0] - point[0], xy[:, 1] - point[1])
            near = int(np.argmin(dist))
            if dist[near] > STOP_MATCH_M:
                raise ValueError(f"{ref}: edge end is {dist[near]:.0f} m from every station")
            ends.append(near)
        a, b = ends
        if a == b:
            raise ValueError(f"{ref}: edge joins a station to itself")
        key = (min(a, b), max(a, b))
        if key in track:
            raise ValueError(f"{ref}: two edges join the same stations")
        track[key] = float(edge["track_m"])
        adjacent[a].append(b)
        adjacent[b].append(a)
    return track, adjacent


def _tracks(track: Mapping[tuple[int, int], float], order: Sequence[int]) -> tuple[float, ...]:
    return tuple(track[(min(a, b), max(a, b))] for a, b in zip(order, order[1:], strict=False))


def _running_order(
    ref: str,
    station_ids: list[int],
    xy_by_id: Mapping[int, tuple[float, float]],
    edges: list[dict[str, Any]],
    crs: str = DEFAULT_CRS,
) -> tuple[list[int], tuple[float, ...]]:
    """Station ids in running order, and track metres between neighbours, from the edge list.

    rail.json lists the stations of a line in an order that is not the running order. The
    edges form the running order: each edge joins the stations nearest to its two path ends.
    """
    n = len(station_ids)
    if n < 2:
        raise ValueError(f"{ref}: a line needs at least two stations")
    if len(edges) != n - 1:
        raise ValueError(f"{ref}: expected {n - 1} edges for {n} stations, got {len(edges)}")
    track, adjacent = _line_graph(ref, station_ids, xy_by_id, edges, crs)
    ends_of_line = [i for i in range(n) if len(adjacent[i]) == 1]
    if len(ends_of_line) != 2:
        raise ValueError(f"{ref}: edges do not form a single chain")
    order = [ends_of_line[0]]
    prev = -1
    while True:
        nxt = [j for j in adjacent[order[-1]] if j != prev]
        if not nxt:
            break
        prev = order[-1]
        order.append(nxt[0])
    if len(order) != n:
        raise ValueError(f"{ref}: edges do not reach every station")
    return [station_ids[i] for i in order], _tracks(track, order)


def _components(n: int, adjacent: Mapping[int, list[int]]) -> list[list[int]]:
    seen: set[int] = set()
    parts: list[list[int]] = []
    for start in range(n):
        if start in seen:
            continue
        seen.add(start)
        part, stack = [], [start]
        while stack:
            u = stack.pop()
            part.append(u)
            for v in adjacent[u]:
                if v not in seen:
                    seen.add(v)
                    stack.append(v)
        parts.append(sorted(part))
    return parts


def _euler_trail(part: Sequence[int], adjacent: Mapping[int, list[int]]) -> list[int]:
    """A trail over every edge of the part once (Hierholzer), from the lowest odd station."""
    odd = [u for u in part if len(adjacent[u]) % 2 == 1]
    left = {u: sorted(adjacent[u]) for u in part}
    stack, trail = [odd[0] if odd else part[0]], []
    while stack:
        u = stack[-1]
        if left[u]:
            v = left[u].pop(0)
            left[v].remove(u)
            stack.append(v)
        else:
            trail.append(stack.pop())
    return trail[::-1]


def _tree_path(
    track: Mapping[tuple[int, int], float], adjacent: Mapping[int, list[int]], a: int
) -> dict[int, tuple[float, list[int]]]:
    """Track metres and station path from `a` to every station of its tree."""
    out: dict[int, tuple[float, list[int]]] = {a: (0.0, [a])}
    stack = [a]
    while stack:
        u = stack.pop()
        dist, path = out[u]
        for v in sorted(adjacent[u]):
            if v not in out:
                out[v] = (dist + track[(min(u, v), max(u, v))], [*path, v])
                stack.append(v)
    return out


def _running_orders(
    ref: str,
    station_ids: list[int],
    xy_by_id: Mapping[int, tuple[float, float]],
    edges: list[dict[str, Any]],
    crs: str = DEFAULT_CRS,
) -> list[Service]:
    """The services of a line: station ids in running order and track metres, per service.

    A chain is one service, as `_running_order` gives it. Otherwise each connected part of the
    edges gives its own services (a line cut twice by the study box has two parts):

    - a chain: one service;
    - a ring, or a ring with one tail (no or two stations with an odd number of edges): one
      service over every edge once; the station where it closes appears twice;
    - a tree with branches: the longest leaf-to-leaf path by track, then for every other
      leaf the path to the leaf farthest from it. Branches share the trunk as separate
      services, each with the line's headway.

    A station without an edge, or any other shape, raises ValueError.
    """
    n = len(station_ids)
    if n < 2:
        raise ValueError(f"{ref}: a line needs at least two stations")
    if len(edges) == n - 1:
        try:
            return [_running_order(ref, station_ids, xy_by_id, edges, crs)]
        except ValueError:
            pass  # a tree with branches, or a chain plus a ring: handled below
    track, adjacent = _line_graph(ref, station_ids, xy_by_id, edges, crs)
    services: list[Service] = []
    for part in _components(n, adjacent):
        if len(part) == 1:
            raise ValueError(f"{ref}: station {station_ids[part[0]]} has no edge on the line")
        n_edges = sum(len(adjacent[u]) for u in part) // 2
        odd = [u for u in part if len(adjacent[u]) % 2 == 1]
        if n_edges == len(part) - 1:
            leaves = [u for u in part if len(adjacent[u]) == 1]
            paths = {u: _tree_path(track, adjacent, u) for u in leaves}
            first = max(
                ((a, b) for a in leaves for b in leaves if a < b),
                key=lambda ab: (paths[ab[0]][ab[1]][0], -ab[0], -ab[1]),
            )
            orders = [paths[first[0]][first[1]][1]]
            for leaf in leaves:
                if leaf in first:
                    continue
                far = max((b for b in leaves if b != leaf), key=lambda b: (paths[leaf][b][0], -b))
                orders.append(paths[leaf][far][1])
        elif len(odd) in (0, 2):
            orders = [_euler_trail(part, adjacent)]
        else:
            raise ValueError(
                f"{ref}: a part with {len(part)} stations and {n_edges} edges is neither a "
                "tree nor a single trail"
            )
        services += [([station_ids[i] for i in o], _tracks(track, o)) for o in orders]
    return services


@dataclass(frozen=True, eq=False)
class Result:
    fitness: float  # trip-weighted mean perceived time W, minutes; lower is better
    mean_time_min: float  # trip-weighted mean of the chosen mode's time, minutes
    shares: dict[str, float]  # trip-weighted mode shares
    pair_shares: dict[str, FloatArray]  # per zone pair, n x n
    iterations: int  # mode-choice iterations; 0 for fast
    road_gap: float | None  # relative gap of the last road assignment; None for fast
    link_flows: FloatArray | None  # None for fast
    car_times: FloatArray  # n x n, car minutes between zones
    share_change: float | None  # last change of the trip-weighted mode shares; None for fast
    pair_share_change: float | None  # last largest change over zone pairs; a diagnostic only


def _od_demand(nodes: IntArray, matrix: FloatArray) -> dict[tuple[int, int], float]:
    rows, cols = np.nonzero(matrix > 0)
    return {
        (int(nodes[i]), int(nodes[j])): float(matrix[i, j])
        for i, j in zip(rows.tolist(), cols.tolist(), strict=True)
    }


class Evaluator:
    """Fitness of networks on one study. Build once; `fast` needs `freeze` or a `full` run first."""

    def __init__(self, study: Study, config: Mapping[str, Any]) -> None:
        self.study = study
        self.p: dict[str, float] = {name: param(config, name) for name in PARAMETERS}
        self._walk_min = study.straight_km * self.p["walk_detour_factor"] / self.p["walk_kmh"] * 60
        self._cycle_min = (
            study.straight_km * self.p["walk_detour_factor"] / self.p["cycle_kmh"] * 60
        )
        self.cand_station = _nearest_station(
            study.candidate_xy, study.s_xy, self.p["interchange_radius_m"]
        )
        self._frozen_car: FloatArray | None = None

    def freeze(self, car_times: FloatArray) -> None:
        """Use these car minutes in every later `fast` call."""
        self._frozen_car = np.asarray(car_times, dtype=np.float64)

    def _build(
        self, lines: Sequence[Sequence[int]], *, with_s: bool
    ) -> tuple[list[RailLine], FloatArray, set[int]]:
        """Rail lines on graph nodes, node positions, and the S stations that U stops merged into.

        A U candidate within `interchange_radius_m` of an S station is that station's node, and
        then its position is the station's. Other candidates are their own nodes. Consecutive
        stops on one node collapse into one stop. Track lengths are straight-line metres
        between neighbouring node positions.
        """
        st = self.study
        p = self.p
        n_s = st.s_xy.shape[0]
        index: dict[int, int] = {}
        node_xy: list[tuple[float, float]] = []

        def node(raw: int, xy: tuple[float, float]) -> int:
            if raw not in index:
                index[raw] = len(node_xy)
                node_xy.append(xy)
            return index[raw]

        rail_lines: list[RailLine] = []
        merged: set[int] = set()
        if with_s:
            for s_line in st.s_lines:
                ids = tuple(
                    node(s, (float(st.s_xy[s, 0]), float(st.s_xy[s, 1]))) for s in s_line.stations
                )
                rail_lines.append(
                    RailLine(
                        ids,
                        s_line.track_m,
                        speed_kmh=p["sbahn_speed_kmh"],
                        dwell_s=p["sbahn_dwell_s"],
                        headway_min=p["sbahn_headway_min"],
                    )
                )
        n_cand = st.candidate_xy.shape[0]
        for chain in lines:
            kept: list[tuple[int, tuple[float, float]]] = []
            for c in chain:
                if not 0 <= c < n_cand:
                    raise ValueError(f"candidate id {c} out of range")
                s = int(self.cand_station[c])
                if s >= 0:
                    raw = s
                    xy = (float(st.s_xy[s, 0]), float(st.s_xy[s, 1]))
                else:
                    raw = n_s + c
                    xy = (float(st.candidate_xy[c, 0]), float(st.candidate_xy[c, 1]))
                if kept and kept[-1][0] == raw:
                    continue
                kept.append((raw, xy))
            if len(kept) < 2:
                continue  # a line on one node carries no trips
            merged.update(raw for raw, _ in kept if raw < n_s)
            ids = tuple(node(raw, xy) for raw, xy in kept)
            pos = [xy for _, xy in kept]
            track = tuple(
                float(np.hypot(b[0] - a[0], b[1] - a[1]))
                for a, b in zip(pos, pos[1:], strict=False)
            )
            rail_lines.append(
                RailLine(
                    ids,
                    track,
                    speed_kmh=p["ubahn_speed_kmh"],
                    dwell_s=p["ubahn_dwell_s"],
                    headway_min=p["ubahn_headway_min"],
                )
            )
        return rail_lines, np.asarray(node_xy, dtype=np.float64).reshape(-1, 2), merged

    def _rail_minutes(self, lines: Sequence[Sequence[int]]) -> FloatArray:
        """Zone-to-zone rail minutes, inf where no station is in reach or no route exists."""
        rail_lines, node_xy, _ = self._build(lines, with_s=True)
        p = self.p
        stations = station_times(
            node_xy.shape[0],
            rail_lines,
            boarding_penalty_min=p["boarding_penalty_min"],
            transfer_penalty_min=p["transfer_penalty_min"],
        )
        access = access_times(
            self.study.zone_xy,
            node_xy,
            max_access_m=p["max_access_m"],
            walk_kmh=p["walk_kmh"],
            station_offset_m=p["station_offset_m"],
            detour_factor=p["walk_detour_factor"],
        )
        # A zone with no station in reach has inf rail time to every zone, so only zones with
        # access need the zone-pair search. The result is the same as searching all zones.
        n = access.shape[0]
        active = np.flatnonzero(np.isfinite(access).any(axis=1))
        out = np.full((n, n), np.inf, dtype=np.float64)
        if active.size:
            out[np.ix_(active, active)] = zone_times(access[active], stations)
        return out

    def _modes(
        self, car: FloatArray, rail: FloatArray
    ) -> tuple[dict[str, FloatArray], dict[str, float]]:
        times = {"walk": self._walk_min, "cycle": self._cycle_min, "car": car, "rail": rail}
        constants = {
            "walk": 0.0,
            "cycle": self.p["cycle_constant_min"],
            "car": self.p["car_constant_min"],
            "rail": 0.0,
        }
        return times, constants

    def _evaluate_modes(
        self, car: FloatArray, rail: FloatArray
    ) -> tuple[dict[str, FloatArray], FloatArray]:
        """Mode shares per zone pair, and perceived time W per zone pair."""
        times, constants = self._modes(car, rail)
        return shares_and_perceived_time(times, constants, theta=self.p["theta"])

    def _result(
        self,
        car: FloatArray,
        rail: FloatArray,
        sh: dict[str, FloatArray],
        w: FloatArray,
        *,
        iterations: int,
        road_gap: float | None,
        link_flows: FloatArray | None,
        share_change: float | None = None,
        pair_share_change: float | None = None,
    ) -> Result:
        trips = self.study.trips
        total = float(trips.sum())
        if total <= 0:
            raise ValueError("no trips to evaluate")
        times, _ = self._modes(car, rail)
        fitness = float(np.where(trips > 0, trips * w, 0.0).sum() / total)
        chosen = np.zeros_like(trips)
        for mode in MODES:
            # Unreachable modes have share 0, so their inf time adds nothing.
            chosen += sh[mode] * np.where(np.isfinite(times[mode]), times[mode], 0.0)
        mean_time = float((trips * chosen).sum() / total)
        return Result(
            fitness=fitness,
            mean_time_min=mean_time,
            shares={mode: float((trips * sh[mode]).sum() / total) for mode in MODES},
            pair_shares=sh,
            iterations=iterations,
            road_gap=road_gap,
            link_flows=link_flows,
            car_times=car,
            share_change=share_change,
            pair_share_change=pair_share_change,
        )

    def full(self, lines: Sequence[Sequence[int]]) -> Result:
        """Mode choice and road assignment, repeated until the mode shares settle.

        Stops when the trip-weighted share of every mode changes by less than
        `MODE_SHARE_TOL` between two iterations. Car demand is averaged over iterations
        (method of successive averages), and each iteration solves user equilibrium for the
        averaged demand. Raises when the shares do not settle within `MAX_MODE_ITERATIONS`.
        """
        st = self.study
        net = st.network
        rail = self._rail_minutes(lines)
        car = od_times(net, net.free_flow_time, st.zone_nodes, st.zone_nodes)
        sh, _ = self._evaluate_modes(car, rail)
        mask = st.trips > 0
        dbar: FloatArray | None = None
        prev: Assignment | None = None
        change = float("inf")
        for k in range(1, MAX_MODE_ITERATIONS + 1):
            vehicles = st.trips * sh["car"] / self.p["car_occupancy"]
            dbar = vehicles if dbar is None else dbar + (vehicles - dbar) / k
            start = None
            if prev is not None:
                # Feasible for the averaged demand by linearity: the previous equilibrium
                # carries (k-1)/k of it, and the new demand loaded at previous times carries 1/k.
                loaded = all_or_nothing(net, _od_demand(st.zone_nodes, vehicles), prev.times)
                start = prev.flows * (1.0 - 1.0 / k) + loaded / k
            ass = assign(
                net,
                _od_demand(st.zone_nodes, dbar),
                gap_target=ROAD_GAP_TARGET,
                initial_flows=start,
            )
            prev = ass
            car_new = od_times(net, ass.times, st.zone_nodes, st.zone_nodes)
            sh_new, w_new = self._evaluate_modes(car_new, rail)
            old_total = self._aggregate(sh)
            new_total = self._aggregate(sh_new)
            change = max(abs(new_total[m] - old_total[m]) for m in MODES)
            pair_change = max(float(np.abs(sh[m] - sh_new[m])[mask].max()) for m in MODES)
            car, sh = car_new, sh_new
            if change < MODE_SHARE_TOL:
                return self._result(
                    car,
                    rail,
                    sh,
                    w_new,
                    iterations=k,
                    road_gap=ass.gap,
                    link_flows=ass.flows,
                    share_change=change,
                    pair_share_change=pair_change,
                )
        raise RuntimeError(
            f"mode shares did not settle in {MAX_MODE_ITERATIONS} iterations "
            f"(last change {change:.3g}, tolerance {MODE_SHARE_TOL})"
        )

    def _aggregate(self, sh: dict[str, FloatArray]) -> dict[str, float]:
        """Trip-weighted share of each mode over the whole study."""
        trips = self.study.trips
        total = float(trips.sum())
        return {mode: float((trips * sh[mode]).sum() / total) for mode in MODES}

    def frozen_car(self) -> FloatArray:
        """Car minutes used by `fast`: from `freeze`, or else from a full baseline run."""
        if self._frozen_car is None:
            self.freeze(self.full([]).car_times)
        assert self._frozen_car is not None
        return self._frozen_car

    def fast(self, lines: Sequence[Sequence[int]]) -> Result:
        """Fitness with car times frozen at the baseline's full solution. No road assignment."""
        car = self.frozen_car()
        rail = self._rail_minutes(lines)
        sh, w = self._evaluate_modes(car, rail)
        return self._result(car, rail, sh, w, iterations=0, road_gap=None, link_flows=None)

    def u_cost(self, lines: Sequence[Sequence[int]]) -> NetworkCost:
        """Build cost of the U-Bahn lines alone (design section 6)."""
        rail_lines, _, _ = self._build(lines, with_s=False)
        return network_cost(rail_lines)

    def interchanges(self, lines: Sequence[Sequence[int]]) -> int:
        """Number of S-Bahn stations that at least one U-Bahn stop of these lines merges into."""
        _, _, merged = self._build(lines, with_s=False)
        return len(merged)


def _nearest_station(candidate_xy: FloatArray, s_xy: FloatArray, radius_m: float) -> IntArray:
    """Index of the nearest S-Bahn station within radius_m for each candidate, or -1."""
    if s_xy.shape[0] == 0:
        return np.full(candidate_xy.shape[0], -1, dtype=np.int64)
    diff = candidate_xy[:, None, :] - s_xy[None, :, :]
    dist = np.hypot(diff[..., 0], diff[..., 1])
    nearest = np.argmin(dist, axis=1).astype(np.int64)
    close = dist[np.arange(candidate_xy.shape[0]), nearest] <= radius_m
    return np.where(close, nearest, -1)


def _summary(result: Result) -> dict[str, Any]:
    return {
        "fitness_min": result.fitness,
        "mean_time_min": result.mean_time_min,
        "shares": result.shares,
        "iterations": result.iterations,
        "road_gap": result.road_gap,
    }


_JOB_EVALUATOR: dict[str, Evaluator] = {}


def _init_job(snapshot_path: str, rail_path: str, config: dict[str, Any]) -> None:
    study = Study.load(Path(snapshot_path), Path(rail_path), config)
    _JOB_EVALUATOR["ev"] = Evaluator(study, config)


def _full_job(lines: list[list[int]]) -> tuple[dict[str, Any], FloatArray]:
    """One full evaluation in a worker process. Returns its summary and its car times."""
    start = time.perf_counter()
    result = _JOB_EVALUATOR["ev"].full(lines)
    summary = {**_summary(result), "seconds": time.perf_counter() - start}
    return summary, result.car_times


def _median_ms(fn: Any, runs: int) -> float:
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        times.append((time.perf_counter() - start) * 1000.0)
    return float(statistics.median(times))


def build_report(city: City) -> dict[str, Any]:
    """Full evaluation of the baseline and the real network, and timing of the fast path.

    The two full evaluations run in separate spawned processes with one BLAS thread each.
    """
    config = load_config(city.config_path)
    snap_path = city.snapshot_path
    rail_path = city.rail_path
    study = Study.load(snap_path, rail_path, config)
    ev = Evaluator(study, config)
    real = [list(line) for line in study.real_u_lines]

    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    with ProcessPoolExecutor(
        max_workers=2,
        mp_context=get_context("spawn"),
        initializer=_init_job,
        initargs=(str(snap_path), str(rail_path), dict(config)),
    ) as pool:
        base_future = pool.submit(_full_job, [])
        real_future = pool.submit(_full_job, real)
        base_summary, base_car = base_future.result()
        real_summary, _ = real_future.result()

    ev.freeze(base_car)
    cost = ev.u_cost(real)
    return {
        "budget": {
            "total": cost.total,
            "unique_track_km": cost.unique_track_km,
            "stations": cost.stations,
            "line_km": cost.line_km,
            "source": "U-Bahn lines of rail.json snapped to candidates",
        },
        "max_lines": len(real),
        "baseline": base_summary,
        "real": {
            **real_summary,
            "lines": len(real),
            "interchanges": ev.interchanges(real),
            "real_shared_stations_in_rail_json": study.real_shared_stations,
            "cost_total": cost.total,
        },
        "fast": {
            "fitness_min": {"baseline": ev.fast([]).fitness, "real": ev.fast(real).fitness},
            "median_ms": {
                "baseline": _median_ms(lambda: ev.fast([]), 5),
                "real": _median_ms(lambda: ev.fast(real), 5),
            },
            "runs": 5,
            "threads": 1,
        },
        "parameters": {name: ev.p[name] for name in PARAMETERS},
        "mode_share_tolerance": MODE_SHARE_TOL,
        "road_gap_target": ROAD_GAP_TARGET,
    }


def run_default(city: City) -> int:
    """`metro evaluate`: write the city's evaluation report. Returns an exit code."""
    report = build_report(city)
    out = city.evaluation_report
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    return 0
