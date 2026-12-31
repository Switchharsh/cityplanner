"""Comparison helpers on synthetic geometry (design section 8, requirement 7)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from metro.city import load_city
from metro.compare import (
    FILL_SHARE,
    SENSITIVITY_CASES,
    budget_filling_network,
    chance_networks,
    chance_summary,
    headline,
    network_segments,
    network_stops_xy,
    point_segment_distance,
    scaled_config,
    station_cost_total,
    station_overlap,
    track_overlap,
)
from metro.cost import NetworkCost
from metro.export import FULL_RESULTS, FullResult, _save_cache, cached_summaries, network_key
from metro.genome import CityInputs, Network, is_valid, random_network

# Candidates on a line along x every 1000 m, and a far copy 10 km north.
XY = np.array(
    [[float(i) * 1000.0, 0.0] for i in range(6)] + [[float(i) * 1000.0, 10_000.0] for i in range(6)]
)
NEAR = [[0, 1, 2, 3, 4, 5]]
FAR = [[6, 7, 8, 9, 10, 11]]


def test_stops_and_segments_are_unique() -> None:
    lines = [[0, 1, 2], [2, 1, 0], [1, 2, 3]]
    assert network_stops_xy(lines, XY).shape == (4, 2)
    segs = network_segments(lines, XY)
    assert segs.shape == (3, 4)  # 0-1, 1-2, 2-3


def test_point_segment_distance() -> None:
    seg = np.array([[0.0, 0.0, 10.0, 0.0]])
    pts = np.array([[5.0, 3.0], [-4.0, 3.0], [13.0, -4.0], [0.0, 0.0]])
    d = point_segment_distance(pts, seg)
    assert d.shape == (4, 1)
    assert np.allclose(d[:, 0], [3.0, 5.0, 5.0, 0.0])
    zero = np.array([[1.0, 1.0, 1.0, 1.0]])  # a degenerate segment is a point
    assert np.allclose(point_segment_distance(np.array([[4.0, 5.0]]), zero), [[5.0]])


def test_station_overlap_identical_far_half() -> None:
    real = network_stops_xy(NEAR, XY)
    assert station_overlap(real, network_stops_xy(NEAR, XY)) == (1.0, 1.0)
    assert station_overlap(real, network_stops_xy(FAR, XY)) == (0.0, 0.0)
    # Evolved: three stops on the real line (of six) and three far away.
    real_matched, evolved_matched = station_overlap(
        real, network_stops_xy([[0, 2, 4, 7, 9, 11]], XY)
    )
    assert real_matched == pytest.approx(0.5)  # real 1, 3 and 5 are 1000 m from any evolved stop
    assert evolved_matched == pytest.approx(0.5)


def test_station_overlap_radius_and_empty() -> None:
    real = np.array([[0.0, 0.0], [5000.0, 0.0]])
    assert station_overlap(real, np.array([[749.0, 0.0]])) == (0.5, 1.0)
    assert station_overlap(real, np.array([[751.0, 0.0]])) == (0.0, 0.0)
    assert station_overlap(real, np.zeros((0, 2))) == (0.0, 0.0)


def test_track_overlap_identical_far_half() -> None:
    real = network_segments(NEAR, XY)
    assert track_overlap(real, network_segments(NEAR, XY)) == pytest.approx(1.0)
    assert track_overlap(real, network_segments(FAR, XY)) == pytest.approx(0.0)
    half = network_segments([[0, 1, 2, 3, 4, 5], [6, 7, 8, 9, 10, 11]], XY)
    assert track_overlap(real, half) == pytest.approx(0.5)
    assert track_overlap(real, np.zeros((0, 4))) == 0.0


def test_track_overlap_partial_segment() -> None:
    real = np.array([[0.0, 0.0, 1000.0, 0.0]])
    # A segment leaving the real track at right angles: its first 500 m are within 500 m.
    evolved = np.array([[0.0, 0.0, 0.0, 2000.0]])
    assert track_overlap(real, evolved) == pytest.approx(0.25, abs=0.02)


def test_chance_summary_percentiles() -> None:
    values = [float(v) for v in range(101)]  # 0..100
    s = chance_summary(values)
    assert s["median"] == pytest.approx(50.0)
    assert s["p5"] == pytest.approx(5.0)
    assert s["p95"] == pytest.approx(95.0)
    assert s["n"] == 101


def test_headline_neutral() -> None:
    h = headline(
        station_overlap_real=0.3,
        chance_p95=0.4,
        champion_wins_full=False,
        sensitivity_win_share=1.0,
        city="Munich",
    )
    assert not h.rediscovered and not h.beat
    assert "rediscover" not in h.text.lower() and "beat" not in h.text.lower()


def test_headline_rediscovered_only() -> None:
    h = headline(
        station_overlap_real=0.5,
        chance_p95=0.4,
        champion_wins_full=True,
        sensitivity_win_share=0.7,
        city="Munich",
    )
    assert h.rediscovered and not h.beat
    assert "rediscover" in h.text.lower() and "beat" not in h.text.lower()


def test_headline_beat_only() -> None:
    h = headline(
        station_overlap_real=0.4,
        chance_p95=0.4,
        champion_wins_full=True,
        sensitivity_win_share=0.8,
        city="Munich",
    )
    assert h.beat and not h.rediscovered  # equal to the 95th percentile is not above it
    assert "beat" in h.text.lower() and "in this simulation" in h.text
    assert "rediscover" not in h.text.lower()


def test_headline_both() -> None:
    h = headline(
        station_overlap_real=0.9,
        chance_p95=0.4,
        champion_wins_full=True,
        sensitivity_win_share=0.9,
        city="Munich",
    )
    assert h.beat and h.rediscovered
    assert "in this simulation" in h.text and "rediscover" in h.text.lower()


def test_headline_beat_needs_full_win() -> None:
    h = headline(
        station_overlap_real=0.1,
        chance_p95=0.4,
        champion_wins_full=False,
        sensitivity_win_share=1.0,
        city="Munich",
    )
    assert not h.beat


@pytest.mark.parametrize("name", ["munich", "berlin", "hamburg"])
@pytest.mark.parametrize(
    ("overlap", "wins", "share"),
    [(0.1, False, 0.0), (0.9, False, 0.0), (0.1, True, 1.0), (0.9, True, 1.0)],
)
def test_headline_names_its_own_city(name: str, overlap: float, wins: bool, share: float) -> None:
    display = load_city(name).display_name
    h = headline(
        station_overlap_real=overlap,
        chance_p95=0.4,
        champion_wins_full=wins,
        sensitivity_win_share=share,
        city=display,
    )
    assert display in h.text
    others = {"Munich", "Berlin", "Hamburg"} - {display}
    assert not any(o in h.text for o in others)


def test_sensitivity_cases() -> None:
    assert len(SENSITIVITY_CASES) == 12
    headway = [c for c in SENSITIVITY_CASES if "ubahn_headway_min" in c.parameters]
    assert len(headway) == 2
    assert all("sbahn_headway_min" in c.parameters for c in headway)
    assert sorted(c.factor for c in headway) == [0.7, 1.3]


def test_scaled_config_does_not_mutate() -> None:
    config = {"parameters": {"theta": {"value": 0.1}, "x": {"value": 2.0}}}
    out = scaled_config(config, ("theta",), 1.3)
    assert out["parameters"]["theta"]["value"] == pytest.approx(0.13)
    assert config["parameters"]["theta"]["value"] == 0.1
    assert out["parameters"]["x"]["value"] == 2.0


def test_station_cost_total() -> None:
    cost = NetworkCost(unique_track_km=10.0, stations=20, line_km=12.0, total=10 + 10 + 1.2)
    assert station_cost_total(cost, 0.5) == pytest.approx(cost.total)
    assert station_cost_total(cost, 0.65) == pytest.approx(10 + 13 + 1.2)


# ---------------------------------------------------------------------------
# budget-filling chance networks on a toy city


def _toy_city() -> CityInputs:
    # Candidates on a 1 km grid, 10 x 10; every candidate is a zone with uniform demand.
    g = np.arange(10, dtype=np.float64) * 1000.0
    xx, yy = np.meshgrid(g, g)
    cand = np.column_stack([xx.ravel(), yy.ravel()])
    n = cand.shape[0]
    trips = np.ones((n, n)) - np.eye(n)
    return CityInputs(
        candidate_xy=cand,
        zone_xy=cand.copy(),
        zone_weight=trips.sum(axis=0) + trips.sum(axis=1),
        trips=trips,
        cover_radius_m=600.0,
    )


TOY = _toy_city()
TOY_BUDGET = 40.0
TOY_LINES = 4


def _toy_cost(net: Network) -> float:
    """Track km between consecutive stops plus 0.5 per stop."""
    total = 0.0
    for line in net:
        xy = TOY.candidate_xy[line]
        total += float(np.hypot(*np.diff(xy, axis=0).T).sum()) / 1000.0 + 0.5 * len(line)
    return total


def test_chance_networks_fill_the_budget_and_are_valid() -> None:
    nets, failed = chance_networks(
        TOY, np.random.default_rng(3), 30, TOY_BUDGET, TOY_LINES, _toy_cost
    )
    assert len(nets) == 30
    assert failed >= 0
    for net in nets:
        assert is_valid(net, TOY, TOY_BUDGET, TOY_LINES, _toy_cost)
        assert _toy_cost(net) >= FILL_SHARE * TOY_BUDGET
        assert _toy_cost(net) <= TOY_BUDGET
    # Plain random networks, the old chance level, use far less of the budget on this city.
    rng = np.random.default_rng(3)
    plain = [random_network(TOY, rng, TOY_BUDGET, TOY_LINES, _toy_cost) for _ in range(30)]
    assert np.median([_toy_cost(n) for n in plain]) < FILL_SHARE * TOY_BUDGET


def test_chance_networks_are_deterministic() -> None:
    a, fa = chance_networks(TOY, np.random.default_rng(11), 10, TOY_BUDGET, TOY_LINES, _toy_cost)
    b, fb = chance_networks(TOY, np.random.default_rng(11), 10, TOY_BUDGET, TOY_LINES, _toy_cost)
    c, _ = chance_networks(TOY, np.random.default_rng(12), 10, TOY_BUDGET, TOY_LINES, _toy_cost)
    assert a == b and fa == fb
    assert a != c


def test_budget_filling_network_gives_up_when_the_budget_cannot_be_filled() -> None:
    # One line on a 10 km grid cannot cost 1000 units.
    net = budget_filling_network(TOY, np.random.default_rng(0), 1000.0, 1, _toy_cost, steps=20)
    assert net is None
    with pytest.raises(RuntimeError):
        chance_networks(TOY, np.random.default_rng(0), 1, 1000.0, 1, _toy_cost)


def test_cached_summaries_need_the_same_key(tmp_path: Path) -> None:
    lines = [[0, 1, 2]]
    summary = {"fitness_min": 1.5, "mean_time_min": 1.0}
    flows = np.zeros(3)
    _save_cache(
        tmp_path / FULL_RESULTS,
        {
            "champion": (network_key(lines, "c", "s"), FullResult(summary, flows)),
            "real": (network_key(lines, "other", "s"), FullResult(summary, flows)),
        },
    )
    nets = {"champion": lines, "real": lines, "baseline": []}
    assert cached_summaries(tmp_path, nets, "c", "s") == {"champion": summary}
    assert cached_summaries(tmp_path, {"champion": [[0, 1, 3]]}, "c", "s") == {}
    assert cached_summaries(tmp_path / "missing", nets, "c", "s") == {}
