"""Reference tests for task 8.1 and 8.3: the evolution loop.

Written by the lead before the implementation. Do not edit to make the code pass.
They use the toy city of test_genome.py and a cheap coverage fitness, so they need no data.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from metro.evolve import EvolveConfig, load_state, run
from metro.genome import CityInputs, is_valid
from tests.reference.test_genome import BUDGET, CITY, MAX_LINES, _cost

SRC = Path(__file__).resolve().parents[2] / "src/metro"


def _fitness(nets: Sequence[Sequence[Sequence[int]]]) -> list[float]:
    """Trip-weighted mean distance in km from each zone to its nearest stop. Lower is better."""
    out = []
    for net in nets:
        stops = sorted({c for line in net for c in line})
        if not stops:
            out.append(10.0)
            continue
        d = np.hypot(
            *(CITY.zone_xy[:, None, :] - CITY.candidate_xy[stops][None, :, :]).transpose(2, 0, 1)
        )
        out.append(float(np.average(d.min(axis=1), weights=CITY.zone_weight) / 1000.0))
    return out


CFG = EvolveConfig(population=24, tournament=3, elites=2, crossover_rate=0.4, seed=42)


def _run(tmp: Path, generations: int, cfg: EvolveConfig = CFG, city: CityInputs = CITY) -> None:
    run(
        city,
        budget=BUDGET,
        max_lines=MAX_LINES,
        cost=_cost,
        fitness=_fitness,
        run_dir=tmp,
        generations=generations,
        config=cfg,
        config_hash="cfg-a",
        snapshot_hash="snap-a",
    )


def _history(tmp: Path) -> list[dict[str, object]]:
    lines = (tmp / "history.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines]


def test_design_defaults() -> None:
    d = EvolveConfig(seed=1)
    assert (d.population, d.tournament, d.elites, d.crossover_rate) == (160, 4, 8, 0.4)
    assert (d.stagnation_reset, d.reset_fraction) == (200, 0.3)
    assert (d.finish_after, d.finish_tol) == (1500, 0.001)


def test_same_seed_gives_identical_results(tmp_path: Path) -> None:
    _run(tmp_path / "a", 12)
    _run(tmp_path / "b", 12)
    assert _history(tmp_path / "a") == _history(tmp_path / "b")
    assert load_state(tmp_path / "a") == load_state(tmp_path / "b")


def test_different_seed_differs(tmp_path: Path) -> None:
    _run(tmp_path / "a", 8)
    _run(tmp_path / "b", 8, replace(CFG, seed=43))
    assert load_state(tmp_path / "a")["population"] != load_state(tmp_path / "b")["population"]


def test_stop_and_resume_equals_uninterrupted(tmp_path: Path) -> None:
    _run(tmp_path / "whole", 14)
    _run(tmp_path / "parts", 5)
    _run(tmp_path / "parts", 14)  # resumes at generation 5 and runs to 14
    assert _history(tmp_path / "whole") == _history(tmp_path / "parts")
    assert load_state(tmp_path / "whole") == load_state(tmp_path / "parts")


def test_resume_refuses_changed_hashes(tmp_path: Path) -> None:
    _run(tmp_path, 3)
    for cfg_hash, snap_hash in (("cfg-b", "snap-a"), ("cfg-a", "snap-b")):
        with pytest.raises(ValueError):
            run(
                CITY,
                budget=BUDGET,
                max_lines=MAX_LINES,
                cost=_cost,
                fitness=_fitness,
                run_dir=tmp_path,
                generations=6,
                config=CFG,
                config_hash=cfg_hash,
                snapshot_hash=snap_hash,
            )


def test_state_file_fields(tmp_path: Path) -> None:
    _run(tmp_path, 4)
    state = load_state(tmp_path)
    for key in (
        "schema_version",
        "seed",
        "config_hash",
        "snapshot_hash",
        "generation",
        "population",
        "fitness",
    ):
        assert key in state, key
    assert state["generation"] == 4
    assert len(state["population"]) == len(state["fitness"]) == CFG.population
    assert not list(tmp_path.glob("*.tmp")), "state must be written to a temp file and renamed"


def test_champion_never_gets_worse_and_is_saved_on_improvement(tmp_path: Path) -> None:
    _run(tmp_path, 25)
    hist = _history(tmp_path)
    assert [h["generation"] for h in hist] == list(range(1, 26))
    best = [float(h["champion_fitness"]) for h in hist]  # type: ignore[arg-type]
    assert all(b <= a for a, b in zip(best, best[1:], strict=False))
    files = sorted((tmp_path / "champions").glob("*.json"))
    assert files
    saved = [json.loads(f.read_text(encoding="utf-8")) for f in files]
    improvements = 1 + sum(1 for a, b in zip(best, best[1:], strict=False) if b < a)
    assert len(saved) == improvements
    for snap in saved:
        assert {"generation", "fitness", "lines"} <= set(snap)
        assert is_valid(snap["lines"], CITY, BUDGET, MAX_LINES, _cost)
        assert _fitness([snap["lines"]])[0] == pytest.approx(snap["fitness"])
    assert saved[-1]["fitness"] == pytest.approx(best[-1])


def test_every_individual_is_valid(tmp_path: Path) -> None:
    _run(tmp_path, 6)
    for net in load_state(tmp_path)["population"]:
        assert is_valid(net, CITY, BUDGET, MAX_LINES, _cost)


def test_toy_city_improves(tmp_path: Path) -> None:
    _run(tmp_path, 40)
    hist = _history(tmp_path)
    assert float(hist[-1]["champion_fitness"]) < 0.9 * float(hist[0]["champion_fitness"])  # type: ignore[arg-type]


def test_run_is_marked_finished_after_stagnation(tmp_path: Path) -> None:
    cfg = replace(CFG, finish_after=5)

    def flat(nets: Sequence[Sequence[Sequence[int]]]) -> list[float]:
        return [1.0 for _ in nets]

    run(
        CITY,
        budget=BUDGET,
        max_lines=MAX_LINES,
        cost=_cost,
        fitness=flat,
        run_dir=tmp_path,
        generations=50,
        config=cfg,
        config_hash="cfg-a",
        snapshot_hash="snap-a",
    )
    state = load_state(tmp_path)
    assert state["finished"] is True
    assert state["generation"] == 6  # generation 1 sets the champion, 5 more without gain


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{a.name}" for a in node.names)
    return names


@pytest.mark.parametrize("module", ["genome.py", "evolve.py"])
def test_evolution_cannot_reach_the_real_ubahn(module: str) -> None:
    """Task 8.3: neither module imports the data loaders or names the rail file."""
    text = (SRC / module).read_text(encoding="utf-8")
    banned = {"metro.evaluate", "metro.snapshot", "metro.fetch", "metro.validate"}
    used = {".".join(n.split(".")[:2]) for n in _imports(SRC / module)}
    assert not used & banned, used & banned
    assert "rail.json" not in text
    assert "real_u" not in text
    assert not any(f.name == "u_lines" for f in CityInputs.__dataclass_fields__.values())
