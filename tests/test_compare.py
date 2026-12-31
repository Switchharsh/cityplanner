"""Comparison helpers on synthetic geometry (design section 8, requirement 7)."""

from __future__ import annotations

import numpy as np
import pytest

from metro.city import load_city
from metro.compare import (
    SENSITIVITY_CASES,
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
