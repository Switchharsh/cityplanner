"""Delhi and New York (task 17 follow-up) and the per-city build options. No downloads."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from metro import fetch
from metro.city import CityError, load_city
from metro.fetch import Bbox
from metro.snapshot import Link, Osm, build_rail, metres, simplify_links, snapshot_crs

ROOT = Path(__file__).resolve().parents[1]
NEW_CITIES = ("delhi", "newyork")


def test_delhi_config_loads() -> None:
    city = load_city("delhi")
    assert city.display_name == "Delhi"
    assert city.projection == "EPSG:32643"
    assert city.kontur_prefix == "kontur_population_IN_"
    assert city.hdx_package_url.endswith("id=kontur-population-india")
    assert (city.population_min, city.population_max) == (15_000_000, 35_000_000)
    assert city.subway.refs[:9] == tuple(str(i) for i in range(1, 10))
    assert {"AEx", "Aqua Line", "RMGL"} <= set(city.subway.refs)
    assert city.sbahn.refs == ("Delhi–Meerut RapidX",)
    assert city.osm_filters.subway_station_networks == city.subway.station_networks
    assert city.road_simplify_m is None and city.line_station_merge_m is None
    assert city.run_config is None
    assert city.web_data == ROOT / "web" / "public" / "data" / "delhi"


def test_newyork_config_loads() -> None:
    city = load_city("newyork")
    assert city.display_name == "New York"
    assert city.projection == "EPSG:32618"
    assert city.kontur_prefix == "kontur_population_US_"
    assert city.hdx_package_url.endswith("id=kontur-population-united-states-of-america")
    assert (city.population_min, city.population_max) == (8_000_000, 14_000_000)
    assert len(city.subway.refs) == 23 and "S" in city.subway.refs
    assert not {"<6>", "<7>", "<F>"} & set(city.subway.refs)
    assert {"SIR", "NWK–WTC", "Port Washington", "NEC"} <= set(city.sbahn.refs)
    assert city.subway.station_networks is None
    assert city.road_simplify_m == 5.0
    assert city.line_station_merge_m == 400.0
    assert city.study_area == Bbox(south=40.49, west=-74.28, north=40.93, east=-73.72)


@pytest.mark.parametrize("name", NEW_CITIES)
def test_parameters_are_munich_values_marked_assumption(name: str) -> None:
    munich = yaml.safe_load((ROOT / "config" / "munich.yaml").read_text(encoding="utf-8"))
    doc = yaml.safe_load((ROOT / "config" / f"{name}.yaml").read_text(encoding="utf-8"))
    assert "study_area" not in doc
    assert set(doc["parameters"]) == set(munich["parameters"])
    for key, entry in doc["parameters"].items():
        assert entry["status"] == "assumption", key
        if key != "car_peak_time_factor":
            assert entry["value"] == munich["parameters"][key]["value"], key
    assert doc["road_classes"] == munich["road_classes"]
    assert doc["attraction_weights"] == munich["attraction_weights"]


@pytest.mark.parametrize("name", NEW_CITIES)
def test_committed_snapshot_matches_its_city(name: str) -> None:
    city = load_city(name)
    if not city.snapshot_path.is_file():
        pytest.skip(f"no snapshot for {name}")
    snap = json.loads(city.snapshot_path.read_text(encoding="utf-8"))
    assert snapshot_crs(snap) == city.projection
    manifest = json.loads(city.manifest_path.read_text(encoding="utf-8"))
    assert manifest["city"] == name


def _write_city(root: Path, name: str, **changes: Any) -> None:
    doc = yaml.safe_load((ROOT / "config" / "cities" / "hamburg.yaml").read_text("utf-8"))
    doc.update(changes)
    (root / "config" / "cities").mkdir(parents=True, exist_ok=True)
    (root / "config" / "cities" / f"{name}.yaml").write_text(yaml.safe_dump(doc), "utf-8")
    (root / "config" / f"{name}.yaml").write_text("parameters: {}\n", "utf-8")


def test_build_options_are_checked(tmp_path: Path) -> None:
    _write_city(tmp_path, "extra", build={"zone_res": 7})
    with pytest.raises(CityError, match="build.zone_res"):
        load_city("extra", tmp_path)
    _write_city(tmp_path, "zero", build={"road_simplify_m": 0})
    with pytest.raises(CityError, match="positive"):
        load_city("zero", tmp_path)
    _write_city(tmp_path, "flag", build={"line_station_merge_m": True})
    with pytest.raises(CityError, match="positive"):
        load_city("flag", tmp_path)
    _write_city(tmp_path, "ok", build={"road_simplify_m": 5, "line_station_merge_m": 300})
    city = load_city("ok", tmp_path)
    assert (city.road_simplify_m, city.line_station_merge_m) == (5.0, 300.0)


def test_station_networks_must_be_a_regex(tmp_path: Path) -> None:
    doc = yaml.safe_load((ROOT / "config" / "cities" / "hamburg.yaml").read_text("utf-8"))
    osm = doc["osm"]
    osm["subway"]["station_networks"] = "Hoch(bahn"
    _write_city(tmp_path, "badre", osm=osm)
    with pytest.raises(CityError, match="station_networks"):
        load_city("badre", tmp_path)


def test_existing_cities_keep_the_defaults() -> None:
    for name in ("munich", "berlin", "hamburg"):
        city = load_city(name)
        assert city.subway.station_networks is None
        assert city.osm_filters.subway_station_networks is None
        assert city.road_simplify_m is None and city.line_station_merge_m is None


# ---------------------------------------------------------------- study-area check


def test_station_points_can_be_limited_to_networks() -> None:
    def node(lat: float, lon: float, **tags: str) -> dict[str, Any]:
        return {"type": "node", "lat": lat, "lon": lon, "tags": {"station": "subway", **tags}}

    data = {
        "elements": [
            node(28.6, 77.2, network="Delhi Metro"),
            node(29.07, 77.7, network="RapidX"),
            node(28.5, 77.1),
        ]
    }
    assert len(fetch.subway_station_points(data)) == 3
    assert fetch.subway_station_points(data, "Delhi Metro|Noida Metro") == [(28.6, 77.2)]
    # The regex must match the whole tag.
    assert fetch.subway_station_points(data, "Rapid") == []


# ---------------------------------------------------------------- build options


def test_simplify_links_keeps_ends_and_length() -> None:
    straight = [(0.0, 0.0), (50.0, 1.0), (100.0, 0.0), (150.0, 30.0)]
    link = Link(0, 1, 123.0, 50.0, 1, "primary", 900.0, straight)
    connector = Link(1, 2, 10.0, 30.0, 1, "connector", 1e5, [])
    out = simplify_links([link, connector], 5.0)
    assert out[0].coords == [(0.0, 0.0), (100.0, 0.0), (150.0, 30.0)]
    assert out[0].length_m == 123.0 and out[0].road_class == "primary"
    assert out[1].coords == []
    assert link.coords == straight  # the input is not changed


def _two_direction_line() -> Osm:
    """One line, stops A-B-C; each direction maps its own A and B stop ~250 m apart."""
    coords = {
        1: (11.500, 48.1),
        2: (11.510, 48.1),
        3: (11.520, 48.1),
        4: (11.50335, 48.1),  # A, other direction, ~250 m east of 1
        5: (11.51335, 48.1),  # B, other direction, ~250 m east of 2
    }
    names = {1: "A", 2: "B", 3: "C", 4: "A", 5: "B"}
    ways: dict[int, tuple[list[int], dict[str, str]]] = {100: ([1, 4, 2, 5, 3], {})}
    way = [{"type": "way", "ref": 100, "role": ""}]
    forward = {
        "id": 900,
        "tags": {"ref": "1"},
        "members": [{"type": "node", "ref": n, "role": "stop"} for n in (1, 2, 3)] + way,
    }
    backward = {
        "id": 901,
        "tags": {"ref": "1"},
        "members": [{"type": "node", "ref": n, "role": "stop"} for n in (3, 5, 4)] + way,
    }
    osm = Osm(name="synthetic.json", coords=coords, ways=ways)
    osm.node_tags = {n: {"name": name} for n, name in names.items()}
    osm.relations = [forward, backward]
    return osm


def test_line_merge_joins_far_stop_positions_of_one_line() -> None:
    box = Bbox(south=48.0, west=11.0, north=48.3, east=12.0)
    apart = build_rail([("U", _two_direction_line(), ["1"])], None, box)
    assert len(apart.stations) == 5
    merged = build_rail([("U", _two_direction_line(), ["1"])], None, box, line_merge_m=300.0)
    assert sorted(merged.stations) == [1, 2, 3]
    (line,) = merged.lines
    assert {(e.a, e.b) for e in line.edges} == {(1, 2), (2, 3)}
    # A merged station sits at the mean of its stop positions.
    a = merged.stations[1]
    assert a.lon == pytest.approx((11.500 + 11.50335) / 2)
    (xy,) = metres([(a.lon, a.lat)])
    assert (a.x, a.y) == pytest.approx(xy)
    assert merged.stations[3].lon == 11.520  # a single stop keeps its position


def test_line_merge_leaves_other_lines_apart() -> None:
    box = Bbox(south=48.0, west=11.0, north=48.3, east=12.0)
    osm = _two_direction_line()
    osm.relations[1]["tags"] = {"ref": "2"}
    rail = build_rail([("U", osm, ["1", "2"])], None, box, line_merge_m=300.0)
    assert len(rail.stations) == 5
