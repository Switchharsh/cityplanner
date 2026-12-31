"""Website data export: schemas, a synthetic export, thinning and size limits."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from jsonschema import Draft202012Validator

from metro import export, seeds
from metro.export import ExportError, ExportInputs, FullResult

CONFIG_HASH = "a" * 64
SNAPSHOT_HASH = "b" * 64
CHAMPIONS = 100


def _lonlat(i: float) -> tuple[float, float]:
    return 11.50 + 0.01 * i, 48.14


def synthetic_inputs() -> ExportInputs:
    candidates = [
        {"id": i, "lon": _lonlat(i)[0], "lat": _lonlat(i)[1], "cell": "x", "water_share": 0.0}
        for i in range(4)
    ]
    zones = [
        {"id": 0, "lon": 11.501, "lat": 48.1401, "population": 1000.0, "attraction": 1.0},
        {"id": 1, "lon": 11.52, "lat": 48.14, "population": 500.0, "attraction": 1.0},
        {"id": 2, "lon": 11.70, "lat": 48.20, "population": 300.0, "attraction": 1.0},
    ]
    a, b = [11.50, 48.15], [11.51, 48.15]
    links = [
        [0, 1, 500.0, 50.0, 1, "primary", 1000.0, [a, b]],
        [1, 0, 500.0, 50.0, 1, "primary", 1000.0, [b, a]],
        [1, 2, 100.0, 30.0, 1, "connector", 9999.0, [b, [11.51, 48.151]]],
    ]
    snap = {
        "candidates": candidates,
        "zones": zones,
        "network": {"links": links, "n_road_nodes": 2, "nodes": [a, b, [11.51, 48.151]]},
    }
    u0, u1, s0, s1 = _lonlat(0), _lonlat(1), (11.50, 48.13), (11.52, 48.13)
    rail = {
        "stations": [
            {"id": 10, "lon": u0[0], "lat": u0[1], "lines": ["U1"], "name": "Alpha"},
            {"id": 11, "lon": u1[0], "lat": u1[1], "lines": ["U1"], "name": "Beta"},
            {"id": 20, "lon": s0[0], "lat": s0[1], "lines": ["S1"], "name": "Gamma"},
            {"id": 21, "lon": s1[0], "lat": s1[1], "lines": ["S1"], "name": "Delta"},
        ],
        "lines": [
            {
                "ref": "U1",
                "system": "U",
                "stations": [11, 10],
                "edges": [{"path": [list(u0), list(u1)], "track_m": 740.0}],
            },
            {
                "ref": "S1",
                "system": "S",
                "stations": [20, 21],
                "edges": [{"path": [list(s0), list(s1)], "track_m": 1480.0}],
            },
        ],
    }
    square = [[11.53, 48.12], [11.54, 48.12], [11.54, 48.13], [11.53, 48.13], [11.53, 48.12]]
    layers = {
        "type": "FeatureCollection",
        "features": [
            {
                "properties": {"layer": "water"},
                "geometry": {"type": "Polygon", "coordinates": [square]},
            },
            {
                "properties": {"layer": "major_road", "road_class": "primary"},
                "geometry": {"type": "LineString", "coordinates": [a, [11.505, 48.1503], b]},
            },
            {
                "properties": {"layer": "major_road", "road_class": "tertiary"},
                "geometry": {"type": "LineString", "coordinates": [a, b]},
            },
        ],
    }
    return ExportInputs(
        snapshot=snap,
        rail=rail,
        layers=layers,
        real_lines=[[0, 1]],
        cost=lambda lines: float(sum(len(line) for line in lines)),
        config_hash=CONFIG_HASH,
        snapshot_hash=SNAPSHOT_HASH,
    )


def _champion(gen: int) -> dict[str, Any]:
    lines = [[0, 1, 2]] if gen < CHAMPIONS else [[0, 1, 2], [3, 1]]
    return {"generation": gen, "fitness": 20.0 - gen / 1000, "hash": f"{gen:064x}", "lines": lines}


def make_run(run_dir: Path, *, champions: int = CHAMPIONS) -> None:
    (run_dir / "champions").mkdir(parents=True)
    for g in range(1, champions + 1):
        (run_dir / "champions" / f"gen-{g:05d}.json").write_text(json.dumps(_champion(g)))
    state = {
        "generation": champions + 5,
        "seed": 42,
        "finished": False,
        "config_hash": CONFIG_HASH,
        "snapshot_hash": SNAPSHOT_HASH,
    }
    (run_dir / "state.json").write_text(json.dumps(state))
    hist = [
        {"generation": g, "champion_fitness": 20.0, "median_fitness": 21.0}
        for g in range(1, champions + 6)
    ]
    (run_dir / "history.jsonl").write_text("".join(json.dumps(h) + "\n" for h in hist))


class FakeRunner:
    """Full results without evaluating: fixed summaries, and link 0 above capacity."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, nets: Mapping[str, list[list[int]]]) -> dict[str, FullResult]:
        self.calls.append(sorted(nets))
        shares = {"walk": 0.1, "cycle": 0.2, "car": 0.5, "rail": 0.2}
        return {
            name: FullResult(
                {"fitness_min": 19.0 + i, "mean_time_min": 21.0, "shares": shares},
                np.asarray([1500.0, 200.0, 50.0]),
            )
            for i, name in enumerate(sorted(nets))
        }


def _comparison(champion_hash: str) -> dict[str, Any]:
    spread = {"median": 0.2, "p5": 0.05, "p95": 0.4, "n": 20}
    return {
        "config_hash": CONFIG_HASH,
        "snapshot_hash": SNAPSHOT_HASH,
        "warnings": [],
        "champion": {"generation": CHAMPIONS, "hash": champion_hash},
        "budget": 2.0,
        "max_lines": 8,
        "champion_wins_full": False,
        "full": {"champion": {"fitness_min": 20.0}},
        "overlap": {
            "real_stations_matched": 0.5,
            "evolved_stations_matched": 0.6,
            "evolved_track_near_real": 0.7,
        },
        "chance": {
            "networks": 20,
            "seed": 1,
            "real_stations_matched": spread,
            "evolved_stations_matched": spread,
            "evolved_track_near_real": spread,
        },
        "sensitivity": {
            "champion_win_share": 0.25,
            "ranking_changes": 3,
            "cases": [{"case": "theta", "factor": 0.7, "champion_wins": True}],
        },
        "headline": {"text": "Evolution rediscovered", "rediscovered": True, "beat": False},
        "method": {"station_radius_m": 750.0, "track_radius_m": 500.0},
    }


def _export(run_dir: Path, out: Path, runner: Any) -> dict[str, Any]:
    docs, _ = export.build_files(
        run_dir, synthetic_inputs(), runner, generated_at="2030-01-01T00:00:00Z"
    )
    export.write_files(out, docs)
    return docs


@pytest.mark.parametrize("name", export.FILES)
def test_each_schema_is_a_valid_draft_2020_12_schema(name: str) -> None:
    path = export.SCHEMA_DIR / (name.rsplit(".", 1)[0] + ".schema.json")
    schema = json.loads(path.read_text(encoding="utf-8"))
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator.check_schema(schema)
    assert {"schema_version", "sample"} <= set(schema["required"])


def test_synthetic_export_validates_and_is_not_sample(tmp_path: Path) -> None:
    run, out = tmp_path / "run", tmp_path / "out"
    make_run(run)
    docs = _export(run, out, FakeRunner())
    assert export.validate_dir(out) == []
    for name in export.FILES:
        assert json.loads((out / name).read_text(encoding="utf-8"))["sample"] is False

    summary = docs["summary.json"]
    assert summary["comparison"] is None and summary["headline"] is None
    assert any("comparison.json not found" in n for n in summary["notes"])
    assert summary["run"]["champion_generation"] == CHAMPIONS
    assert summary["run"]["generation"] == CHAMPIONS + 5

    nets = docs["networks.json"]["networks"]
    champ = nets["champion"]
    assert [line["index"] for line in champ["lines"]] == [0, 1]
    assert champ["metrics"]["congested_road_km"] == 0.5  # link 0 only, 500 m at v/c 1.5
    assert champ["metrics"]["cost"] == 5.0
    assert champ["stations"][1]["lines"] == [0, 1]  # candidate 1 is on both lines
    # Zone 0 is within 750 m of candidate 0; zone 1 is 1.5 km away.
    assert champ["stations"][0]["population_750m"] == 1000
    real = nets["real"]
    assert real["lines"][0]["name"] == "U1"
    assert [real["stations"][i]["name"] for i in real["lines"][0]["stations"]] in (
        ["Alpha", "Beta"],
        ["Beta", "Alpha"],
    )
    assert nets["real"]["metrics"]["cost"] == docs["networks.json"]["budget"] == 2.0
    assert nets["baseline"]["lines"] == [] and nets["baseline"]["metrics"]["cost"] == 0.0

    traffic = docs["traffic.json"]
    assert len(traffic["roads"]) == 1  # two directions merged, connector dropped
    assert traffic["networks"]["real"]["vc"] == [1.5]
    city = docs["city.geojson"]
    assert city["missing_layers"] == ["park"]
    assert {f["properties"].get("class") for f in city["features"]} == {None, "primary"}


def test_full_results_are_cached_per_network(tmp_path: Path) -> None:
    run = tmp_path / "run"
    make_run(run)
    runner = FakeRunner()
    _export(run, tmp_path / "a", runner)
    assert runner.calls == [["baseline", "champion", "real"]]
    _export(run, tmp_path / "b", runner)
    assert len(runner.calls) == 1
    # A new champion re-evaluates only the champion.
    (run / "champions" / f"gen-{CHAMPIONS + 1:05d}.json").write_text(
        json.dumps({**_champion(CHAMPIONS + 1), "lines": [[2, 3]]})
    )
    _export(run, tmp_path / "c", runner)
    assert runner.calls[1:] == [["champion"]]


def test_comparison_used_only_for_the_current_champion(tmp_path: Path) -> None:
    run = tmp_path / "run"
    make_run(run)
    (run / "comparison.json").write_text(json.dumps(_comparison(_champion(CHAMPIONS)["hash"])))
    summary = _export(run, tmp_path / "a", FakeRunner())["summary.json"]
    assert summary["headline"]["text"] == "Evolution rediscovered"
    assert summary["comparison"]["chance"]["real_stations_matched"]["p95"] == 0.4
    assert summary["notes"] == ["the snapshot has no park layer, so the base map shows none"]
    assert export.validate_dir(tmp_path / "a") == []

    (run / "comparison.json").write_text(json.dumps(_comparison("f" * 64)))
    summary = _export(run, tmp_path / "b", FakeRunner())["summary.json"]
    assert summary["comparison"] is None and summary["headline"] is None
    assert any("not the current one" in n for n in summary["notes"])


@pytest.mark.parametrize("n", [1, 2, 59, 60, 61, 100, 1499, 12345])
def test_thin_indices_keeps_first_and_last(n: int) -> None:
    idx = export.thin_indices(n, 60)
    assert len(idx) == min(n, 60)
    assert idx[0] == 0 and idx[-1] == n - 1
    assert idx == sorted(set(idx))


def test_timeline_is_thinned_to_60_frames(tmp_path: Path) -> None:
    run = tmp_path / "run"
    make_run(run)
    frames = _export(run, tmp_path / "out", FakeRunner())["timeline.json"]["frames"]
    assert len(frames) == 60
    assert frames[0]["generation"] == 1 and frames[-1]["generation"] == CHAMPIONS
    assert frames[-1]["lines"] == _champion(CHAMPIONS)["lines"]


def test_size_limits_fail_validation(tmp_path: Path) -> None:
    run, out = tmp_path / "run", tmp_path / "out"
    make_run(run)
    _export(run, out, FakeRunner())
    problems = export.validate_dir(out, max_file_bytes=200)
    assert any("summary.json" in p and "above the limit" in p for p in problems)
    problems = export.validate_dir(out, max_first_view_bytes=1000)
    assert any(p.startswith("first view") for p in problems)


def test_sample_data_and_schema_errors_fail_validation(tmp_path: Path) -> None:
    run, out = tmp_path / "run", tmp_path / "out"
    make_run(run)
    docs = _export(run, out, FakeRunner())
    export.write_files(out, {"summary.json": {**docs["summary.json"], "sample": True}})
    assert export.validate_dir(out) == ["summary.json: sample is not false"]
    bad = json.loads(json.dumps(docs["networks.json"]))
    bad["networks"]["champion"]["lines"][0]["index"] = 8
    export.write_files(out, {"summary.json": docs["summary.json"], "networks.json": bad})
    assert any(p.startswith("networks.json:") for p in export.validate_dir(out))


def test_replaced_run_is_not_exported(tmp_path: Path) -> None:
    run = tmp_path / "run"
    make_run(run)
    state = json.loads((run / "state.json").read_text())
    (run / "state.json").write_text(json.dumps({**state, "config_hash": "c" * 64}))
    with pytest.raises(ExportError, match="replaced run"):
        _export(run, tmp_path / "out", FakeRunner())


# ---------------------------------------------------------------------------
# spread over seeds (requirement 11.5) and the city index (task 18)


def _seed_run(tmp_path: Path, seed: int, fitness: float) -> Path:
    run = tmp_path / "berlin" / f"gpu-seed-{seed}"
    make_run(run)
    state = json.loads((run / "state.json").read_text())
    (run / "state.json").write_text(json.dumps({**state, "seed": seed}))
    comp = _comparison(_champion(CHAMPIONS)["hash"])
    comp["full"]["champion"]["fitness_min"] = fitness
    (run / "comparison.json").write_text(json.dumps(comp))
    return run


def test_seeds_spread_picks_the_lowest_full_fitness(tmp_path: Path) -> None:
    hashes = {"config_hash": CONFIG_HASH, "snapshot_hash": SNAPSHOT_HASH}
    runs = [_seed_run(tmp_path, s, f) for s, f in ((1, 21.0), (2, 19.5), (3, 20.0), (4, 19.5))]
    body = seeds.spread([seeds.seed_entry(r, hashes) for r in runs])
    assert body["published_seed"] == 2  # tie with seed 4 goes to the lower seed
    assert body["published_run"] == "berlin/gpu-seed-2"
    assert body["fitness_min"] == {"min": 19.5, "median": 19.75, "max": 21.0}
    assert [e["seed"] for e in body["seeds"]] == [1, 2, 3, 4]
    assert body["seeds"][0]["overlap"]["real_stations_matched"] == 0.5


def test_seeds_refuses_a_stale_comparison(tmp_path: Path) -> None:
    hashes = {"config_hash": CONFIG_HASH, "snapshot_hash": SNAPSHOT_HASH}
    run = _seed_run(tmp_path, 1, 20.0)
    comp = json.loads((run / "comparison.json").read_text())
    comp["champion"]["hash"] = "f" * 64
    (run / "comparison.json").write_text(json.dumps(comp))
    with pytest.raises(seeds.SeedsError, match="not the current one"):
        seeds.seed_entry(run, hashes)
    with pytest.raises(seeds.SeedsError, match="config_hash"):
        seeds.seed_entry(run, {**hashes, "config_hash": "c" * 64})


def test_export_with_seeds_shows_the_spread(tmp_path: Path) -> None:
    hashes = {"config_hash": CONFIG_HASH, "snapshot_hash": SNAPSHOT_HASH}
    runs = [_seed_run(tmp_path, s, f) for s, f in ((1, 21.0), (2, 19.5), (3, 20.0))]
    doc = {**hashes, **seeds.spread([seeds.seed_entry(r, hashes) for r in runs])}
    out = tmp_path / "out"
    docs, _ = export.build_files(runs[1], synthetic_inputs(), FakeRunner(), seeds=doc)
    export.write_files(out, docs)
    assert export.validate_dir(out) == []
    spread = docs["summary.json"]["seeds"]
    assert spread["published_seed"] == 2
    assert spread["fitness_min"]["median"] == 20.0
    assert len(spread["seeds"]) == 3 and "champion_hash" not in spread["seeds"][0]
    # Another seed than the published one is not exported with this spread.
    with pytest.raises(ExportError, match="publishes seed 2"):
        export.build_files(runs[0], synthetic_inputs(), FakeRunner(), seeds=doc)
    with pytest.raises(ExportError, match="config_hash"):
        export.build_files(
            runs[1], synthetic_inputs(), FakeRunner(), seeds={**doc, "config_hash": "c" * 64}
        )


def test_summary_without_seeds_still_validates() -> None:
    schema = json.loads((export.SCHEMA_DIR / "summary.schema.json").read_text(encoding="utf-8"))
    assert "seeds" not in schema["required"]


def test_city_index_lists_exported_cities_and_validates(tmp_path: Path) -> None:
    root = tmp_path / "data"
    run = tmp_path / "run"
    make_run(run)
    for name in ("munich", "hamburg"):
        docs, _ = export.build_files(run, synthetic_inputs(), FakeRunner())
        docs["summary.json"]["city"] = name
        export.write_files(root / name, docs)
    index = export.write_index(root)
    assert index == {
        "schema_version": 1,
        "default": "munich",
        "cities": [
            {"id": "hamburg", "name": "Hamburg", "path": "hamburg"},
            {"id": "munich", "name": "Munich", "path": "munich"},
        ],
    }
    assert export.validate_dir(root / "munich") == []

    # A listed city without files, or with another city's files, fails validation.
    (root / "hamburg" / "summary.json").unlink()
    assert export.validate_index(root) == ["cities.json: hamburg: hamburg/summary.json missing"]
    bad = {**index, "default": "paris", "cities": index["cities"][1:]}
    (root / "cities.json").write_text(json.dumps(bad))
    assert export.validate_index(root) == ["cities.json: default 'paris' is not listed"]
    (root / "cities.json").write_text(json.dumps({**index, "cities": []}))
    assert export.validate_index(root)[0].startswith("cities.json: cities:")


def test_web_fixture_index_and_pilot_summaries_match_the_schemas() -> None:
    from jsonschema import Draft202012Validator

    fixtures = export.ROOT / "web" / "tests" / "fixtures" / "data"
    index = json.loads((fixtures / "cities.json").read_text(encoding="utf-8"))
    schema = json.loads((export.SCHEMA_DIR / "cities.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    assert list(Draft202012Validator(schema).iter_errors(index)) == []
    assert export.validate_index(fixtures) == []
    summary_schema = json.loads(
        (export.SCHEMA_DIR / "summary.schema.json").read_text(encoding="utf-8")
    )
    for c in index["cities"]:
        doc = json.loads((fixtures / c["path"] / "summary.json").read_text(encoding="utf-8"))
        assert list(Draft202012Validator(summary_schema).iter_errors(doc)) == [], c["id"]
