"""Rail lines, station-to-station times and zone-to-zone rail times (design sections 4.3, 5)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

FloatArray = npt.NDArray[np.float64]


@dataclass(frozen=True)
class RailLine:
    """One line. Trains run in both directions over the same track.

    stations: station ids in running order. track_m: one length in metres per consecutive pair.
    """

    stations: tuple[int, ...]
    track_m: tuple[float, ...]
    speed_kmh: float
    dwell_s: float
    headway_min: float

    def __post_init__(self) -> None:
        if len(self.track_m) != len(self.stations) - 1:
            raise ValueError(
                f"need {len(self.stations) - 1} track lengths for {len(self.stations)} stations, "
                f"got {len(self.track_m)}"
            )
        if self.speed_kmh <= 0:
            raise ValueError(f"speed_kmh must be positive, got {self.speed_kmh}")


def station_times(
    n_stations: int,
    lines: Sequence[RailLine],
    *,
    boarding_penalty_min: float,
    transfer_penalty_min: float,
) -> FloatArray:
    """Street-to-street rail times in minutes. Entry: boarding. Exit: alighting.

    Nodes: ENTRY(s) = s, EXIT(s) = n + s, then one platform node per (station, line).
    ENTRY nodes only leave and EXIT nodes only arrive, so a trip cannot alight and board
    again through the street without paying the transfer penalty.
    """
    n = n_stations
    if n == 0:
        return np.zeros((0, 0), dtype=np.float64)

    platform: dict[tuple[int, int], int] = {}
    for line_index, line in enumerate(lines):
        for station in line.stations:
            if not 0 <= station < n:
                raise ValueError(f"station {station} outside 0..{n - 1}")
            key = (station, line_index)
            if key not in platform:
                platform[key] = 2 * n + len(platform)
    n_nodes = 2 * n + len(platform)

    # Keep the minimum weight for each (row, column) pair. Sparse construction would sum them.
    edges: dict[tuple[int, int], float] = {}

    def add(a: int, b: int, minutes: float) -> None:
        if minutes < edges.get((a, b), np.inf):
            edges[(a, b)] = minutes

    for line_index, line in enumerate(lines):
        boarding = line.headway_min / 2 + boarding_penalty_min
        dwell_min = line.dwell_s / 60
        for station in line.stations:
            add(station, platform[(station, line_index)], boarding)
            add(platform[(station, line_index)], n + station, 0.0)
        for a, b, track in zip(line.stations, line.stations[1:], line.track_m, strict=False):
            ride = track * 60 / (line.speed_kmh * 1000) + dwell_min
            add(platform[(a, line_index)], platform[(b, line_index)], ride)
            add(platform[(b, line_index)], platform[(a, line_index)], ride)

    served: dict[int, list[tuple[int, int]]] = {}
    for (station, line_index), node in platform.items():
        served.setdefault(station, []).append((line_index, node))
    for here in served.values():
        for line_a, node_a in here:
            for line_b, node_b in here:
                if line_a == line_b:
                    continue
                headway_b = lines[line_b].headway_min
                cost = headway_b / 2 + boarding_penalty_min + transfer_penalty_min
                add(node_a, node_b, cost)

    rows = np.array([a for a, _ in edges], dtype=np.int64)
    cols = np.array([b for _, b in edges], dtype=np.int64)
    weights = np.array(list(edges.values()), dtype=np.float64)
    graph = csr_matrix((weights, (rows, cols)), shape=(n_nodes, n_nodes))
    dist = dijkstra(graph, directed=True, indices=np.arange(n))
    return np.asarray(dist[:, n : 2 * n], dtype=np.float64)


def access_times(
    zone_xy: Sequence[tuple[float, float]] | FloatArray,
    station_xy: Sequence[tuple[float, float]] | FloatArray,
    *,
    max_access_m: float,
    walk_kmh: float,
    station_offset_m: float = 350.0,
    detour_factor: float = 1.3,
) -> FloatArray:
    """Walking minutes from each zone to its four nearest stations within max_access_m.

    Walk metres are sqrt(d^2 + station_offset_m^2) * detour_factor for straight-line d.
    Every other entry is inf.
    """
    zones = np.asarray(zone_xy, dtype=np.float64).reshape(-1, 2)
    stations = np.asarray(station_xy, dtype=np.float64).reshape(-1, 2)
    dx = zones[:, None, 0] - stations[None, :, 0]
    dy = zones[:, None, 1] - stations[None, :, 1]
    dist = np.hypot(dx, dy)

    out = np.full(dist.shape, np.inf, dtype=np.float64)
    k = min(4, stations.shape[0])
    if k == 0 or zones.shape[0] == 0:
        return out
    nearest = np.argpartition(dist, k - 1, axis=1)[:, :k]
    rows = np.arange(zones.shape[0])[:, None]
    near_m = dist[rows, nearest]
    walk_m = np.sqrt(near_m**2 + station_offset_m**2) * detour_factor
    minutes = walk_m / (walk_kmh * 1000 / 60)
    out[rows, nearest] = np.where(near_m <= max_access_m, minutes, np.inf)
    return out


def zone_times(access: FloatArray, stations: FloatArray) -> FloatArray:
    """Zone-to-zone rail minutes: min over i != j of access[o, i] + stations[i, j] + access[d, j].

    Each zone has at most a few finite access entries, so the search loops over the
    (boarding slot, alighting slot) pairs and works on zones x zones arrays only.
    """
    acc = np.asarray(access, dtype=np.float64)
    zones, n_stations = acc.shape
    out = np.full((zones, zones), np.inf, dtype=np.float64)
    if zones == 0 or n_stations == 0:
        return out
    k = int(np.isfinite(acc).sum(axis=1).max())
    if k == 0:
        return out

    # Finite entries sort first, so the first k columns hold every finite access time.
    idx = np.argsort(acc, axis=1, kind="stable")[:, :k]
    tval = np.take_along_axis(acc, idx, axis=1)

    # The diagonal is never a boarding-to-alighting pair, so inf there removes i == j.
    st = np.asarray(stations, dtype=np.float64).copy()
    np.fill_diagonal(st, np.inf)

    for a in range(k):
        ia = idx[:, a]
        ta = tval[:, a]
        for b in range(k):
            ib = idx[:, b]
            tb = tval[:, b]
            total = st[ia[:, None], ib[None, :]] + ta[:, None] + tb[None, :]
            np.minimum(out, total, out=out)
    return out
