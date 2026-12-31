"""Ordinary tests for the gravity demand model: balancing, calibration, errors and real data."""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import numpy as np
import pytest

from metro import demand
from metro.demand import calibrate, distances_km, estimate_demand, gravity
from metro.snapshot import load_config

ROOT = Path(__file__).resolve().parents[1]


def _synthetic(n: int, seed: int = 0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    points = [
        (11.5 + 0.2 * float(x), 48.1 + 0.1 * float(y))
        for x, y in rng.uniform(0.0, 1.0, size=(n, 2))
    ]
    productions = rng.uniform(100.0, 1000.0, size=n)
    productions[:2] = 0.0  # zones without residents
    attractions = rng.uniform(10.0, 500.0, size=n)
    attractions[-2:] = 0.0  # zones without attraction
    attractions *= productions.sum() / attractions.sum()
    return productions, attractions, distances_km(points, 1.3)


def _check_margins(trips: np.ndarray, productions: np.ndarray, attractions: np.ndarray) -> None:
    rows = trips.sum(axis=1)
    cols = trips.sum(axis=0)
    active_o = productions > 0
    active_d = attractions > 0
    assert np.all(rows[~active_o] == 0.0)
    assert np.all(cols[~active_d] == 0.0)
    assert np.all(np.abs(rows[active_o] - productions[active_o]) <= 1e-3 * productions[active_o])
    assert np.all(np.abs(cols[active_d] - attractions[active_d]) <= 1e-3 * attractions[active_d])


def test_distances_are_detoured_straight_line_in_km() -> None:
    # 0.1 degrees of latitude is about 11.12 km.
    dist = distances_km([(11.5, 48.1), (11.5, 48.2), (11.5, 48.1)], detour=1.3)
    assert dist[0, 1] == pytest.approx(11.12 * 1.3, rel=2e-3)
    assert dist[1, 0] == pytest.approx(dist[0, 1])
    assert np.all(np.diag(dist) == 0.0)
    assert dist[0, 2] == 0.0


def test_gravity_matches_margins_and_zero_diagonal() -> None:
    productions, attractions, dist = _synthetic(40)
    trips = gravity(productions, attractions, dist, beta=0.3)
    _check_margins(trips, productions, attractions)
    assert np.all(np.diag(trips) == 0.0)


def test_calibrated_demand_hits_target_mean_and_margins() -> None:
    productions, attractions, dist = _synthetic(40)
    result = calibrate(productions, attractions, dist, target_mean_km=5.0)
    _check_margins(result.trips, productions, attractions)
    assert result.mean_km == pytest.approx(5.0, rel=0.02)
    assert result.mean_km == pytest.approx(
        float((result.trips * dist).sum() / result.trips.sum()), rel=1e-12
    )
    assert np.all(np.isfinite(result.trips))
    assert np.all(result.trips >= 0.0)
    assert np.all(np.diag(result.trips) == 0.0)


def test_beta_is_recovered_on_a_synthetic_table() -> None:
    productions, attractions, dist = _synthetic(40)
    true_trips = gravity(productions, attractions, dist, beta=0.5)
    target = float((true_trips * dist).sum() / true_trips.sum())
    result = calibrate(productions, attractions, dist, target_mean_km=target)
    assert result.beta == pytest.approx(0.5, rel=1e-2)
    assert np.allclose(result.trips, true_trips, rtol=1e-2, atol=1e-6)


def test_calibration_is_deterministic() -> None:
    productions, attractions, dist = _synthetic(40)
    first = calibrate(productions, attractions, dist, target_mean_km=5.0)
    second = calibrate(productions, attractions, dist, target_mean_km=5.0)
    assert np.array_equal(first.trips, second.trips)
    assert first.beta == second.beta


def test_large_beta_raises_without_warnings_or_nan() -> None:
    productions, attractions, dist = _synthetic(40)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ValueError):
            gravity(productions, attractions, dist, beta=900.0)


def test_unreachable_target_mean_raises() -> None:
    productions, attractions, dist = _synthetic(40)
    with pytest.raises(ValueError, match="cannot be reached"):
        calibrate(productions, attractions, dist, target_mean_km=1e6)


def test_target_below_nearest_neighbour_distance_raises() -> None:
    productions, attractions, dist = _synthetic(40)
    with pytest.raises(ValueError, match="cannot be bracketed"):
        calibrate(productions, attractions, dist, target_mean_km=1e-6)


def test_zone_with_production_and_no_reachable_attraction_raises() -> None:
    # Zone 0 has all the production and all the attraction, so its only attraction is itself.
    productions = np.array([10.0, 0.0, 0.0])
    attractions = np.array([10.0, 0.0, 0.0])
    dist = distances_km([(11.5, 48.1), (11.6, 48.1), (11.7, 48.1)], 1.3)
    with pytest.raises(ValueError, match="no reachable attraction"):
        gravity(productions, attractions, dist, beta=0.1)


def test_negative_inputs_raise() -> None:
    productions, attractions, dist = _synthetic(10)
    bad = productions.copy()
    bad[3] = -1.0
    with pytest.raises(ValueError, match="negative"):
        gravity(bad, attractions, dist, beta=0.1)
    with pytest.raises(ValueError, match="negative"):
        gravity(productions, attractions, -dist, beta=0.1)
    with pytest.raises(ValueError, match="beta"):
        gravity(productions, attractions, dist, beta=-0.1)


def test_mismatched_totals_raise() -> None:
    productions, attractions, dist = _synthetic(10)
    with pytest.raises(ValueError, match="same total"):
        gravity(productions, attractions * 2.0, dist, beta=0.1)


def test_non_convergence_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    productions, attractions, dist = _synthetic(40)
    monkeypatch.setattr(demand, "IPF_MAX_ITER", 1)
    with pytest.raises(ValueError, match="did not converge"):
        gravity(productions, attractions, dist, beta=0.5)


def test_real_snapshot_demand_balances_and_hits_target() -> None:
    config = load_config(ROOT / "config" / "munich.yaml")
    snapshot = ROOT / "data" / "munich" / "snapshot.json"
    zones = json.loads(snapshot.read_text(encoding="utf-8"))["zones"]
    population = np.array([float(z["population"]) for z in zones])
    productions = population * float(config["parameters"]["trips_per_resident_peak_hour"]["value"])

    result = estimate_demand(snapshot, config)
    trips = result.trips
    assert trips.shape == (len(zones), len(zones))
    rows = trips.sum(axis=1)
    active = productions > 0
    assert np.all(rows[~active] == 0.0)
    assert np.all(np.abs(rows[active] - productions[active]) <= 1e-3 * productions[active])
    cols = trips.sum(axis=0)
    attr = np.array([float(z["attraction"]) for z in zones])
    active_d = attr > 0
    assert np.all(cols[~active_d] == 0.0)
    target_cols = productions.sum() * attr[active_d] / attr.sum()
    assert np.all(np.abs(cols[active_d] - target_cols) <= 1e-3 * target_cols)
    assert np.all(np.isfinite(trips))
    assert np.all(trips >= 0.0)
    assert np.all(np.diag(trips) == 0.0)
    assert result.mean_km == pytest.approx(7.0, rel=0.02)
