"""Ordinary tests of the evolution loop helpers, on a small grid city with a length cost."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from metro.evolve import (
    EvolveConfig,
    load_state,
    next_population,
    rank,
    reset_count,
    run,
    tournament,
)
from metro.genome import CityInputs, Network, genome_hash, initial_population, random_network

BUDGET = 30.0
MAX_LINES = 3


def _city() -> CityInputs:
    g = np.arange(12, dtype=np.float64) * 400.0
    xx, yy = np.meshgrid(g, g)
    zone = np.arange(0.0, 4800.0, 1200.0)
    zx, zy = np.meshgrid(zone, zone)
    zone_xy = np.column_stack([zx.ravel(), zy.ravel()])
    trips = np.random.default_rng(3).random((zone_xy.shape[0], zone_xy.shape[0]))
    np.fill_diagonal(trips, 0.0)
    return CityInputs(
        candidate_xy=np.column_stack([xx.ravel(), yy.ravel()]),
        zone_xy=zone_xy,
        zone_weight=trips.sum(axis=0) + trips.sum(axis=1),
        trips=trips,
        cover_radius_m=800.0,
    )


CITY = _city()


def _cost(net: Network) -> float:
    """Line kilometres plus one unit per stop."""
    total = 0.0
    for line in net:
        xy = CITY.candidate_xy[list(line)]
        total += float(np.hypot(*np.diff(xy, axis=0).T).sum()) / 1000.0 + len(line)
    return total


def _flat(nets: Sequence[Network]) -> list[float]:
    return [1.0 for _ in nets]


def _population(seed: int, size: int) -> list[Network]:
    rng = np.random.default_rng([seed, 0])
    return initial_population(CITY, rng, size, BUDGET, MAX_LINES, _cost)


def test_tournament_picks_lowest_fitness() -> None:
    fitness = [5.0, 1.0, 3.0, 2.0, 4.0]
    nets: list[Network] = [[[i, i + 2, i + 4]] for i in range(5)]
    order = rank(nets, fitness)
    assert order == [1, 3, 2, 4, 0]
    # A tournament as large as the pool always returns the best.
    for s in range(10):
        assert tournament(order, 5, np.random.default_rng(s)) == 1
    # A size-1 tournament is a uniform draw from the pool.
    picks = {tournament(order, 1, np.random.default_rng(s)) for s in range(200)}
    assert picks == set(order)


def test_rank_breaks_ties_by_hash() -> None:
    nets: list[Network] = [[[0, 2, 4]], [[1, 3, 5]], [[6, 8, 10]]]
    order = rank(nets, [1.0, 1.0, 1.0])
    assert [genome_hash(nets[i]) for i in order] == sorted(genome_hash(n) for n in nets)


def test_stagnation_reset_replaces_worst_30_percent() -> None:
    cfg = EvolveConfig(seed=5, population=20, elites=2, tournament=3)
    k = reset_count(cfg)
    assert k == 6
    pop = _population(5, cfg.population)
    fit = [float(i) for i in range(cfg.population)]
    out = next_population(pop, fit, 7, True, CITY, BUDGET, MAX_LINES, _cost, cfg)
    assert len(out) == cfg.population
    fresh = [
        random_network(CITY, np.random.default_rng([5, 7, i]), BUDGET, MAX_LINES, _cost)
        for i in range(cfg.population - k, cfg.population)
    ]
    assert out[-k:] == fresh
    assert out[:2] == [pop[0], pop[1]]  # elites are the two best


def test_reset_happens_once_per_stagnation_period(tmp_path: Path) -> None:
    cfg = EvolveConfig(seed=1, population=10, elites=1, tournament=2, stagnation_reset=2)
    run(
        CITY,
        budget=BUDGET,
        max_lines=MAX_LINES,
        cost=_cost,
        fitness=_flat,
        run_dir=tmp_path,
        generations=8,
        config=cfg,
        config_hash="c",
        snapshot_hash="s",
    )
    lines = (tmp_path / "history.jsonl").read_text(encoding="utf-8").splitlines()
    hist = [json.loads(x) for x in lines]
    # Generation 1 sets the champion; after generations 2 and 3 the counter is 2.
    assert [h["generation"] for h in hist if h["reset"]] == [4]
    assert [h["stagnation"] for h in hist] == list(range(8))
    assert load_state(tmp_path)["finished"] is False


def test_fitness_is_called_once_per_generation_with_new_networks(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def fitness(nets: Sequence[Network]) -> list[float]:
        calls.append([genome_hash(n) for n in nets])
        return [_cost(n) for n in nets]

    cfg = EvolveConfig(seed=2, population=12, elites=2, tournament=2)
    run(
        CITY,
        budget=BUDGET,
        max_lines=MAX_LINES,
        cost=_cost,
        fitness=fitness,
        run_dir=tmp_path,
        generations=5,
        config=cfg,
        config_hash="c",
        snapshot_hash="s",
    )
    assert len(calls) <= 6  # generation 0 plus at most one call per generation
    every = [h for batch in calls for h in batch]
    assert len(every) == len(set(every)), "a cached network was evaluated again"


def test_baseline_car_times_are_cached_per_hashes(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from typing import Any, cast

    from metro.pipeline import baseline_car

    runs: list[int] = []

    def full(lines: Sequence[Network]) -> Any:
        runs.append(1)
        return SimpleNamespace(car_times=np.full((2, 2), float(len(runs))))

    ev = cast(Any, SimpleNamespace(full=full))
    a = baseline_car(ev, tmp_path, {"config_hash": "c", "snapshot_hash": "s"})
    b = baseline_car(ev, tmp_path, {"config_hash": "c", "snapshot_hash": "s"})
    assert len(runs) == 1 and np.array_equal(a, b)
    c = baseline_car(ev, tmp_path, {"config_hash": "c2", "snapshot_hash": "s"})
    assert len(runs) == 2 and float(c[0, 0]) == 2.0
    assert not list(tmp_path.glob("*.tmp")) and not list(tmp_path.glob(".*.tmp"))
