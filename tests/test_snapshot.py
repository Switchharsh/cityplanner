"""Snapshot checks on small synthetic inputs. No network and no raw data."""

from __future__ import annotations

import math
import struct
from pathlib import Path

import pytest
import shapely
from shapely.geometry import Point, Polygon

from metro.fetch import Bbox
from metro.roads import Network
from metro.snapshot import (
    Osm,
    RoadClass,
    Snapshot,
    SnapshotError,
    StationAlias,
    _Seg,
    build_candidates,
    build_rail,
    connect_zones,
    gpkg_wkb,
    load_osm,
    merge_degree_two,
    metres,
    normalise_attraction,
    parse_speed,
    require_nonempty,
    road_segments,
    snap_points,
)

BOX = Bbox(south=48.10, west=11.50, north=48.11, east=11.52)


def _osm(
    coords: dict[int, tuple[float, float]],
    ways: dict[int, tuple[list[int], dict[str, str]]],
    **kwargs: object,
) -> Osm:
    osm = Osm(name="synthetic.json", coords=coords, ways=ways)
    for key, value in kwargs.items():
        setattr(osm, key, value)
    return osm


def _lonlat(n: int, lon0: float = 11.5) -> dict[int, tuple[float, float]]:
    return {i + 1: (lon0 + 0.001 * i, 48.1) for i in range(n)}


def test_oneway_and_direction() -> None:
    coords = _lonlat(3)
    ways: dict[int, tuple[list[int], dict[str, str]]] = {
        10: ([1, 2, 3], {"highway": "tertiary"}),
        11: ([1, 2], {"highway": "tertiary", "oneway": "-1"}),
        12: ([2, 3], {"highway": "motorway"}),
        13: ([1, 3], {"highway": "tertiary", "oneway": "yes"}),
    }
    classes = {"tertiary": RoadClass(40, 1, 600), "motorway": RoadClass(100, 2, 2000)}
    xy = dict(zip(coords, metres(list(coords.values())), strict=True))
    segs = road_segments(_osm(coords, ways), classes, xy)
    arcs = sorted((s.tail, s.head) for s in segs if s.cls == "tertiary")
    # way 10 both ways (4 arcs), way 11 reversed (2 -> 1), way 13 forward (1 -> 3)
    assert arcs.count((2, 1)) == 2
    assert (1, 2) in arcs and (2, 3) in arcs and (3, 2) in arcs and (1, 3) in arcs
    assert (3, 1) not in arcs
    motorway = [(s.tail, s.head) for s in segs if s.cls == "motorway"]
    assert motorway == [(2, 3)]


def test_roundabout_is_one_way() -> None:
    coords = _lonlat(2)
    ways = {5: ([1, 2], {"highway": "primary", "junction": "roundabout"})}
    classes = {"primary": RoadClass(50, 1, 900)}
    xy = dict(zip(coords, metres(list(coords.values())), strict=True))
    segs = road_segments(_osm(coords, ways), classes, xy)
    assert [(s.tail, s.head) for s in segs] == [(1, 2)]


def test_parse_speed_accepts_kmh_and_mph() -> None:
    assert parse_speed("50") == 50.0
    assert parse_speed("30 mph") == pytest.approx(48.2803, rel=1e-4)
    assert parse_speed("DE:urban") is None


def _seg(tail: int, head: int, cls: str = "primary", speed: float = 50.0) -> _Seg:
    line = [(float(tail) * 100, 0.0), (float(head) * 100, 0.0)]
    return _Seg(tail, head, line, cls, speed, 1, 900)


def test_degree_two_merge_preserves_length_and_direction() -> None:
    segs = [_seg(1, 2), _seg(2, 3), _seg(3, 4)]
    merged = merge_degree_two(segs)
    assert [(s.tail, s.head) for s in merged] == [(1, 4)]
    length = sum(
        math.dist(a, b) for a, b in zip(merged[0].coords, merged[0].coords[1:], strict=False)
    )
    assert length == pytest.approx(300.0)


def test_degree_two_merge_keeps_both_directions_and_skips_speed_change() -> None:
    both = [_seg(1, 2), _seg(2, 3), _seg(3, 2), _seg(2, 1)]
    merged = merge_degree_two(both)
    assert sorted((s.tail, s.head) for s in merged) == [(1, 3), (3, 1)]
    mixed = [_seg(1, 2), _seg(2, 3, speed=30.0), _seg(3, 4, speed=30.0)]
    assert len(merge_degree_two(mixed)) == 2


def test_three_connectors_per_zone() -> None:
    road = [(0.0, 0.0), (100.0, 0.0), (200.0, 0.0), (300.0, 0.0), (400.0, 0.0)]
    zones = [(10.0, 5.0), (390.0, 0.0)]
    connector = RoadClass(30.0, 1, 100000.0)
    links = connect_zones(zones, road, len(road), connector)
    assert len(links) == 2 * 3 * 2
    for z, zone_xy in enumerate(zones):
        zone_node = len(road) + z
        to_zone = [lk for lk in links if lk.tail == zone_node]
        from_zone = [lk for lk in links if lk.head == zone_node]
        assert len(to_zone) == 3 and len(from_zone) == 3
        nearest = sorted(range(len(road)), key=lambda i: math.dist(road[i], zone_xy))[:3]
        assert sorted(lk.head for lk in to_zone) == sorted(nearest)
        assert all(lk.road_class == "connector" for lk in links)


def test_candidate_under_water_is_excluded() -> None:
    west_water = Polygon(metres([(11.40, 48.00), (11.51, 48.00), (11.51, 48.30), (11.40, 48.30)]))
    kept, shares = build_candidates(BOX, [west_water])
    assert kept, "some candidates should remain on land"
    assert all(shares[c] > 0.5 for c in shares if c not in kept)
    from metro.snapshot import cell_centre

    assert all(cell_centre(c)[0] > 11.505 for c in kept)


def test_attraction_totals_equal_productions() -> None:
    raw = {"8a1": 1.0, "8a2": 3.0, "8a3": 0.0}
    scaled = normalise_attraction(raw, 8.0)
    assert sum(scaled.values()) == pytest.approx(8.0)
    assert scaled["8a2"] == pytest.approx(6.0)


def test_attraction_without_features_raises() -> None:
    with pytest.raises(SnapshotError, match="attraction"):
        normalise_attraction({"8a1": 0.0}, 5.0)


def test_merging_two_directions_and_duplicate_platforms() -> None:
    lon = 11.5
    coords = {
        1: (lon, 48.1),
        2: (lon + 0.01, 48.1),
        3: (lon + 0.02, 48.1),
        4: (lon + 0.00003, 48.1),  # duplicate platform of station 1, about 2 m away
    }
    tags = {1: {"name": "A"}, 2: {"name": "B"}, 3: {"name": "C"}, 4: {"name": "A"}}
    ways: dict[int, tuple[list[int], dict[str, str]]] = {100: ([1, 2], {}), 101: ([2, 3], {})}
    way_members = [{"type": "way", "ref": 100, "role": ""}, {"type": "way", "ref": 101, "role": ""}]
    forward = {
        "id": 900,
        "tags": {"ref": "U1", "route": "subway"},
        "members": [{"type": "node", "ref": n, "role": "stop"} for n in (1, 2, 3)] + way_members,
    }
    backward = {
        "id": 901,
        "tags": {"ref": "U1", "route": "subway"},
        "members": [{"type": "node", "ref": n, "role": "stop"} for n in (3, 2, 4)] + way_members,
    }
    osm = _osm(coords, ways, node_tags=tags, relations=[forward, backward])
    box = Bbox(south=48.0, west=11.0, north=48.3, east=12.0)
    rail = build_rail([("U", osm, ["U1"])], None, box)
    assert sorted(rail.stations) == [1, 2, 3]
    (line,) = rail.lines
    assert line.stations == [1, 2, 3]
    assert len(line.edges) == 2
    assert {(e.a, e.b) for e in line.edges} == {(1, 2), (2, 3)}
    assert all(not e.fallback for e in line.edges)
    assert all(650.0 < e.track_m < 800.0 for e in line.edges)


def test_snap_shift_is_distance_to_nearest_target() -> None:
    result = snap_points([(0.0, 0.0), (190.0, 0.0)], [(3.0, 4.0), (200.0, 0.0)])
    assert result[0][0] == 0 and result[0][1] == pytest.approx(5.0)
    assert result[1][0] == 1 and result[1][1] == pytest.approx(10.0)


def test_gpkg_header_is_stripped() -> None:
    wkb = bytes(shapely.to_wkb(Point(1.0, 2.0)))
    header = b"GP" + bytes([0, 1]) + struct.pack("<i", 3857)
    assert gpkg_wkb(header + wkb) == wkb
    with_envelope = b"GP" + bytes([0, 1 | (1 << 1)]) + struct.pack("<i", 3857) + b"\0" * 32
    assert gpkg_wkb(with_envelope + wkb) == wkb


def test_empty_layer_raises(tmp_path: Path) -> None:
    path = tmp_path / "osm_empty.json"
    path.write_text('{"elements": []}', encoding="utf-8")
    with pytest.raises(SnapshotError, match="osm_empty.json"):
        load_osm(path)
    with pytest.raises(SnapshotError, match="water"):
        require_nonempty("water", 0)


def test_connectors_convert_to_network() -> None:
    road = [(0.0, 0.0), (100.0, 0.0)]
    links = connect_zones([(50.0, 10.0)], road, len(road), RoadClass(30.0, 1, 1e5))
    net = Network(
        n_nodes=3,
        tail=[lk.tail for lk in links],
        head=[lk.head for lk in links],
        capacity=[lk.capacity_vph for lk in links],
        free_flow_time=[lk.free_flow_min for lk in links],
        b=[0.15] * len(links),
        power=[4.0] * len(links),
    )
    assert net.n_links == len(links)


def test_to_network_marks_exactly_the_zone_nodes_no_through() -> None:
    road = [(0.0, 0.0), (100.0, 0.0)]
    zones = [(50.0, 10.0), (60.0, 12.0)]
    links = connect_zones(zones, road, len(road), RoadClass(30.0, 1, 1e5))
    node_xy = [*road, *zones]
    snap = Snapshot(
        zones=[],
        candidates=[],
        candidate_edges=[],
        node_lonlat=list(node_xy),
        node_xy=node_xy,
        n_road_nodes=len(road),
        links=links,
        water=[],
        b=0.15,
        power=4.0,
    )
    net = snap.to_network()
    assert net.n_nodes == len(node_xy)
    assert list(net.no_through) == [2, 3]


def test_two_way_lanes_are_per_direction() -> None:
    coords = _lonlat(4)
    ways: dict[int, tuple[list[int], dict[str, str]]] = {
        20: ([1, 2], {"highway": "primary", "lanes": "4"}),
        21: ([2, 3], {"highway": "primary", "lanes": "3"}),
        22: ([3, 4], {"highway": "primary", "lanes": "4", "lanes:forward": "3"}),
        23: ([1, 3], {"highway": "primary", "lanes": "2", "oneway": "yes"}),
        24: ([4, 1], {"highway": "primary"}),
    }
    classes = {"primary": RoadClass(50, 1, 900)}
    xy = dict(zip(coords, metres(list(coords.values())), strict=True))
    segs = road_segments(_osm(coords, ways), classes, xy)
    lanes = {(s.tail, s.head): s.lanes for s in segs}
    assert lanes[(1, 2)] == lanes[(2, 1)] == 2  # 4 in total, 2 each way
    assert lanes[(2, 3)] == lanes[(3, 2)] == 1  # odd total 3: floor(3 / 2), minimum 1
    assert lanes[(3, 4)] == 3  # lanes:forward wins
    assert lanes[(4, 3)] == 2  # backward from total 4 // 2
    assert lanes[(1, 3)] == 2  # one-way keeps the total
    assert lanes[(4, 1)] == lanes[(1, 4)] == 1  # no tag: class default, per direction


def test_edge_is_dropped_when_track_passes_another_station() -> None:
    lon = 11.5
    coords = {1: (lon, 48.1), 2: (lon + 0.01, 48.1), 3: (lon + 0.02, 48.1)}
    ways: dict[int, tuple[list[int], dict[str, str]]] = {
        100: ([1, 2], {}),
        101: ([2, 3], {}),
    }
    way_members = [{"type": "way", "ref": 100, "role": ""}, {"type": "way", "ref": 101, "role": ""}]
    full = {
        "id": 900,
        "tags": {"ref": "S1", "route": "train"},
        "members": [{"type": "node", "ref": n, "role": "stop"} for n in (1, 2, 3)] + way_members,
    }
    # This variant lacks the stop at node 2, so its 1-3 path runs through station 2.
    missing = {
        "id": 901,
        "tags": {"ref": "S1", "route": "train"},
        "members": [{"type": "node", "ref": n, "role": "stop"} for n in (1, 3)] + way_members,
    }
    osm = _osm(coords, ways, relations=[full, missing])
    box = Bbox(south=48.0, west=11.0, north=48.3, east=12.0)
    rail = build_rail([("S", osm, ["S1"])], None, box)
    (line,) = rail.lines
    assert line.stations == [1, 2, 3]
    assert {(e.a, e.b) for e in line.edges} == {(1, 2), (2, 3)}
    assert rail.skipped_edges == 1


def _alias_osm() -> Osm:
    # Station 1 is an S-Bahn stop 336 m from U-Bahn stop 2. Stop 3 is a separate station.
    coords = {1: (11.5, 48.1), 2: (11.5045, 48.1), 3: (11.51, 48.1)}
    ways: dict[int, tuple[list[int], dict[str, str]]] = {
        100: ([2, 3], {}),
        101: ([1, 3], {}),
    }
    tags = {1: {"name": "Alt Name (tief)"}, 2: {"name": "Hauptbahnhof"}, 3: {"name": "B"}}
    relations = [
        {
            "id": 900,
            "tags": {"ref": "U1", "route": "subway"},
            "members": [{"type": "node", "ref": n, "role": "stop"} for n in (2, 3)]
            + [{"type": "way", "ref": 100, "role": ""}],
        },
        {
            "id": 901,
            "tags": {"ref": "S1", "route": "train"},
            "members": [{"type": "node", "ref": n, "role": "stop"} for n in (1, 3)]
            + [{"type": "way", "ref": 101, "role": ""}],
        },
    ]
    return _osm(coords, ways, node_tags=tags, relations=relations)


_BOX = Bbox(south=48.0, west=11.0, north=48.3, east=12.0)


def test_alias_merges_names_and_keeps_u_stop_id() -> None:
    alias = StationAlias("Central", ("Alt Name (tief)", "Hauptbahnhof"))
    rail = build_rail(
        [("U", _alias_osm(), ["U1"]), ("S", _alias_osm(), ["S1"])], None, _BOX, (alias,)
    )
    assert sorted(rail.stations) == [2, 3]
    assert rail.stations[2].name == "Central"
    assert rail.stations[2].lon == pytest.approx(11.5045)
    assert {line.ref: line.stations for line in rail.lines} == {"U1": [2, 3], "S1": [2, 3]}
    assert rail.stations[2].lines == ["U1", "S1"]


def test_alias_without_aliases_keeps_stations_apart() -> None:
    rail = build_rail([("U", _alias_osm(), ["U1"]), ("S", _alias_osm(), ["S1"])], None, _BOX)
    assert sorted(rail.stations) == [1, 2, 3]


def test_alias_name_missing_from_data_raises() -> None:
    alias = StationAlias("Central", ("Alt Name (tief)", "Nicht da"))
    with pytest.raises(SnapshotError, match="Nicht da"):
        build_rail([("S", _alias_osm(), ["S1"])], None, _BOX, (alias,))


def test_alias_stops_too_far_apart_raise() -> None:
    alias = StationAlias("Central", ("Alt Name (tief)", "B"))
    with pytest.raises(SnapshotError, match="apart"):
        build_rail([("S", _alias_osm(), ["S1"])], None, _BOX, (alias,))


def test_rail_json_interchanges_are_one_station_with_all_lines() -> None:
    import json

    root = Path(__file__).resolve().parents[1]
    doc = json.loads((root / "data" / "munich" / "rail.json").read_text(encoding="utf-8"))
    groups = {
        "München Hauptbahnhof": {
            "S1",
            "S2",
            "S3",
            "S4",
            "S5",
            "S6",
            "S7",
            "S8",
            "U1",
            "U2",
            "U4",
            "U5",
            "U7",
            "U8",
        },  # fmt: skip
        "Pasing": {"S3", "S4", "S5", "S6", "S8", "S20"},
    }
    old_names = {"München Hauptbahnhof (tief)", "München Hbf Gleis 27-36", "Hauptbahnhof"}
    old_names |= {"München-Pasing"}
    names = [s["name"] for s in doc["stations"]]
    assert not old_names & set(names)
    for name, lines in groups.items():
        matches = [s for s in doc["stations"] if s["name"] == name]
        assert len(matches) == 1, name
        assert lines <= set(matches[0]["lines"]), name
