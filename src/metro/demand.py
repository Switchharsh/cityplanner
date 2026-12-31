"""Estimate travel demand between zones with a doubly constrained gravity model.

One morning peak hour. Productions P_i are residents times trips per resident. Attractions Q_j
are rescaled to the same total. Trips are T_ij = A_i B_j P_i Q_j exp(-beta d_ij), with no trips
within a zone. A and B come from iterative proportional fitting, and beta from bisection on the
trip-weighted mean distance. Distances are in km. Demand does not depend on the rail network.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from metro.snapshot import DEFAULT_CRS, Point2, metres, param, snapshot_crs

FloatArray = npt.NDArray[np.float64]

IPF_TOL = 1e-9  # largest relative error in a row total, accepted as converged
IPF_MAX_ITER = 5000
MEAN_TOL = 1e-4  # relative error in the mean distance accepted by the bisection
BISECT_MAX_ITER = 200
BETA_MAX = 1e3  # per km; beyond this the nearest zones carry all trips


@dataclass(frozen=True)
class Demand:
    trips: FloatArray  # n x n, indexed by zone id, trips in the peak hour
    beta: float  # per km
    mean_km: float  # trip-weighted mean of the detoured distance


def distances_km(points: Sequence[Point2], detour: float, crs: str = DEFAULT_CRS) -> FloatArray:
    """Straight-line distance between all zone pairs in km, times the detour factor."""
    if not np.isfinite(detour) or detour <= 0:
        raise ValueError("detour factor must be positive and finite")
    xy = np.asarray(metres(points, crs), dtype=np.float64).reshape(-1, 2)
    diff = xy[:, None, :] - xy[None, :, :]
    straight_m = np.hypot(diff[..., 0], diff[..., 1])
    return straight_m * detour / 1000.0


def _check_inputs(
    productions: FloatArray, attractions: FloatArray, distance_km: FloatArray, beta: float
) -> None:
    n = productions.shape[0]
    if productions.ndim != 1 or attractions.shape != (n,):
        raise ValueError("productions and attractions must be vectors of the same length")
    if distance_km.shape != (n, n):
        raise ValueError("distance matrix must be n x n with n zones")
    if not (np.all(np.isfinite(productions)) and np.all(np.isfinite(attractions))):
        raise ValueError("productions and attractions must be finite")
    if np.any(productions < 0) or np.any(attractions < 0):
        raise ValueError("productions and attractions must not be negative")
    if not np.all(np.isfinite(distance_km)) or np.any(distance_km < 0):
        raise ValueError("distances must be finite and not negative")
    if not np.isfinite(beta) or beta < 0:
        raise ValueError("beta must be finite and not negative")


def gravity(
    productions: FloatArray, attractions: FloatArray, distance_km: FloatArray, beta: float
) -> FloatArray:
    """Balanced trip table for one beta, by iterative proportional fitting.

    Row totals equal `productions` and column totals equal `attractions`. Attractions must sum
    to the same total as productions.
    """
    _check_inputs(productions, attractions, distance_km, beta)
    n = productions.shape[0]
    total = float(productions.sum())
    if not np.isclose(total, float(attractions.sum()), rtol=1e-9, atol=0.0):
        raise ValueError("productions and attractions must have the same total")
    if total <= 0:
        raise ValueError("no trips: total production is zero")

    active_o = productions > 0
    active_d = attractions > 0
    allowed = active_o[:, None] & active_d[None, :] & ~np.eye(n, dtype=bool)
    stranded = np.flatnonzero(active_o & ~allowed.any(axis=1))
    if stranded.size:
        raise ValueError(f"zone {int(stranded[0])} has production but no reachable attraction")
    unfed = np.flatnonzero(active_d & ~allowed.any(axis=0))
    if unfed.size:
        raise ValueError(f"zone {int(unfed[0])} has attraction but no reachable production")

    # Shift each row by its nearest allowed distance, so the largest weight in a row is 1.
    # Scaling absorbs the shift, and far pairs underflow to zero rather than overflow.
    nearest = np.min(np.where(allowed, distance_km, np.inf), axis=1, keepdims=True)
    nearest = np.where(np.isfinite(nearest), nearest, 0.0)
    excess = np.maximum(distance_km - nearest, 0.0)
    kernel: FloatArray = np.where(allowed, np.exp(-beta * excess), 0.0)

    a: FloatArray = np.zeros(n)
    b: FloatArray = active_d.astype(np.float64)
    row: FloatArray = kernel @ b
    # Tiny weights can overflow the scaling factors at large beta. That is caught below.
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        for _ in range(IPF_MAX_ITER):
            a = np.where(active_o, productions / np.where(active_o, row, 1.0), 0.0)
            col: FloatArray = kernel.T @ a
            b = np.where(active_d, attractions / np.where(active_d, col, 1.0), 0.0)
            row = kernel @ b
            if not (np.all(np.isfinite(a)) and np.all(np.isfinite(b))):
                raise ValueError(f"balancing became unstable at beta {beta}")
            err = np.abs(a * row - productions)[active_o] / productions[active_o]
            if float(err.max()) <= IPF_TOL:
                return np.asarray(a[:, None] * kernel * b[None, :], dtype=np.float64)
    raise ValueError(f"balancing did not converge within {IPF_MAX_ITER} iterations at beta {beta}")


def _mean_km(trips: FloatArray, distance_km: FloatArray) -> float:
    total = float(trips.sum())
    return float((trips * distance_km).sum() / total)


def calibrate(
    productions: FloatArray,
    attractions: FloatArray,
    distance_km: FloatArray,
    target_mean_km: float,
) -> Demand:
    """Find beta so the trip-weighted mean distance equals `target_mean_km`."""
    if not np.isfinite(target_mean_km) or target_mean_km <= 0:
        raise ValueError("target mean distance must be positive and finite")

    def solve(beta: float) -> tuple[FloatArray, float]:
        trips = gravity(productions, attractions, distance_km, beta)
        return trips, _mean_km(trips, distance_km)

    _, mean_zero = solve(0.0)
    if target_mean_km >= mean_zero:
        raise ValueError(
            f"target mean {target_mean_km} km cannot be reached: beta 0 gives {mean_zero:.3f} km"
        )

    def bracket_mean(beta: float) -> float:
        # A failed balance at this beta means the target lies beyond what balancing can reach.
        try:
            return solve(beta)[1]
        except ValueError as exc:
            raise ValueError(f"target mean {target_mean_km} km cannot be bracketed: {exc}") from exc

    # Bracket: mean falls as beta rises. Double beta until the mean drops to the target.
    lo, hi = 0.0, 1.0
    while bracket_mean(hi) > target_mean_km:
        if hi >= BETA_MAX:
            raise ValueError(
                f"target mean {target_mean_km} km cannot be bracketed below beta {BETA_MAX}"
            )
        lo, hi = hi, hi * 2.0

    for _ in range(BISECT_MAX_ITER):
        mid = 0.5 * (lo + hi)
        trips, mean = solve(mid)
        if abs(mean - target_mean_km) <= MEAN_TOL * target_mean_km:
            return Demand(trips=trips, beta=mid, mean_km=mean)
        if mean > target_mean_km:
            lo = mid
        else:
            hi = mid
    raise ValueError("bisection on beta did not converge")


def estimate_demand(snapshot_path: Path, config: Mapping[str, Any]) -> Demand:
    """Read zones from the snapshot and calibrate demand with the parameters in `config`."""
    data = json.loads(snapshot_path.read_text(encoding="utf-8"))
    zones = sorted(data["zones"], key=lambda zone: int(zone["id"]))
    if [int(zone["id"]) for zone in zones] != list(range(len(zones))):
        raise ValueError("zone ids must run from 0 to n-1")
    population = np.array([float(zone["population"]) for zone in zones], dtype=np.float64)
    attraction = np.array([float(zone["attraction"]) for zone in zones], dtype=np.float64)
    points: list[Point2] = [(float(zone["lon"]), float(zone["lat"])) for zone in zones]

    productions = population * param(config, "trips_per_resident_peak_hour")
    attraction_total = float(attraction.sum())
    if attraction_total <= 0:
        raise ValueError("attractions sum to zero")
    # The snapshot stores rounded attractions scaled to the productions. Rescale them exactly.
    attractions = attraction * (float(productions.sum()) / attraction_total)
    distance = distances_km(points, param(config, "demand_detour_factor"), snapshot_crs(data))
    return calibrate(productions, attractions, distance, param(config, "target_mean_trip_km"))
