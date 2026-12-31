"""Reference tests for rail, mode choice and cost (Requirements 4.1-4.3, 4.5, 5.1, 5.3).

Interfaces. Station ids are 0-based integers, times are minutes, coordinates are metres.

``metro.rail``
    RailLine(stations, track_m, speed_kmh, dwell_s, headway_min)
        stations: ids in running order; track_m: one length per consecutive pair.
        Lines run in both directions.
    station_times(n_stations, lines, *, boarding_penalty_min, transfer_penalty_min)
        -> numpy array (n_stations, n_stations), street to street; inf if unreachable.
        The diagonal is unspecified.
    access_times(zone_xy, station_xy, *, max_access_m, walk_kmh)
        -> numpy array (zones, stations) of walking minutes; inf unless the station is one
        of the zone's four nearest within max_access_m (straight line, inclusive).
    zone_times(access, stations)
        -> numpy array (zones, zones): min over boarding station i != alighting station j of
        access[o, i] + stations[i, j] + access[d, j]; inf if none. Diagonal unspecified.

``metro.modes``  (times: mapping mode name -> array of minutes, inf = unavailable)
    shares(times, constants, *, theta) -> dict mode name -> array
    perceived_time(times, constants, *, theta) -> array, W in design section 5

``metro.cost``
    network_cost(lines) -> result with unique_track_km, stations, line_km, total
        lines: RailLine sequence (the U-Bahn lines only).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from metro.cost import network_cost
from metro.modes import perceived_time, shares
from metro.rail import RailLine, access_times, station_times, zone_times

# Five stations, two lines, one transfer at station 2.
#
#   U (45 km/h = 750 m/min, dwell 30 s = 0.5, headway 5):   0 -1500m- 1 -750m- 2
#   S (60 km/h = 1000 m/min, dwell 40 s = 2/3, headway 20): 3 -2000m- 2 -1000m- 4
#
#   boarding U = 5/2 + 1 = 3.5          boarding S = 20/2 + 1 = 11
#   ride 0-1 = 1500/750 + 0.5 = 2.5     ride 1-2 = 750/750 + 0.5 = 1.5
#   ride 3-2 = 2 + 2/3 = 8/3            ride 2-4 = 1 + 2/3 = 5/3
#   transfer = alight (0) + board the other line + 4
U = RailLine((0, 1, 2), (1500.0, 750.0), speed_kmh=45, dwell_s=30, headway_min=5)
S = RailLine((3, 2, 4), (2000.0, 1000.0), speed_kmh=60, dwell_s=40, headway_min=20)
PENALTIES = {"boarding_penalty_min": 1.0, "transfer_penalty_min": 4.0}

# Walking: sqrt(d^2 + 350^2) * 1.3 metres at 4.8 km/h = 80 m/min.
#   d = 0    -> 350 * 1.3 = 455 m  -> 5.6875 min
#   d = 840  -> 910 * 1.3 = 1183 m -> 14.7875 min
#   d = 1200 -> 1250 * 1.3 = 1625 m -> 20.3125 min
WALK = {"max_access_m": 1200.0, "walk_kmh": 4.8}
AT_STATION = 5.6875


@pytest.mark.parametrize(
    ("origin", "destination", "expected"),
    [
        (0, 1, 3.5 + 2.5),
        (0, 2, 3.5 + 2.5 + 1.5),
        (3, 4, 11 + 8 / 3 + 5 / 3),  # stays on board: no second wait or penalty
        (0, 3, 3.5 + 4 + (11 + 4) + 8 / 3),  # = 25.1667
        (3, 0, 11 + 8 / 3 + (3.5 + 4) + 4),  # = 25.1667
        (0, 4, 3.5 + 4 + (11 + 4) + 5 / 3),  # = 24.1667
        (4, 0, 11 + 5 / 3 + (3.5 + 4) + 4),
    ],
)
def test_five_station_times(origin: int, destination: int, expected: float) -> None:
    times = station_times(5, [U, S], **PENALTIES)
    assert times[origin, destination] == pytest.approx(expected)


def test_unserved_station_is_unreachable() -> None:
    times = station_times(5, [U], **PENALTIES)
    assert math.isinf(times[0, 3])
    assert math.isinf(times[3, 0])


def test_access_walk_and_limit() -> None:
    zones = [(0.0, 0.0)]
    stations = [(0.0, 0.0), (0.0, 840.0), (-1200.0, 0.0), (1201.0, 0.0)]
    walk = access_times(zones, stations, **WALK)
    assert walk[0, :3] == pytest.approx([AT_STATION, 14.7875, 20.3125])
    assert math.isinf(walk[0, 3])


def test_only_four_nearest_stations() -> None:
    stations = [(500.0, 0.0), (100.0, 0.0), (200.0, 0.0), (300.0, 0.0), (400.0, 0.0)]
    walk = access_times([(0.0, 0.0)], stations, **WALK)
    assert list(np.isfinite(walk[0])) == [False, True, True, True, True]


def test_zone_to_zone_and_no_station_in_reach() -> None:
    stations = [(10_000.0 * i, 0.0) for i in range(5)]
    zones = [(0.0, 0.0), (40_000.0, 0.0), (90_000.0, 0.0), (0.0, 840.0)]
    access = access_times(zones, stations, **WALK)
    times = zone_times(access, station_times(5, [U, S], **PENALTIES))
    door_to_door = AT_STATION + (3.5 + 4 + 15 + 5 / 3) + AT_STATION
    assert times[0, 1] == pytest.approx(door_to_door)
    assert math.isinf(times[0, 2]) and math.isinf(times[2, 0])
    # Zones 0 and 3 reach only the same station, so there is no rail trip between them.
    assert math.isinf(times[0, 3])


# Mode choice, theta = 0.1. time + constant: walk 30+0, cycle 15+5, car 10+10, rail 20+0,
# so exp(-theta * g) is e^-3, e^-2, e^-2, e^-2.
CONSTANTS = {"walk": 0.0, "cycle": 5.0, "car": 10.0, "rail": 0.0}
TIMES = {
    "walk": np.array([30.0, 30.0]),
    "cycle": np.array([15.0, 15.0]),
    "car": np.array([10.0, 10.0]),
    "rail": np.array([20.0, np.inf]),
}


def test_logit_shares() -> None:
    share = shares(TIMES, CONSTANTS, theta=0.1)
    total = math.exp(-3) + 3 * math.exp(-2)
    assert share["walk"][0] == pytest.approx(math.exp(-3) / total)
    for mode in ("cycle", "car", "rail"):
        assert share[mode][0] == pytest.approx(math.exp(-2) / total)
    assert share["rail"][1] == 0.0
    assert sum(share.values()) == pytest.approx([1.0, 1.0])


def test_perceived_time_and_adding_rail_never_raises_it() -> None:
    w = perceived_time(TIMES, CONSTANTS, theta=0.1)
    assert w[0] == pytest.approx(-10 * math.log(math.exp(-3) + 3 * math.exp(-2)))
    assert w[1] == pytest.approx(-10 * math.log(math.exp(-3) + 2 * math.exp(-2)))
    assert w[0] < w[1]


# Cost = 1.0 * unique km + 0.5 * stations + 0.1 * line km.
#   X: 0 -1.5- 1 -0.75- 2   (2.25 line km)
#   Y: 2 -0.75- 1 -2.0- 3   (2.75 line km), shares 1-2 with X, run the other way
#   unique = 1.5 + 0.75 + 2.0 = 4.25; stations {0,1,2,3} = 4; line km = 5.0
#   total = 4.25 + 2.0 + 0.5 = 6.75
def test_cost_counts_shared_track_once_and_service_on_every_line() -> None:
    x = RailLine((0, 1, 2), (1500.0, 750.0), speed_kmh=45, dwell_s=30, headway_min=5)
    y = RailLine((2, 1, 3), (750.0, 2000.0), speed_kmh=45, dwell_s=30, headway_min=5)
    cost = network_cost([x, y])
    assert cost.unique_track_km == pytest.approx(4.25)
    assert cost.stations == 4
    assert cost.line_km == pytest.approx(5.0)
    assert cost.total == pytest.approx(6.75)
