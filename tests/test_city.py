"""Per-city configuration (requirement 11). No test downloads anything."""

from __future__ import annotations

import io
import json
import urllib.request
from pathlib import Path
from typing import IO, Any

import pytest
import yaml

from metro import cli, fetch, validate
from metro.city import DEFAULT_CITY, CityError, available_cities, load_city, parse_city
from metro.evaluate import _running_order, _running_orders
from metro.snapshot import DEFAULT_CRS, metres, snapshot_crs

ROOT = Path(__file__).resolve().parents[1]
CITIES = ("munich", "berlin", "hamburg")


def test_every_city_has_a_valid_config() -> None:
    assert set(CITIES) <= set(available_cities())
    for name in CITIES:
        city = load_city(name)
        assert city.name == name
        assert city.config_path == ROOT / "config" / f"{name}.yaml"
        assert city.data_dir == ROOT / "data" / name
        assert city.population_min < city.population_max
        assert city.subway.refs and city.sbahn.refs
        params = yaml.safe_load(city.config_path.read_text(encoding="utf-8"))
        assert "parameters" in params and "road_classes" in params


def test_munich_city_keys_are_the_former_code_constants() -> None:
    city = load_city("munich")
    assert DEFAULT_CITY == "munich"
    assert city.projection == "EPSG:25832"
    assert (city.population_min, city.population_max) == (1_200_000, 2_500_000)
    assert city.subway.refs == tuple(f"U{i}" for i in range(1, 9))
    assert city.sbahn.refs == (*(f"S{i}" for i in range(1, 9)), "S20")
    assert city.kontur_prefix == "kontur_population_DE_"
    assert city.evaluation_report == ROOT / "runs" / "evaluation.json"
    assert city.web_data == ROOT / "web" / "public" / "data" / "munich"
    assert city.run_config == ROOT / "config" / "run.yaml"
    # The study area moved to the city file; the copy in config/munich.yaml must agree.
    assert fetch.load_study_area(ROOT / "config" / "munich.yaml") == city.study_area


def test_other_cities_use_their_own_projection_and_paths() -> None:
    berlin, hamburg = load_city("berlin"), load_city("hamburg")
    assert berlin.projection == "EPSG:25833"
    assert hamburg.projection == "EPSG:25832"
    assert berlin.run_config is None
    assert berlin.evaluation_report == ROOT / "runs" / "berlin" / "evaluation.json"
    assert hamburg.web_data == ROOT / "web" / "public" / "data" / "hamburg"
    assert berlin.population_dir == hamburg.population_dir == ROOT / "data" / "raw" / "kontur"


@pytest.mark.parametrize("name", CITIES)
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


def test_load_city_rejects_bad_configs(tmp_path: Path) -> None:
    with pytest.raises(CityError, match="not found"):
        load_city("nowhere", tmp_path)
    with pytest.raises(CityError, match="invalid city name"):
        load_city("../munich", tmp_path)
    _write_city(tmp_path, "geo", projection="EPSG:4326")
    with pytest.raises(CityError, match="metres"):
        load_city("geo", tmp_path)
    _write_city(tmp_path, "pop", population={"min": 5, "max": 1})
    with pytest.raises(CityError, match="population"):
        load_city("pop", tmp_path)
    _write_city(tmp_path, "rail", osm={"stop_networks": "X", "subway": {}, "sbahn": {}})
    with pytest.raises(CityError, match="refs"):
        load_city("rail", tmp_path)
    _write_city(tmp_path, "paths", paths={"elsewhere": "x"})
    with pytest.raises(CityError, match="paths.elsewhere"):
        load_city("paths", tmp_path)


def test_study_area_in_parameter_file_must_match(tmp_path: Path) -> None:
    _write_city(tmp_path, "town")
    (tmp_path / "config" / "town.yaml").write_text(
        "study_area: {south: 1.0, west: 2.0, north: 3.0, east: 4.0}\n", "utf-8"
    )
    with pytest.raises(CityError, match="study_area differs"):
        load_city("town", tmp_path)


def test_parse_city_defaults_to_munich_and_rejects_others() -> None:
    assert parse_city("metro build", []).name == "munich"
    assert parse_city("metro build", ["--city", "berlin"]).name == "berlin"
    with pytest.raises(SystemExit):
        parse_city("metro build", ["--city", "paris"])
    with pytest.raises(SystemExit):
        parse_city("metro build", ["--extra"])


def test_cli_validate_without_arguments_checks_munich(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["validate"]) == 0
    out = capsys.readouterr().out
    assert "bounds 1,200,000 to 2,500,000" in out
    assert "All checks passed." in out


# ---------------------------------------------------------------- Munich is unchanged


def _munich_manifest() -> dict[str, dict[str, Any]]:
    doc = json.loads((ROOT / "data" / "munich" / "manifest.json").read_text(encoding="utf-8"))
    return {entry["name"]: entry for entry in doc["files"]}


def test_munich_overpass_queries_equal_the_manifest() -> None:
    city = load_city("munich")
    search = city.study_area.expanded(fetch.STATION_SEARCH_MARGIN_DEG)
    sources = fetch.overpass_sources(city.study_area, search, city.osm_filters)
    recorded = _munich_manifest()
    assert {s.filename for s in sources} <= set(recorded)
    for source in sources:
        assert source.url == recorded[source.filename]["source_url"]
        assert source.query == recorded[source.filename]["query"], source.filename


def test_munich_kontur_source_equals_the_manifest() -> None:
    city = load_city("munich")
    assert city.hdx_package_url == (
        "https://data.humdata.org/api/3/action/package_show?id=kontur-population-germany"
    )
    [(name, entry)] = [(n, e) for n, e in _munich_manifest().items() if e["query"] is None]
    assert name.startswith(city.kontur_prefix)
    package = {
        "success": True,
        "result": {"resources": [{"url": entry["source_url"], "last_modified": "2026-12-01"}]},
    }
    requested: list[str] = []

    def opener(request: urllib.request.Request, timeout: float) -> IO[bytes]:
        requested.append(request.full_url)
        return io.BytesIO(json.dumps(package).encode("utf-8"))

    source = fetch.resolve_kontur(opener, lambda _: None, city.hdx_package_url)
    assert requested == [city.hdx_package_url]
    assert (source.url, source.filename) == (entry["source_url"], name)


# ---------------------------------------------------------------- validate per city


def test_validate_rejects_a_snapshot_built_in_another_projection(tmp_path: Path) -> None:
    city = load_city("munich")
    snap = json.loads(city.snapshot_path.read_text(encoding="utf-8"))
    snap["crs"]["model"] = "EPSG:25833"
    other = tmp_path / "snapshot.json"
    other.write_text(json.dumps(snap), encoding="utf-8")
    inputs = validate.Inputs.for_city(city)
    inputs = validate.Inputs(other, inputs.rail, inputs.layers, inputs.manifest, inputs.config)
    with pytest.raises(validate.InputError, match="EPSG:25833"):
        validate.validate(inputs)


def test_metres_follow_the_projection() -> None:
    lonlat = [(13.4, 52.5)]
    zone32 = metres(lonlat)
    zone33 = metres(lonlat, "EPSG:25833")
    assert DEFAULT_CRS == "EPSG:25832"
    assert zone32 != zone33
    assert zone33[0][0] == pytest.approx(391_000, abs=2_000)  # 13.4 E is near 15 E's zone centre


# ---------------------------------------------------------------- line shapes


def _line(points: list[tuple[float, float]], pairs: list[tuple[int, int]]) -> tuple[Any, ...]:
    """Stations at lon/lat points (ids 100, 101, ...) and straight edges between index pairs."""
    ids = [100 + i for i in range(len(points))]
    xy = dict(zip(ids, metres(points), strict=True))
    edges = [
        {"path": [list(points[a]), list(points[b])], "track_m": 1000.0 + 10 * k}
        for k, (a, b) in enumerate(pairs)
    ]
    return ids, xy, edges


def _grid(i: int, j: int = 0) -> tuple[float, float]:
    return (11.5 + 0.01 * i, 48.1 + 0.01 * j)


def test_chain_gives_the_same_single_service() -> None:
    ids, xy, edges = _line([_grid(i) for i in range(4)], [(2, 3), (0, 1), (1, 2)])
    shuffled = [ids[2], ids[0], ids[3], ids[1]]
    assert _running_orders("T", shuffled, xy, edges) == [_running_order("T", shuffled, xy, edges)]


def test_ring_is_one_service_that_closes_on_its_first_station() -> None:
    pts = [_grid(0), _grid(1), _grid(1, 1), _grid(0, 1)]
    ids, xy, edges = _line(pts, [(0, 1), (1, 2), (2, 3), (3, 0)])
    [(order, tracks)] = _running_orders("R", ids, xy, edges)
    assert order[0] == order[-1] and sorted(order[:-1]) == ids
    assert len(tracks) == 4 and sum(tracks) == pytest.approx(4000.0 + 10 * 6)


def test_ring_with_a_tail_starts_at_the_tail() -> None:
    pts = [_grid(-1), _grid(0), _grid(1), _grid(1, 1), _grid(0, 1)]
    ids, xy, edges = _line(pts, [(0, 1), (1, 2), (2, 3), (3, 4), (4, 1)])
    [(order, tracks)] = _running_orders("L", ids, xy, edges)
    assert order[0] == ids[0] and order[-1] == ids[1]
    assert len(order) == 6 and len(tracks) == 5


def test_branched_line_gives_one_service_per_branch_over_the_trunk() -> None:
    # Stations 0-1-2-3 with a branch 2-4. Edge 2-4 is the longest, so the longest
    # leaf-to-leaf path is 0..4; leaf 3 then runs to the leaf farthest from it, 0.
    pts = [_grid(0), _grid(1), _grid(2), _grid(3), _grid(2, 1)]
    ids, xy, edges = _line(pts, [(0, 1), (1, 2), (2, 3), (2, 4)])
    orders = [order for order, _ in _running_orders("Y", ids, xy, edges)]
    assert orders == [[ids[0], ids[1], ids[2], ids[4]], [ids[3], ids[2], ids[1], ids[0]]]


def test_line_cut_into_two_parts_gives_two_services() -> None:
    ids, xy, edges = _line([_grid(i) for i in range(5)], [(0, 1), (1, 2), (3, 4)])
    services = _running_orders("G", ids, xy, edges)
    assert [order for order, _ in services] == [ids[:3], ids[3:]]


def test_station_without_an_edge_is_an_error() -> None:
    ids, xy, edges = _line([_grid(0), _grid(1), _grid(5)], [(0, 1)])
    with pytest.raises(ValueError, match="no edge"):
        _running_orders("X", ids, xy, edges)


def test_two_rings_joined_at_a_station_are_one_trail() -> None:
    pts = [_grid(0), _grid(1), _grid(1, 1), _grid(2), _grid(2, 1)]
    ids, xy, edges = _line(pts, [(0, 1), (1, 2), (2, 0), (1, 3), (3, 4), (4, 1)])
    [(order, _)] = _running_orders("8", ids, xy, edges)
    assert len(order) == 7 and order[0] == order[-1]
