"""GPU scoring (design section 13, requirement 10, task 16.1).

Agreement: over 200 varied networks on the Munich data, `BatchScorer` and the CPU fast
evaluation give fitness within 0.001 minutes. The networks include the S-Bahn alone, a single
line, the maximum number of lines, lines with interchanges and common lines, and a line with no
rail path to the S-Bahn. The CUDA variant runs only where a CUDA GPU is available; the
"torch-cpu" variant runs the same scorer with PyTorch on the CPU wherever torch is installed
(`uv run --extra gpu pytest tests/test_gpu.py`). Without torch both are skipped.

Frozen car times: the agreement is about scoring, not car times, so the test uses
status/logs/baseline_car.npy (the car times of an earlier full baseline run) if it is present
and fits the snapshot, and otherwise free-flow all-or-nothing car times computed once.

The other tests check the device rules of `metro evolve` and need no torch.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from metro.evolve import CHAMPION_DIR, CHAMPION_TOL_MIN, EvolveConfig, load_state, run
from metro.genome import Network, mutate, random_network, repair
from tests.test_evolve import BUDGET, CITY, MAX_LINES, _cost

ROOT = Path(__file__).resolve().parent.parent
BASELINE_CAR = ROOT / "status" / "logs" / "baseline_car.npy"
N_NETWORKS = 200
TOL_MIN = 0.001

HAS_TORCH = find_spec("torch") is not None
NO_TORCH = "torch is not installed (optional group: uv run --extra gpu pytest tests/test_gpu.py)"


def _cuda() -> bool:
    if not HAS_TORCH:
        return False
    import torch

    return bool(torch.cuda.is_available())


# ---------------------------------------------------------------------------
# device rules of the evolution loop and `metro evolve`, no torch needed


def _toy_run(tmp: Path, generations: int, **kw: Any) -> dict[str, Any]:
    return run(
        CITY,
        budget=BUDGET,
        max_lines=MAX_LINES,
        cost=_cost,
        fitness=kw.pop("fitness", lambda nets: [_cost(n) for n in nets]),
        run_dir=tmp,
        generations=generations,
        config=EvolveConfig(seed=4, population=12, elites=2, tournament=2),
        config_hash="c",
        snapshot_hash="s",
        **kw,
    )


def test_cpu_state_has_no_device_field_and_gpu_state_records_it(tmp_path: Path) -> None:
    cpu = _toy_run(tmp_path / "cpu", 2)
    assert "device" not in cpu and "device" not in load_state(tmp_path / "cpu")
    gpu = _toy_run(tmp_path / "gpu", 2, device="gpu")
    assert load_state(tmp_path / "gpu")["device"] == "gpu"
    assert gpu["population"] == cpu["population"]  # same seed, same fitness: same search


def test_run_refuses_to_resume_on_another_device(tmp_path: Path) -> None:
    _toy_run(tmp_path / "cpu", 1)
    with pytest.raises(ValueError, match="device 'cpu', not 'gpu'"):
        _toy_run(tmp_path / "cpu", 2, device="gpu")
    _toy_run(tmp_path / "gpu", 1, device="gpu")
    with pytest.raises(ValueError, match="device 'gpu', not 'cpu'"):
        _toy_run(tmp_path / "gpu", 2)
    assert _toy_run(tmp_path / "cpu", 2)["generation"] == 2  # a missing field means cpu


def test_champions_store_the_cpu_fitness(tmp_path: Path) -> None:
    def device(nets: list[Network]) -> list[float]:
        return [_cost(n) + 1e-6 for n in nets]

    state = _toy_run(tmp_path, 4, device="gpu", fitness=device, champion_fitness=_cost)
    files = sorted((tmp_path / CHAMPION_DIR).glob("gen-*.json"))
    assert files
    for path in files:
        champ = json.loads(path.read_text(encoding="utf-8"))
        assert champ["fitness"] == _cost(champ["lines"])
        assert champ["device_fitness"] == pytest.approx(champ["fitness"] + 1e-6, abs=1e-12)
    assert state["champion"]["fitness"] == _cost(state["champion"]["lines"])


def test_champion_far_from_the_cpu_fitness_raises(tmp_path: Path) -> None:
    def device(nets: list[Network]) -> list[float]:
        return [_cost(n) + 2 * CHAMPION_TOL_MIN for n in nets]

    with pytest.raises(RuntimeError, match="differ by more than 0.001 min"):
        _toy_run(tmp_path, 2, device="gpu", fitness=device, champion_fitness=_cost)


@pytest.mark.skipif(_cuda(), reason="a CUDA GPU is available")
def test_evolve_gpu_without_cuda_stops_with_a_clear_message(tmp_path: Path, capsys: Any) -> None:
    """Requirement 10.4: no silent switch to the CPU."""
    from metro.pipeline import BASELINE_FILE, run_default

    code = run_default(["--device", "gpu", "--run-dir", str(tmp_path / "g"), "--workers", "1"])
    err = capsys.readouterr().err
    assert code == 1
    assert "REFUSED: --device gpu" in err
    assert ("CUDA GPU was requested" in err) if HAS_TORCH else ("uv sync --extra gpu" in err)
    assert "Not falling back to the CPU" in err or not HAS_TORCH
    assert not (tmp_path / "g" / BASELINE_FILE).exists()  # stopped before the baseline


def test_evolve_gpu_is_refused_in_the_active_run_folder(capsys: Any) -> None:
    from metro.pipeline import RUN_CONFIG, load_run_config, run_default

    active = load_run_config(ROOT / RUN_CONFIG)["active_run"]
    before = sorted(p.name for p in (ROOT / active).glob("*")) if (ROOT / active).exists() else []
    assert run_default(["--device", "gpu", "--run-dir", str(ROOT / active)]) == 1
    assert "is the active run of config/run.yaml" in capsys.readouterr().err
    after = sorted(p.name for p in (ROOT / active).glob("*")) if (ROOT / active).exists() else []
    assert after == before


def _hashes() -> dict[str, str]:
    from metro.city import load_city

    city = load_city("munich")
    return {
        "config_hash": hashlib.sha256(city.config_path.read_bytes()).hexdigest(),
        "snapshot_hash": hashlib.sha256(city.snapshot_path.read_bytes()).hexdigest(),
    }


def test_evolve_refuses_to_resume_a_run_of_another_device(tmp_path: Path, capsys: Any) -> None:
    from metro.pipeline import run_default

    (tmp_path / "state.json").write_text(json.dumps({**_hashes(), "device": "gpu"}))
    assert run_default(["--run-dir", str(tmp_path), "--workers", "1"]) == 1
    assert "made with --device gpu, not --device cpu" in capsys.readouterr().err


def test_device_option_rejects_unknown_values(capsys: Any) -> None:
    from metro.pipeline import run_default

    with pytest.raises(SystemExit):
        run_default(["--device", "tpu"])
    assert "must be cpu or gpu" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# agreement on the Munich data, needs torch


@pytest.fixture(scope="module")
def munich() -> dict[str, Any]:
    if not HAS_TORCH:
        pytest.skip(NO_TORCH)
    from metro.city import load_city
    from metro.evaluate import Evaluator, Study
    from metro.pipeline import city_inputs
    from metro.roads import od_times
    from metro.snapshot import load_config

    city = load_city("munich")
    config = load_config(city.config_path)
    study = Study.load(city.snapshot_path, city.rail_path, config)
    ev = Evaluator(study, config)
    n = study.zone_xy.shape[0]
    car = np.load(BASELINE_CAR, allow_pickle=False) if BASELINE_CAR.exists() else None
    if car is None or car.shape != (n, n):
        net = study.network
        car = od_times(net, net.free_flow_time, study.zone_nodes, study.zone_nodes)
    ev.freeze(car)
    nets = _networks(ev, city_inputs(study, config))
    return {"ev": ev, "car": car, "nets": nets, "cpu": [ev.fast(x).fitness for x in nets]}


def _isolated_line(ev: Any) -> list[int]:
    """Four stops 900 m apart, each over 4 km from every S-Bahn station."""
    st = ev.study
    d_s = np.hypot(*(st.candidate_xy[:, None, :] - st.s_xy[None, :, :]).transpose(2, 0, 1))
    far = np.flatnonzero(d_s.min(axis=1) > 4000.0)
    for start in far:
        line = [int(start)]
        while len(line) < 4:
            gap = np.hypot(*(st.candidate_xy[far] - st.candidate_xy[line[-1]]).T)
            back = np.hypot(*(st.candidate_xy[far] - st.candidate_xy[line[0]]).T)
            ok = far[(gap > 800.0) & (gap < 1000.0) & (back > 700.0 * len(line))]
            if ok.size == 0:
                break
            line.append(int(ok[0]))
        if len(line) == 4:
            return line
    raise AssertionError("no isolated line found")


def _networks(ev: Any, city: Any) -> list[Network]:
    real: Network = [list(x) for x in ev.study.real_u_lines]
    budget = float(ev.u_cost(real).total)
    max_lines = len(real)

    def cost(net: Network) -> float:
        return float(ev.u_cost(net).total)

    isolated = _isolated_line(ev)
    nets: list[Network] = [[], real, [isolated], [*real[:3], isolated]]
    nets += [[line] for line in real]  # single lines
    nets += [[real[0], list(real[0])], [real[1], real[1][2:9]], [real[2], real[2][::-1]]]
    for i in range(6):  # more lines than the limit, sharing stops and hops
        nets.append([*real, real[i][: 6 + i], real[(i + 3) % len(real)][3:]])
    rng = np.random.default_rng(16)
    while len(nets) < 120:
        nets.append(random_network(city, rng, budget, max_lines, cost))
    while len(nets) < N_NETWORKS:
        child = mutate([list(x) for x in real], city, rng)
        for _ in range(int(rng.integers(0, 6))):
            child = mutate(child, city, rng)
        nets.append(repair(child, city, budget, max_lines, cost))
    return nets


def test_agreement_networks_cover_the_cases(munich: dict[str, Any]) -> None:
    ev, nets = munich["ev"], munich["nets"]
    assert len(nets) == N_NETWORKS
    max_lines = len(ev.study.real_u_lines)
    assert any(len(x) == 0 for x in nets) and any(len(x) == 1 for x in nets)
    assert any(len(x) == max_lines for x in nets) and any(len(x) > max_lines for x in nets)
    assert sum(ev.interchanges(x) > 0 for x in nets) >= N_NETWORKS // 2
    # The isolated line: zones in reach of a station with no rail route between them.
    rail = ev._rail_minutes(nets[2])
    reach = np.isfinite(rail).any(axis=1)
    assert bool(np.isinf(rail[np.ix_(reach, reach)]).any())
    # Zones with no station in reach have no rail route at all.
    assert not bool(reach.all())


@pytest.mark.parametrize("device", ["cpu", "cuda"])
def test_batch_scorer_agrees_with_cpu_fast(munich: dict[str, Any], device: str) -> None:
    """Design 13 agreement test: at most 0.001 minutes over 200 networks."""
    if device == "cuda" and not _cuda():
        pytest.skip("no CUDA GPU available")
    from metro.gpu import BatchScorer

    scorer = BatchScorer(munich["ev"], device, memory_mb=512)
    values = scorer.score(munich["nets"])
    diff = np.abs(np.asarray(values) - np.asarray(munich["cpu"]))
    worst = int(np.argmax(diff))
    print(f"\n{device}: max |torch - cpu| over {len(diff)} networks = {diff.max():.3g} min")
    assert diff.max() <= TOL_MIN, f"network {worst}: {values[worst]} vs {munich['cpu'][worst]}"
    assert all(isinstance(v, float) for v in values)


def test_batch_scorer_order_and_batch_size_do_not_matter(munich: dict[str, Any]) -> None:
    from metro.gpu import BatchScorer

    nets = munich["nets"][:12]
    big = BatchScorer(munich["ev"], "cpu").score(nets)
    small = BatchScorer(munich["ev"], "cpu", memory_mb=16).score(nets[::-1])[::-1]
    assert np.allclose(big, small, rtol=0, atol=1e-9)
    assert BatchScorer(munich["ev"], "cpu").score([]) == []


def test_batch_scorer_refuses_cuda_without_a_gpu(munich: dict[str, Any]) -> None:
    if _cuda():
        pytest.skip("a CUDA GPU is available")
    from metro.gpu import BatchScorer, DeviceError

    with pytest.raises(DeviceError, match="Not falling back to the CPU"):
        BatchScorer(munich["ev"], "cuda")


def test_evolve_on_torch_cpu_saves_cpu_champions(
    munich: dict[str, Any], tmp_path: Path, capsys: Any
) -> None:
    from metro.pipeline import BASELINE_FILE, BASELINE_META, run_default

    run_dir = tmp_path / "torch"
    run_dir.mkdir()
    np.save(run_dir / BASELINE_FILE, munich["car"], allow_pickle=False)
    (run_dir / BASELINE_META).write_text(json.dumps(_hashes(), sort_keys=True) + "\n")
    args = ["--device", "torch-cpu", "--run-dir", str(run_dir), "--population", "6"]
    assert run_default([*args, "--generations", "2"]) == 0
    state = load_state(run_dir)
    assert state["device"] == "torch-cpu" and state["generation"] == 2
    ev = munich["ev"]
    for path in sorted((run_dir / CHAMPION_DIR).glob("gen-*.json")):
        champ = json.loads(path.read_text(encoding="utf-8"))
        assert champ["fitness"] == ev.fast(champ["lines"]).fitness
        assert abs(champ["device_fitness"] - champ["fitness"]) <= TOL_MIN
    capsys.readouterr()
    copy = tmp_path / "copy"
    shutil.copytree(run_dir, copy)
    assert run_default(["--run-dir", str(copy), "--workers", "1"]) == 1
    assert "made with --device torch-cpu, not --device cpu" in capsys.readouterr().err
