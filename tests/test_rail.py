"""Rail, mode choice and cost checks beyond the reference tests."""

from __future__ import annotations

import math

import numpy as np
import pytest

from metro.cost import network_cost
from metro.modes import perceived_time, shares
from metro.rail import RailLine, access_times, station_times, zone_times

U = RailLine((0, 1, 2), (1500.0, 750.0), speed_kmh=45, dwell_s=30, headway_min=5)
S = RailLine((3, 1, 4), (2000.0, 1000.0), speed_kmh=60, dwell_s=40, headway_min=20)


def test_transfer_is_never_cheaper_than_the_penalty_allows() -> None:
    # Line U reaches station 1 from 0 and line S leaves it for 4. Any route from 0 to 4 must
    # alight, pay the transfer and board S. Nothing else connects them.
    for transfer in (0.0, 4.0, 100.0):
        times = station_times(5, [U, S], boarding_penalty_min=1.0, transfer_penalty_min=transfer)
        boarding_u = 5 / 2 + 1.0
        ride_u = 1500 * 60 / 45000 + 0.5
        boarding_s = 20 / 2 + 1.0
        ride_s = 1000 * 60 / 60000 + 40 / 60
        expected = boarding_u + ride_u + (boarding_s + transfer) + ride_s
        assert times[0, 4] == pytest.approx(expected)
        assert times[0, 4] >= transfer


def test_no_route_reboards_the_same_line_without_penalty() -> None:
    # Riding 0 -> 2 on U and staying on board costs no transfer penalty, even with a huge one.
    times = station_times(5, [U, S], boarding_penalty_min=1.0, transfer_penalty_min=1000.0)
    assert times[0, 2] == pytest.approx(
        5 / 2 + 1.0 + 1500 * 60 / 45000 + 0.5 + 750 * 60 / 45000 + 0.5
    )


def test_zone_times_match_brute_force() -> None:
    rng = np.random.default_rng(0)
    n_stations = 8
    lines = [
        RailLine((0, 3, 5, 1), (900.0, 1200.0, 700.0), 45, 30, 5),
        RailLine((2, 3, 6, 7), (800.0, 1100.0, 950.0), 60, 40, 20),
        RailLine((4, 5, 7), (600.0, 1000.0), 45, 30, 10),
    ]
    stations = station_times(n_stations, lines, boarding_penalty_min=1.0, transfer_penalty_min=4.0)
    station_xy = rng.uniform(0.0, 3000.0, size=(n_stations, 2))
    zone_xy = rng.uniform(0.0, 3000.0, size=(12, 2))
    access = access_times(zone_xy, station_xy, max_access_m=2000.0, walk_kmh=4.8)
    fast = zone_times(access, stations)

    for o in range(12):
        for d in range(12):
            if o == d:
                continue
            best = math.inf
            for i in range(n_stations):
                for j in range(n_stations):
                    if i == j:
                        continue
                    best = min(best, access[o, i] + stations[i, j] + access[d, j])
            assert fast[o, d] == pytest.approx(best) or (
                math.isinf(fast[o, d]) and math.isinf(best)
            )


def test_all_modes_unavailable_gives_zero_shares_and_infinite_w() -> None:
    times = {"walk": np.array([np.inf]), "rail": np.array([np.inf])}
    constants = {"walk": 0.0, "rail": 0.0}
    with np.errstate(all="raise"):
        share = shares(times, constants, theta=0.1)
        w = perceived_time(times, constants, theta=0.1)
    assert share["walk"][0] == 0.0
    assert share["rail"][0] == 0.0
    assert math.isinf(w[0])


def test_large_times_do_not_overflow() -> None:
    times = {"walk": np.array([1.0e6]), "rail": np.array([1.0e6 + 1.0])}
    constants = {"walk": 0.0, "rail": 0.0}
    share = shares(times, constants, theta=0.1)
    assert share["walk"][0] + share["rail"][0] == pytest.approx(1.0)
    w = perceived_time(times, constants, theta=0.1)
    assert np.isfinite(w[0])


def test_mismatched_track_length_is_rejected() -> None:
    with pytest.raises(ValueError):
        RailLine((0, 1, 2), (1500.0,), speed_kmh=45, dwell_s=30, headway_min=5)


def test_shared_pair_with_different_lengths_is_rejected() -> None:
    a = RailLine((0, 1), (1000.0,), speed_kmh=45, dwell_s=30, headway_min=5)
    b = RailLine((1, 0), (900.0,), speed_kmh=45, dwell_s=30, headway_min=5)
    with pytest.raises(ValueError):
        network_cost([a, b])


# Common lines. Track 1000 m at 60 km/h with no dwell is a 1-minute ride per hop.
def _line(stations: tuple[int, ...], headway: float) -> RailLine:
    return RailLine(
        stations, (1000.0,) * (len(stations) - 1), speed_kmh=60, dwell_s=0, headway_min=headway
    )


def test_two_lines_on_a_shared_pair_halve_the_combined_headway() -> None:
    # A and B both run 0 -> 1 every 10 min: the first train comes after 1 / (2 / 10) / 2 = 2.5.
    a = _line((0, 1, 2), 10)
    b = _line((0, 1, 3), 10)
    times = station_times(4, [a, b], boarding_penalty_min=1.0, transfer_penalty_min=4.0)
    assert times[0, 1] == pytest.approx(2.5 + 1.0 + 1.0)
    assert times[1, 0] == pytest.approx(2.5 + 1.0 + 1.0)
    # Unequal headways 10 and 5: 1 / (1/10 + 1/5) / 2.
    c = _line((0, 1, 3), 5)
    times = station_times(4, [a, c], boarding_penalty_min=1.0, transfer_penalty_min=4.0)
    assert times[0, 1] == pytest.approx(1 / (1 / 10 + 1 / 5) / 2 + 1.0 + 1.0)


def test_single_line_waits_half_its_headway() -> None:
    times = station_times(
        3, [_line((0, 1, 2), 10)], boarding_penalty_min=1.0, transfer_penalty_min=4.0
    )
    assert times[0, 1] == pytest.approx(5.0 + 1.0 + 1.0)
    assert times[0, 2] == pytest.approx(5.0 + 1.0 + 2.0)


def test_common_lines_continue_over_the_whole_shared_section() -> None:
    # 0 -> 2 is shared by both lines on both hops, so no transfer even with a huge penalty.
    a = _line((0, 1, 2, 3), 10)
    b = _line((0, 1, 2, 4), 10)
    times = station_times(5, [a, b], boarding_penalty_min=1.0, transfer_penalty_min=1000.0)
    assert times[0, 2] == pytest.approx(2.5 + 1.0 + 2.0)
    # Beyond the shared section only A reaches 3: board A at its own headway, no transfer.
    assert times[0, 3] == pytest.approx(5.0 + 1.0 + 3.0)


def test_leaving_the_shared_section_onto_another_line_pays_the_transfer() -> None:
    # A and B share 0-1-2. C runs 2 -> 3. Any route 0 -> 3 changes line at 2.
    a = _line((0, 1, 2), 10)
    b = _line((0, 1, 2), 10)
    c = _line((2, 3), 10)
    for transfer in (0.0, 4.0, 100.0):
        times = station_times(4, [a, b, c], boarding_penalty_min=1.0, transfer_penalty_min=transfer)
        expected = (2.5 + 1.0 + 2.0) + (5.0 + 1.0 + transfer) + 1.0
        assert times[0, 3] == pytest.approx(expected)


def test_common_wait_needs_the_lines_to_run_between_the_same_neighbours() -> None:
    # A and B both stop at 0 and 2, but B also stops at 1 between them: no common hop 0 -> 2.
    a = RailLine((0, 2), (2000.0,), speed_kmh=60, dwell_s=0, headway_min=10)
    b = _line((0, 1, 2), 10)
    times = station_times(3, [a, b], boarding_penalty_min=1.0, transfer_penalty_min=4.0)
    assert times[0, 2] == pytest.approx(5.0 + 1.0 + 2.0)


def test_nonpositive_headway_is_rejected() -> None:
    with pytest.raises(ValueError):
        RailLine((0, 1), (1000.0,), speed_kmh=45, dwell_s=30, headway_min=0)
