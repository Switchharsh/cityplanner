"""Reference tests for task 7.1: validity properties of every genome operator and repair.

Written by the lead before the implementation. Do not edit to make the code pass.
The toy city is a square grid of candidates 400 m apart; its cost uses `metro.cost` with
straight-line track, like the evaluator.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from metro.cost import network_cost
from metro.genome import (
    MAX_SPACING_M,
    MIN_SPACING_M,
    MIN_STOPS,
    MUTATIONS,
    CityInputs,
    crossover,
    genome_hash,
    initial_population,
    is_valid,
    mutate,
    random_network,
    repair,
)
from metro.rail import RailLine

GRID = 16
STEP_M = 400.0
MAX_LINES = 4


def _toy_city() -> CityInputs:
    g = np.arange(GRID, dtype=np.float64) * STEP_M
    xx, yy = np.meshgrid(g, g)
    cand = np.column_stack([xx.ravel(), yy.ravel()])
    z = np.arange(0.0, GRID * STEP_M, 1000.0)
    zx, zy = np.meshgrid(z, z)
    zone_xy = np.column_stack([zx.ravel(), zy.ravel()])
    rng = np.random.default_rng(7)
    trips = rng.random((zone_xy.shape[0], zone_xy.shape[0])) * 10.0
    np.fill_diagonal(trips, 0.0)
    weight = trips.sum(axis=0) + trips.sum(axis=1)
    return CityInputs(
        candidate_xy=cand,
        zone_xy=zone_xy,
        zone_weight=weight,
        trips=trips,
        cover_radius_m=800.0,
    )


CITY = _toy_city()
N_CAND = CITY.candidate_xy.shape[0]


def _cost(lines: Sequence[Sequence[int]]) -> float:
    rail = []
    for line in lines:
        xy = CITY.candidate_xy[list(line)]
        track = tuple(float(v) for v in np.hypot(*np.diff(xy, axis=0).T))
        rail.append(RailLine(tuple(line), track, speed_kmh=30, dwell_s=30, headway_min=5))
    return network_cost(rail).total


BUDGET = 40.0


def _check_valid(net: list[list[int]]) -> None:
    """Spell out the rules, so a wrong `is_valid` cannot hide a wrong network."""
    assert len(net) <= MAX_LINES
    for line in net:
        assert len(line) >= MIN_STOPS
        assert len(set(line)) == len(line)
        assert all(isinstance(c, int) and 0 <= c < N_CAND for c in line)
        xy = CITY.candidate_xy[line]
        gaps = np.hypot(*np.diff(xy, axis=0).T)
        assert np.all(gaps >= MIN_SPACING_M - 1e-6), gaps
        assert np.all(gaps <= MAX_SPACING_M + 1e-6), gaps
    assert _cost(net) <= BUDGET + 1e-9
    assert is_valid(net, CITY, BUDGET, MAX_LINES, _cost)


def _fix(net: list[list[int]]) -> list[list[int]]:
    return repair(net, CITY, BUDGET, MAX_LINES, _cost)


seeds = st.integers(min_value=0, max_value=2**32 - 1)
SETTINGS = settings(max_examples=60, deadline=None)


def test_constants_follow_the_design() -> None:
    assert (MIN_STOPS, MIN_SPACING_M, MAX_SPACING_M) == (3, 500.0, 3000.0)


@SETTINGS
@given(seeds)
def test_random_network_is_valid(seed: int) -> None:
    _check_valid(random_network(CITY, np.random.default_rng(seed), BUDGET, MAX_LINES, _cost))


def test_initial_population_is_valid_sized_and_repeatable() -> None:
    a = initial_population(CITY, np.random.default_rng(3), 30, BUDGET, MAX_LINES, _cost)
    b = initial_population(CITY, np.random.default_rng(3), 30, BUDGET, MAX_LINES, _cost)
    assert len(a) == 30
    assert a == b
    for net in a:
        _check_valid(net)
    assert sum(1 for net in a if net) >= 27  # nearly all have at least one line


@pytest.mark.parametrize("name", sorted(MUTATIONS))
@SETTINGS
@given(seed=seeds)
def test_each_mutation_then_repair_is_valid(name: str, seed: int) -> None:
    rng = np.random.default_rng(seed)
    net = random_network(CITY, rng, BUDGET, MAX_LINES, _cost)
    before = [list(line) for line in net]
    out = MUTATIONS[name](net, CITY, rng)
    assert net == before, "operators must not change their input"
    _check_valid(_fix(out))


def test_mutations_cover_the_design() -> None:
    assert len(MUTATIONS) >= 8


@SETTINGS
@given(seeds)
def test_mutate_is_repeatable_and_valid_after_repair(seed: int) -> None:
    net = random_network(CITY, np.random.default_rng(seed), BUDGET, MAX_LINES, _cost)
    a = mutate(net, CITY, np.random.default_rng(seed + 1))
    b = mutate(net, CITY, np.random.default_rng(seed + 1))
    assert a == b
    _check_valid(_fix(a))


@SETTINGS
@given(seeds)
def test_crossover_then_repair_is_valid_and_leaves_parents(seed: int) -> None:
    rng = np.random.default_rng(seed)
    p1 = random_network(CITY, rng, BUDGET, MAX_LINES, _cost)
    p2 = random_network(CITY, rng, BUDGET, MAX_LINES, _cost)
    c1, c2 = [list(x) for x in p1], [list(x) for x in p2]
    child = crossover(p1, p2, rng)
    assert (p1, p2) == (c1, c2)
    _check_valid(_fix(child))


garbage = st.lists(
    st.lists(st.integers(min_value=0, max_value=N_CAND - 1), max_size=25), max_size=10
)


@SETTINGS
@given(garbage)
def test_repair_makes_any_network_valid_and_is_idempotent(net: list[list[int]]) -> None:
    out = _fix(net)
    _check_valid(out)
    assert _fix(out) == out


@SETTINGS
@given(seeds)
def test_repair_keeps_a_valid_network(seed: int) -> None:
    net = random_network(CITY, np.random.default_rng(seed), BUDGET, MAX_LINES, _cost)
    assert _fix(net) == net


def test_repair_cuts_an_over_budget_network_to_budget() -> None:
    rows = [[r * GRID + c for c in range(0, GRID, 2)] for r in range(0, GRID, 4)]
    assert _cost(rows) > BUDGET
    _check_valid(_fix(rows))


@SETTINGS
@given(seeds)
def test_hash_ignores_line_order_and_direction(seed: int) -> None:
    net = random_network(CITY, np.random.default_rng(seed), BUDGET, MAX_LINES, _cost)
    flipped = [list(reversed(line)) for line in reversed(net)]
    assert genome_hash(flipped) == genome_hash(net)
    if net and len(net[0]) >= MIN_STOPS + 1:
        assert genome_hash([net[0][:-1], *net[1:]]) != genome_hash(net)
