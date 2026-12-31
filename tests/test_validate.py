"""Checks for `metro validate` on a small hand-built snapshot. No real data is read."""

from __future__ import annotations

import copy
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from metro import validate
from metro.validate import Inputs, Report

ZONE_POP_FIXED = 900_000


@dataclass
class Fixture:
    snapshot: dict[str, Any]
    rail: dict[str, Any]
    layers: dict[str, Any]
    manifest: dict[str, Any]


def _link(tail: int, head: int, road_class: str = "primary") -> list[Any]:
    coords = [[11.5, 48.15], [11.51, 48.15]]
    return [tail, head, 100.0, 50.0, 1, road_class, 1000, coords]


def make_fixture() -> Fixture:
    # Road nodes 0..3 form a ring in both directions. Zone nodes are 4 and 5.
    ring = [(0, 1), (1, 2), (2, 3), (3, 0)]
    road_links = [_link(a, b) for a, b in ring] + [_link(b, a) for a, b in ring]
    connectors = [
        _link(4, 0, "connector"),
        _link(0, 4, "connector"),
        _link(5, 2, "connector"),
        _link(2, 5, "connector"),
    ]
    snapshot = {
        "zones": [
            {
                "id": 0,
                "cell": "z0",
                "lon": 11.5,
                "lat": 48.15,
                "population": 1_500_000 - ZONE_POP_FIXED,
                "attraction": 1.0,
            },
            {
                "id": 1,
                "cell": "z1",
                "lon": 11.52,
                "lat": 48.16,
                "population": ZONE_POP_FIXED,
                "attraction": 1.0,
            },
        ],
        "candidates": [
            {"id": 0, "cell": "k0", "lon": 11.5, "lat": 48.15, "water_share": 0.0},
            {"id": 1, "cell": "k1", "lon": 11.52, "lat": 48.16, "water_share": 0.1},
        ],
        "network": {
            "n_road_nodes": 4,
            "nodes": [
                [11.50, 48.15],
                [11.51, 48.15],
                [11.51, 48.16],
                [11.50, 48.16],
                [11.50, 48.15],
                [11.52, 48.16],
            ],
            "links": road_links + connectors,
        },
    }
    rail = {
        "stations": [
            {
                "id": "a",
                "name": "A",
                "lon": 11.50,
                "lat": 48.15,
                "lines": ["U1"],
                "candidate_id": 0,
                "shift_m": 100.0,
            },
            {
                "id": "b",
                "name": "B",
                "lon": 11.52,
                "lat": 48.16,
                "lines": ["U1"],
                "candidate_id": 1,
                "shift_m": 300.0,
            },
            {
                "id": "x",
                "name": "X",
                "lon": 11.54,
                "lat": 48.17,
                "lines": ["U1", "S1"],
                "candidate_id": 1,
                "shift_m": 200.0,
            },
            {"id": "s", "name": "S", "lon": 11.56, "lat": 48.18, "lines": ["S1"]},
        ],
        "lines": [
            {
                "ref": "U1",
                "system": "U",
                "stations": ["a", "b", "x"],
                "edges": [["a", "b"], ["b", "x"]],
            },
            {"ref": "S1", "system": "S", "stations": ["x", "s"], "edges": [["x", "s"]]},
        ],
    }
    layers = {"type": "FeatureCollection", "features": [{"type": "Feature"}]}
    manifest = {
        "city": "munich",
        "files": [
            {
                "name": "osm_roads.json",
                "source_url": "https://example.org/roads",
                "query": None,
                "download_date": "2026-01-02",
                "licence": "ODbL",
                "sha256": "a" * 64,
                "size_bytes": 1,
            }
        ],
    }
    return Fixture(snapshot, rail, layers, manifest)


def write(fx: Fixture, tmp_path: Path) -> Inputs:
    """Write the fixture files into tmp_path and return their paths."""
    config = tmp_path / "config.yaml"
    config.write_text(
        "study_area:\n  south: 48.06\n  west: 11.36\n  north: 48.25\n  east: 11.73\n"
        "projection: EPSG:25832\n"
        "population:\n  min: 1200000\n  max: 2500000\n",
        encoding="utf-8",
    )
    paths = Inputs(
        snapshot=tmp_path / "snapshot.json",
        rail=tmp_path / "rail.json",
        layers=tmp_path / "layers.geojson",
        manifest=tmp_path / "manifest.json",
        config=config,
    )
    paths.snapshot.write_text(json.dumps(fx.snapshot), encoding="utf-8")
    paths.rail.write_text(json.dumps(fx.rail), encoding="utf-8")
    paths.layers.write_text(json.dumps(fx.layers), encoding="utf-8")
    paths.manifest.write_text(json.dumps(fx.manifest), encoding="utf-8")
    return paths


def check(report: Report, name: str) -> bool:
    matches = [c for c in report.checks if c.name == name]
    assert len(matches) == 1, name
    return matches[0].passed


def run_on(fx: Fixture, tmp_path: Path) -> Report:
    return validate.validate(write(fx, tmp_path))


def test_fixture_passes_every_check(tmp_path: Path) -> None:
    report = run_on(make_fixture(), tmp_path)
    assert [c.name for c in report.checks] == [
        "population",
        "road connectivity",
        "zone connectors",
        "non-empty",
        "U-Bahn inside box",
        "U-Bahn candidates",
        "manifest",
        "size",
    ]
    assert report.ok, [c.detail for c in report.checks if not c.passed]


def test_run_prints_pass_lines_and_returns_zero(tmp_path: Path) -> None:
    out = io.StringIO()
    assert validate.run(write(make_fixture(), tmp_path), out) == 0
    text = out.getvalue()
    assert "PASS population" in text
    assert "FAIL" not in text
    assert "All checks passed." in text


@pytest.mark.parametrize(
    ("total", "passes"),
    [
        (1_200_000, True),
        (2_500_000, True),
        (1_199_999, False),
        (2_500_001, False),
    ],
)
def test_population_bounds_are_inclusive(tmp_path: Path, total: int, passes: bool) -> None:
    fx = make_fixture()
    fx.snapshot["zones"][0]["population"] = total - ZONE_POP_FIXED
    assert check(run_on(fx, tmp_path), "population") is passes


def test_population_check_reports_total(tmp_path: Path) -> None:
    report = run_on(make_fixture(), tmp_path)
    detail = next(c.detail for c in report.checks if c.name == "population")
    assert "1,500,000 residents" in detail


def test_scc_fails_when_a_road_node_is_cut_off(tmp_path: Path) -> None:
    fx = make_fixture()
    # Drop every road link that touches node 3, so node 3 is isolated: 3 of 4 nodes connected.
    links = fx.snapshot["network"]["links"]
    fx.snapshot["network"]["links"] = [
        link for link in links if 3 not in (link[0], link[1]) or link[5] == "connector"
    ]
    report = run_on(fx, tmp_path)
    assert not check(report, "road connectivity")
    assert "3 of 4 road nodes" in next(
        c.detail for c in report.checks if c.name == "road connectivity"
    )


def test_scc_counts_isolated_nodes_in_denominator(tmp_path: Path) -> None:
    fx = make_fixture()
    # Only one-way links 0->1->2 and 2->1, 1->0: node 3 is isolated, 3 of 4 nodes connected.
    links = fx.snapshot["network"]["links"]
    keep = {(0, 1), (1, 0), (1, 2), (2, 1)}
    fx.snapshot["network"]["links"] = [
        link for link in links if link[5] == "connector" or (link[0], link[1]) in keep
    ]
    assert not check(run_on(fx, tmp_path), "road connectivity")


def test_scc_passes_at_exactly_95_percent_with_twenty_nodes(tmp_path: Path) -> None:
    fx = make_fixture()
    net = fx.snapshot["network"]
    # 20 road nodes: nodes 0..18 form a bidirectional ring, node 19 is isolated (19/20 = 95%).
    # Zone nodes are 20 and 21, so the connectors are rebuilt for them.
    net["n_road_nodes"] = 20
    net["nodes"] = [[11.5, 48.15]] * 20 + net["nodes"][4:]
    ring = [(i, (i + 1) % 19) for i in range(19)]
    road = [_link(a, b) for a, b in ring] + [_link(b, a) for a, b in ring]
    net["links"] = road + [
        _link(20, 0, "connector"),
        _link(0, 20, "connector"),
        _link(21, 2, "connector"),
        _link(2, 21, "connector"),
    ]
    assert check(run_on(fx, tmp_path), "road connectivity")


def test_connector_missing_return_link_fails(tmp_path: Path) -> None:
    fx = make_fixture()
    fx.snapshot["network"]["links"] = [
        link for link in fx.snapshot["network"]["links"] if not (link[0] == 0 and link[1] == 4)
    ]
    assert not check(run_on(fx, tmp_path), "zone connectors")


def test_connector_to_missing_node_fails(tmp_path: Path) -> None:
    fx = make_fixture()
    fx.snapshot["network"]["links"] = [
        link for link in fx.snapshot["network"]["links"] if not (link[0] == 5 or link[1] == 5)
    ]
    assert not check(run_on(fx, tmp_path), "zone connectors")


@pytest.mark.parametrize(
    "section",
    ["zones", "candidates", "road", "U", "S", "features"],
)
def test_empty_section_fails_non_empty(tmp_path: Path, section: str) -> None:
    fx = make_fixture()
    if section == "zones":
        fx.snapshot["zones"] = []
    elif section == "candidates":
        fx.snapshot["candidates"] = []
    elif section == "road":
        fx.snapshot["network"]["links"] = [
            link for link in fx.snapshot["network"]["links"] if link[5] == "connector"
        ]
    elif section == "U":
        fx.rail["lines"] = [line for line in fx.rail["lines"] if line["system"] != "U"]
    elif section == "S":
        fx.rail["lines"] = [line for line in fx.rail["lines"] if line["system"] != "S"]
    else:
        fx.layers["features"] = []
    assert not check(run_on(fx, tmp_path), "non-empty")


def test_u_station_too_close_to_box_edge_fails(tmp_path: Path) -> None:
    fx = make_fixture()
    fx.rail["stations"][0]["lon"] = 11.3605  # about 0.2 km from the western edge
    report = run_on(fx, tmp_path)
    assert not check(report, "U-Bahn inside box")
    detail = next(c.detail for c in report.checks if c.name == "U-Bahn inside box")
    assert "at station a" in detail


def test_u_station_outside_box_fails(tmp_path: Path) -> None:
    fx = make_fixture()
    fx.rail["stations"][1]["lat"] = 48.30
    assert not check(run_on(fx, tmp_path), "U-Bahn inside box")


def test_u_station_bad_candidate_fails(tmp_path: Path) -> None:
    fx = make_fixture()
    fx.rail["stations"][1]["candidate_id"] = 99
    assert not check(run_on(fx, tmp_path), "U-Bahn candidates")


def test_u_station_missing_shift_fails(tmp_path: Path) -> None:
    fx = make_fixture()
    del fx.rail["stations"][2]["shift_m"]
    assert not check(run_on(fx, tmp_path), "U-Bahn candidates")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda m: m.update(files=[]),
        lambda m: m["files"][0].update(source_url=""),
        lambda m: m["files"][0].update(download_date=" "),
        lambda m: m["files"][0].update(licence=""),
        lambda m: m["files"][0].update(sha256="xyz"),
        lambda m: m["files"][0].update(sha256="g" * 64),
    ],
)
def test_manifest_problems_fail(tmp_path: Path, mutate: Any) -> None:
    fx = make_fixture()
    mutate(fx.manifest)
    assert not check(run_on(fx, tmp_path), "manifest")


def test_size_over_limit_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(validate, "MAX_BYTES", 100)
    assert not check(run_on(make_fixture(), tmp_path), "size")


def test_printed_counts_and_snapping(tmp_path: Path) -> None:
    out = io.StringIO()
    validate.run(write(make_fixture(), tmp_path), out)
    text = out.getvalue()
    assert "Stations: 4 unique; U-Bahn 3; S-Bahn 2; served by both 1" in text
    assert "Lines: U 1; S 1" in text
    assert "  U1 (U): 3 stations, 2 edges" in text
    assert "  S1 (S): 2 stations, 1 edges" in text
    # shift_m values 100, 300, 200: mean 200.0, max 300.0
    assert "U-Bahn snapping: mean 200.0 m, max 300.0 m" in text


def test_smallest_margin_is_printed(tmp_path: Path) -> None:
    report = run_on(make_fixture(), tmp_path)
    detail = next(c.detail for c in report.checks if c.name == "U-Bahn inside box")
    assert detail.startswith("smallest margin ")
    margin = float(detail.split()[2].replace(",", ""))
    assert margin > 2000.0


def test_missing_file_exits_one_and_names_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = write(make_fixture(), tmp_path)
    paths.rail.unlink()
    assert validate.run(paths, io.StringIO()) == 1
    err = capsys.readouterr().err
    assert "rail.json" in err
    assert "not found" in err


def test_empty_file_exits_one_and_names_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = write(make_fixture(), tmp_path)
    paths.layers.write_text("", encoding="utf-8")
    assert validate.run(paths, io.StringIO()) == 1
    err = capsys.readouterr().err
    assert "layers.geojson" in err
    assert "empty" in err


def test_malformed_json_exits_one(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    paths = write(make_fixture(), tmp_path)
    paths.manifest.write_text("{not json", encoding="utf-8")
    assert validate.run(paths, io.StringIO()) == 1
    assert "manifest.json" in capsys.readouterr().err


def test_failing_check_makes_run_return_one(tmp_path: Path) -> None:
    fx = copy.deepcopy(make_fixture())
    fx.snapshot["zones"][0]["population"] = 1
    out = io.StringIO()
    assert validate.run(write(fx, tmp_path), out) == 1
    text = out.getvalue()
    assert "FAIL population" in text
    assert "FAILED: population" in text
