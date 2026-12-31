"""Evaluation checks: synthetic unit tests, and real-data checks that run only with METRO_SLOW=1."""

from __future__ import annotations

import json
import os
import statistics
import time
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from scipy.stats import spearmanr

from metro import snapshot
from metro.evaluate import MODE_SHARE_TOL, ROAD_GAP_TARGET, Evaluator, SLine, Study, _running_order
from metro.roads import Network, od_times
from metro.snapshot import load_config, metres

FloatArray = npt.NDArray[np.float64]
ROOT = Path(__file__).resolve().parents[1]
SLOW = os.environ.get("METRO_SLOW") == "1"
slow = pytest.mark.skipif(not SLOW, reason="set METRO_SLOW=1 to run the real-data checks")
AGREEMENT_THRESHOLD = 0.9
TIMING_THRESHOLD_S = 0.150
MAX_RANDOM_STOPS = 8


def synthetic_study() -> Study:
    """Four zones on a road chain. Zone 3 lies 60 km away from every station.

    Road nodes 0..3, zone nodes 4..7 (zone i is node 4 + i). Each zone connects to road node i.
    The S-Bahn has stations at zones 0, 1 and 2. Candidate 0 lies 141 m from station 1.
    """
    zone_xy = np.array([[0, 0], [3000, 0], [6000, 0], [60000, 0]], dtype=np.float64)
    road = 4
    tails: list[int] = []
    heads: list[int] = []
    minutes: list[float] = []

    def link(a: int, b: int, t: float) -> None:
        for x, y in ((a, b), (b, a)):
            tails.append(x)
            heads.append(y)
            minutes.append(t)

    for r in range(3):
        link(r, r + 1, 2.0)
    for z in range(4):
        link(road + z, z, 0.5)
    m = len(tails)
    network = Network(
        n_nodes=road + 4,
        tail=tails,
        head=heads,
        capacity=[1e6] * m,
        free_flow_time=minutes,
        b=[0.15] * m,
        power=[4.0] * m,
        no_through=range(road, road + 4),
    )
    diff = zone_xy[:, None, :] - zone_xy[None, :, :]
    trips = np.full((4, 4), 100.0)
    np.fill_diagonal(trips, 0.0)
    return Study(
        zone_xy=zone_xy,
        zone_nodes=road + np.arange(4),
        straight_km=np.hypot(diff[..., 0], diff[..., 1]) / 1000.0,
        trips=trips,
        network=network,
        candidate_xy=np.array([[3100, 100], [4500, 500], [9000, 0]], dtype=np.float64),
        s_xy=np.array([[0, 0], [3000, 0], [6000, 0]], dtype=np.float64),
        s_lines=(SLine((0, 1, 2), (3000.0, 3000.0)),),
        real_u_lines=(),
        real_shared_stations=0,
    )


def synthetic_evaluator() -> Evaluator:
    study = synthetic_study()
    config = load_config(snapshot.CONFIG_PATH)
    ev = Evaluator(study, config)
    ev.freeze(
        od_times(study.network, study.network.free_flow_time, study.zone_nodes, study.zone_nodes)
    )
    return ev


def test_car_skim_is_free_flow_path_time() -> None:
    study = synthetic_study()
    car = od_times(study.network, study.network.free_flow_time, study.zone_nodes, study.zone_nodes)
    # Zone 0 to zone 1: connector 0.5, road link 2.0, connector 0.5.
    assert car[0, 1] == pytest.approx(3.0)
    # Zones never carry through traffic, so zone 3 has no route through zone 1.
    assert np.isfinite(car[3, 0])


def test_shares_sum_to_one_on_every_trip_pair() -> None:
    ev = synthetic_evaluator()
    result = ev.fast([[1, 2]])
    shares = result.pair_shares
    total = shares["walk"] + shares["cycle"] + shares["car"] + shares["rail"]
    mask = ev.study.trips > 0
    assert np.allclose(total[mask], 1.0)


def test_no_station_in_reach_gives_zero_rail_share() -> None:
    ev = synthetic_evaluator()
    rail = ev.fast([]).pair_shares["rail"]
    assert np.all(rail[3, :] == 0.0)
    assert np.all(rail[:, 3] == 0.0)
    assert rail[0, 1] > 0.0


def test_sbahn_is_present_in_the_baseline() -> None:
    ev = synthetic_evaluator()
    baseline = ev.fast([])
    assert baseline.shares["rail"] > 0.0
    assert np.isfinite(baseline.fitness)


@pytest.mark.parametrize("lines", [[[1, 2]], [[0, 2]], [[0, 1, 2]], [[1, 2], [0, 2]]])
def test_adding_a_line_at_fixed_car_times_never_raises_fitness(lines: list[list[int]]) -> None:
    ev = synthetic_evaluator()
    base = ev.fast([]).fitness
    assert ev.fast(lines).fitness <= base + 1e-9


def test_candidate_within_radius_merges_into_the_sbahn_station() -> None:
    ev = synthetic_evaluator()
    assert ev.cand_station.tolist() == [1, -1, -1]
    assert ev.interchanges([[0, 2]]) == 1
    assert ev.interchanges([[1, 2]]) == 0


def test_u_cost_counts_only_the_u_lines() -> None:
    ev = synthetic_evaluator()
    cost = ev.u_cost([[1, 2]])
    assert cost.stations == 2
    assert cost.unique_track_km == pytest.approx(
        float(np.hypot(*(ev.study.candidate_xy[2] - ev.study.candidate_xy[1]))) / 1000.0
    )


def test_running_order_follows_the_edges_not_the_station_list() -> None:
    lon_lat = [(11.5, 48.1), (11.51, 48.1), (11.52, 48.1)]
    xy = dict(zip([10, 11, 12], metres(lon_lat), strict=True))
    edges = [
        {"path": [list(lon_lat[0]), list(lon_lat[1])], "track_m": 800.0},
        {"path": [list(lon_lat[1]), list(lon_lat[2])], "track_m": 900.0},
    ]
    ids, tracks = _running_order("T", [12, 10, 11], xy, edges)
    # Either direction is a valid running order. The tracks follow the same direction.
    assert ids in ([10, 11, 12], [12, 11, 10])
    assert tracks == ((800.0, 900.0) if ids[0] == 10 else (900.0, 800.0))


def test_full_loop_settles_on_the_synthetic_study() -> None:
    ev = synthetic_evaluator()
    result = ev.full([[0, 2]])
    assert result.iterations >= 1
    assert result.road_gap is not None and result.road_gap <= ROAD_GAP_TARGET
    assert sum(result.shares.values()) == pytest.approx(1.0)


# Real-data checks. They run only with METRO_SLOW=1.

_WORKER: dict[str, Evaluator] = {}


def _init_worker(snapshot_path: str, rail_path: str, config: dict[str, Any]) -> None:
    study = Study.load(Path(snapshot_path), Path(rail_path), config)
    _WORKER["ev"] = Evaluator(study, config)


def _full_fitness(lines: list[list[int]]) -> tuple[float, int, float, FloatArray]:
    result = _WORKER["ev"].full(lines)
    return result.fitness, result.iterations, float(result.road_gap or 0.0), result.car_times


def _random_line(rng: np.random.Generator, cand_xy: FloatArray) -> list[int] | None:
    """Chain of 3 to MAX_RANDOM_STOPS distinct candidates, 500 m to 3 km between neighbours."""
    n_stops = int(rng.integers(3, MAX_RANDOM_STOPS + 1))
    line = [int(rng.integers(cand_xy.shape[0]))]
    while len(line) < n_stops:
        d = np.hypot(*(cand_xy - cand_xy[line[-1]]).T)
        ok = (d >= 500.0) & (d <= 3000.0)
        ok[line] = False
        choices = np.flatnonzero(ok)
        if choices.size == 0:
            return None
        line.append(int(rng.choice(choices)))
    return line


def _network_set(
    ev: Evaluator, real: list[list[int]], max_lines: int, budget: float
) -> list[tuple[str, list[list[int]]]]:
    """20 networks: the baseline, the real network, 4 real subsets and 14 random ones."""
    rng = np.random.default_rng(20260101)
    networks: list[tuple[str, list[list[int]]]] = [("baseline", []), ("real", real)]
    for k in range(4):
        size = int(rng.integers(1, len(real)))
        picked = sorted(rng.choice(len(real), size=size, replace=False).tolist())
        networks.append((f"real_subset_{k}", [real[i] for i in picked]))
    cand_xy = ev.study.candidate_xy
    for k in range(14):
        lines: list[list[int]] = []
        target = int(rng.integers(1, max_lines + 1))
        for _ in range(500):
            if len(lines) >= target:
                break
            line = _random_line(rng, cand_xy)
            if line is None or ev.u_cost(lines + [line]).total > budget:
                continue
            lines.append(line)
        networks.append((f"random_{k}", lines))
    return networks


@slow
def test_fast_and_full_fitness_agree_and_fast_is_quick() -> None:
    config = load_config(snapshot.CONFIG_PATH)
    snap_path = ROOT / "data/munich/snapshot.json"
    rail_path = ROOT / "data/munich/rail.json"
    study = Study.load(snap_path, rail_path, config)
    ev = Evaluator(study, config)
    real = [list(line) for line in study.real_u_lines]
    budget = ev.u_cost(real).total
    networks = _network_set(ev, real, len(real), budget)
    for name, lines in networks:
        assert ev.u_cost(lines).total <= budget + 1e-9, name
        assert len(lines) <= len(real), name

    # Each full evaluation runs in its own spawned process with one BLAS thread.
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    workers = min(len(networks), os.cpu_count() or 1)
    with ProcessPoolExecutor(
        max_workers=workers,
        mp_context=get_context("spawn"),
        initializer=_init_worker,
        initargs=(str(snap_path), str(rail_path), dict(config)),
    ) as pool:
        full_rows = list(pool.map(_full_fitness, [lines for _, lines in networks]))

    # The first network is the baseline. Its full car times are the ones `fast` freezes.
    ev.freeze(full_rows[0][3])
    timing_ms: list[float] = []
    for _, lines in networks:
        ev.fast(lines)  # warm-up
        samples: list[float] = []
        for _ in range(5):
            start = time.perf_counter()
            ev.fast(lines)
            samples.append(time.perf_counter() - start)
        timing_ms.append(statistics.median(samples) * 1000.0)
    fast_fitness = [ev.fast(lines).fitness for _, lines in networks]
    full_fitness = [row[0] for row in full_rows]
    rho = float(spearmanr(fast_fitness, full_fitness).statistic)

    print("\nnetwork, fast_min, full_min, full_iterations, road_gap")
    for (name, _), f, row in zip(networks, fast_fitness, full_rows, strict=True):
        print(f"{name}, {f:.4f}, {row[0]:.4f}, {row[1]}, {row[2]:.2e}")
    print(f"Spearman rho = {rho:.4f}")
    print(f"fast median ms per network: max {max(timing_ms):.1f}")
    print("fast median ms per network, in order:", [round(t, 1) for t in timing_ms])

    out = {
        "spearman_rho": rho,
        "threshold_rho": AGREEMENT_THRESHOLD,
        "timing_max_ms": max(timing_ms),
        "timing_threshold_ms": TIMING_THRESHOLD_S * 1000.0,
        "networks": [
            {
                "name": name,
                "lines": len(lines),
                "fast_fitness_min": f,
                "full_fitness_min": row[0],
                "full_iterations": row[1],
                "road_gap": row[2],
                "fast_median_ms": t,
            }
            for (name, lines), f, row, t in zip(
                networks, fast_fitness, full_rows, timing_ms, strict=True
            )
        ],
        "budget": budget,
        "max_lines": len(real),
        "mode_share_tolerance": MODE_SHARE_TOL,
        "road_gap_target": ROAD_GAP_TARGET,
    }
    (ROOT / "runs/agreement.json").write_text(
        json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    assert rho >= AGREEMENT_THRESHOLD, f"Spearman {rho:.3f} below {AGREEMENT_THRESHOLD}"
    assert max(timing_ms) <= TIMING_THRESHOLD_S * 1000.0, f"fast max {max(timing_ms):.1f} ms"
