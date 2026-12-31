"""Network build cost (design section 6)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from metro.rail import RailLine

UNIQUE_TRACK_WEIGHT = 1.0
STATION_WEIGHT = 0.5
LINE_KM_WEIGHT = 0.1


@dataclass(frozen=True)
class NetworkCost:
    unique_track_km: float
    stations: int
    line_km: float
    total: float


def network_cost(lines: Sequence[RailLine]) -> NetworkCost:
    """Cost of a set of lines.

    Shared track counts once per unordered station pair. Every line counts its full length.
    Two lines that share a pair must give it the same length.
    """
    track_m: dict[tuple[int, int], float] = {}
    station_ids: set[int] = set()
    line_m = 0.0
    for line in lines:
        station_ids.update(line.stations)
        line_m += sum(line.track_m)
        for a, b, length in zip(line.stations, line.stations[1:], line.track_m, strict=False):
            key = (min(a, b), max(a, b))
            if key in track_m and track_m[key] != length:
                raise ValueError(f"stations {key} appear with two track lengths")
            track_m[key] = length

    unique_km = sum(track_m.values()) / 1000
    line_km = line_m / 1000
    total = (
        UNIQUE_TRACK_WEIGHT * unique_km
        + STATION_WEIGHT * len(station_ids)
        + LINE_KM_WEIGHT * line_km
    )
    return NetworkCost(
        unique_track_km=unique_km,
        stations=len(station_ids),
        line_km=line_km,
        total=total,
    )
