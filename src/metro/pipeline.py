"""`metro evolve`: run the evolver on one city with the fast fitness in worker processes.

This module wires the data to `metro.evolve`, which itself never sees the data. The budget and
line limit come from the real U-Bahn lines here, as numbers only.

Without `--run-dir` the run folder, seed and time limit come from `config/run.yaml`, which names
the one active run folder (design section 10, requirement 8.7). That file belongs to the city
whose config names it in `paths.run_config` (Munich). Other cities, and every city with
`--run-dir`, use only `--seed` and `--max-minutes` (seed 42 and no time limit by default); the
default folder is runs/<city>/seed-<seed>.

`--device gpu` scores each generation with `metro.gpu.BatchScorer` on CUDA in this process
(design section 13, requirement 10). It needs the optional `gpu` dependency group and stops with
a message if PyTorch or a CUDA GPU is not usable. Such a run has its own folder, by default
runs/<city>/gpu-seed-<seed>, and is refused in the active run folder of `config/run.yaml`. The
state records the device, and a run resumes only on the device it was made on. Every new
champion is scored again with the CPU fast evaluation before it is saved. `--device torch-cpu`
(not listed in the help) runs the same scorer with PyTorch on the CPU, to check it without a GPU.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from metro.city import CityError, add_city_argument, load_city
from metro.evaluate import Evaluator, FloatArray, Study
from metro.evolve import (
    DEFAULT_DEVICE,
    STATE_FILE,
    CheckFn,
    EvolveConfig,
    FitnessFn,
    load_state,
    run,
)
from metro.genome import CityInputs, Network
from metro.snapshot import load_config, param

BLAS_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
BASELINE_FILE = "baseline_car.npy"
BASELINE_META = "baseline_car.json"
DEFAULT_POPULATION = EvolveConfig(seed=0).population
DEFAULT_ELITES = EvolveConfig(seed=0).elites
RUN_CONFIG = "config/run.yaml"
HASH_KEYS = ("config_hash", "snapshot_hash")
TORCH_DEVICES = {"gpu": "cuda", "torch-cpu": "cpu"}  # --device -> torch device
DEVICES = (DEFAULT_DEVICE, *TORCH_DEVICES)

_WORKER: dict[str, Evaluator] = {}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _init_worker(snap_path: str, rail_path: str, config: dict[str, Any], car_path: str) -> None:
    study = Study.load(Path(snap_path), Path(rail_path), config)
    ev = Evaluator(study, config)
    ev.freeze(np.load(car_path, allow_pickle=False))
    _WORKER["ev"] = ev


def _fast_job(lines: list[list[int]]) -> float:
    return float(_WORKER["ev"].fast(lines).fitness)


def baseline_car(ev: Evaluator, run_dir: Path, hashes: dict[str, str]) -> FloatArray:
    """Baseline car minutes from a full run, cached in run_dir with the hashes it was made for."""
    path, meta = run_dir / BASELINE_FILE, run_dir / BASELINE_META
    if path.exists() and meta.exists():
        if json.loads(meta.read_text(encoding="utf-8")) == hashes:
            car: FloatArray = np.load(path, allow_pickle=False)
            return car
    car = np.asarray(ev.full([]).car_times, dtype=np.float64)
    run_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=run_dir, prefix=f".{BASELINE_FILE}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            np.save(f, car, allow_pickle=False)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    meta.write_text(json.dumps(hashes, sort_keys=True) + "\n", encoding="utf-8")
    return car


def city_inputs(study: Study, config: dict[str, Any]) -> CityInputs:
    trips = np.asarray(study.trips, dtype=np.float64)
    return CityInputs(
        candidate_xy=study.candidate_xy,
        zone_xy=study.zone_xy,
        zone_weight=trips.sum(axis=0) + trips.sum(axis=1),
        trips=trips,
        cover_radius_m=param(config, "max_access_m"),
    )


def load_run_config(path: Path) -> dict[str, Any]:
    """Read `config/run.yaml`: `active_run` (relative folder), `seed` and `max_minutes`."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a mapping")
    active, seed, minutes = data.get("active_run"), data.get("seed"), data.get("max_minutes")
    if not isinstance(active, str) or not active.strip() or Path(active).is_absolute():
        raise ValueError(
            f"{path}: active_run must be a relative folder such as runs/munich/seed-42"
        )
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError(f"{path}: seed must be an integer")
    if minutes is not None and (
        isinstance(minutes, bool) or not isinstance(minutes, int | float) or minutes <= 0
    ):
        raise ValueError(f"{path}: max_minutes must be a positive number or absent")
    return {
        "active_run": active,
        "seed": seed,
        "max_minutes": None if minutes is None else float(minutes),
    }


def replaced_run(run_dir: Path, hashes: dict[str, str]) -> str | None:
    """A refusal message if `run_dir` holds a run made for other configuration or snapshot."""
    if not (run_dir / STATE_FILE).exists():
        return None
    state = load_state(run_dir)
    changed = [k for k in HASH_KEYS if state.get(k) != hashes[k]]
    if not changed:
        return None
    return (
        f"REFUSED: {run_dir} was made for a different {' and '.join(changed)}. "
        f"That run is replaced: it stays in git for reference but is never resumed or exported. "
        f"Set a new active_run folder in {RUN_CONFIG} and start again."
    )


def other_device(run_dir: Path, device: str) -> str | None:
    """A refusal message if `run_dir` holds a run made on another device."""
    if not (run_dir / STATE_FILE).exists():
        return None
    made_on = load_state(run_dir).get("device", DEFAULT_DEVICE)
    if made_on == device:
        return None
    return (
        f"REFUSED: {run_dir} was made with --device {made_on}, not --device {device}. "
        "A run resumes only on the device it was made on; use another --run-dir."
    )


def _device(text: str) -> str:
    if text not in DEVICES:
        raise argparse.ArgumentTypeError("must be cpu or gpu")
    return text


def _positive(text: str) -> float:
    value = float(text)
    if not value > 0:
        raise argparse.ArgumentTypeError("must be a positive number of minutes")
    return value


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="metro evolve", description="Evolve a metro for a city.")
    add_city_argument(p)
    p.add_argument("--seed", type=int, default=None, help=f"default from {RUN_CONFIG}, else 42")
    p.add_argument("--generations", type=int, default=300)
    p.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    p.add_argument(
        "--run-dir",
        type=Path,
        default=None,
        help=f"default active_run from {RUN_CONFIG}, else runs/<city>/seed-{{seed}}",
    )
    p.add_argument("--population", type=int, default=DEFAULT_POPULATION)
    p.add_argument(
        "--max-minutes",
        type=_positive,
        default=None,
        help="stop at the first generation boundary after this many minutes; without "
        f"--run-dir the default is max_minutes from {RUN_CONFIG}, otherwise no limit",
    )
    p.add_argument(
        "--device",
        type=_device,
        default=DEFAULT_DEVICE,
        metavar="{cpu,gpu}",
        help="cpu (default): fast evaluation in worker processes; gpu: score each generation "
        "on a CUDA GPU (needs `uv sync --extra gpu`), in runs/<city>/gpu-seed-<seed> by default",
    )
    return p


def evolve_config(seed: int, population: int) -> EvolveConfig:
    """Design defaults; a smaller population keeps elites at the same share (8 of 160)."""
    if population == DEFAULT_POPULATION:
        return EvolveConfig(seed=seed)
    elites = max(1, round(population * DEFAULT_ELITES / DEFAULT_POPULATION))
    return EvolveConfig(seed=seed, population=population, elites=elites)


def run_default(argv: Sequence[str] | None = None) -> int:
    """`metro evolve`. Returns an exit code."""
    start_clock = time.monotonic()
    parser = _parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        city = load_city(args.city)
    except CityError as exc:
        parser.error(str(exc))
    root = city.root
    run_cfg_path = city.run_config
    run_cfg = (
        load_run_config(run_cfg_path)
        if run_cfg_path is not None and run_cfg_path.exists()
        else None
    )
    seed: int = args.seed if args.seed is not None else (run_cfg["seed"] if run_cfg else 42)
    run_dir: Path
    max_minutes: float | None = args.max_minutes
    device: str = args.device
    if args.run_dir is not None:
        run_dir = args.run_dir
    elif device != DEFAULT_DEVICE:
        run_dir = city.runs_dir / f"{device}-seed-{seed}"
    elif run_cfg is not None:
        if seed != run_cfg["seed"]:
            print(
                f"REFUSED: --seed {seed} differs from seed {run_cfg['seed']} in {RUN_CONFIG}. "
                "Pass --run-dir for another seed.",
                file=sys.stderr,
            )
            return 1
        run_dir = root / run_cfg["active_run"]
        if max_minutes is None:
            max_minutes = run_cfg["max_minutes"]
    else:
        run_dir = city.runs_dir / f"seed-{seed}"
    deadline = None if max_minutes is None else start_clock + 60.0 * max_minutes
    snap_path = city.snapshot_path
    rail_path = city.rail_path
    hashes = {
        "config_hash": _sha256(city.config_path),
        "snapshot_hash": _sha256(snap_path),
    }
    if (refusal := replaced_run(run_dir, hashes)) is not None:
        print(refusal, file=sys.stderr)  # before the baseline, which would overwrite its cache
        return 1
    if device != DEFAULT_DEVICE and run_cfg is not None:
        active = (root / run_cfg["active_run"]).resolve()
        if Path(run_dir).resolve() == active:
            print(
                f"REFUSED: {run_dir} is the active run of {RUN_CONFIG}, which runs on the CPU. "
                f"--device {device} runs use their own folder, such as "
                f"{city.runs_dir / f'{device}-seed-{seed}'}.",
                file=sys.stderr,
            )
            return 1
    if (refusal := other_device(run_dir, device)) is not None:
        print(refusal, file=sys.stderr)
        return 1
    if device != DEFAULT_DEVICE:
        from metro.gpu import BatchScorer, DeviceError, torch_device

        try:  # before loading the data and the baseline, so an unusable device stops at once
            torch_device(TORCH_DEVICES[device])
        except DeviceError as exc:
            print(f"REFUSED: --device {device}: {exc}", file=sys.stderr)
            return 1
    start = time.perf_counter()
    config = load_config(city.config_path)
    study = Study.load(snap_path, rail_path, config)
    ev = Evaluator(study, config)
    real = [list(line) for line in study.real_u_lines]
    budget = float(ev.u_cost(real).total)
    max_lines = len(real)
    scorer = None if device == DEFAULT_DEVICE else BatchScorer(ev, TORCH_DEVICES[device])
    loaded = time.perf_counter()
    car = baseline_car(ev, run_dir, hashes)
    ev.freeze(car)
    baseline_done = time.perf_counter()

    def cost(net: Network) -> float:
        return float(ev.u_cost(net).total)

    def evolve(fitness: FitnessFn, champion_fitness: CheckFn | None = None) -> dict[str, Any]:
        return run(
            city_inputs(study, config),
            budget=budget,
            max_lines=max_lines,
            cost=cost,
            fitness=fitness,
            run_dir=run_dir,
            generations=args.generations,
            config=evolve_config(seed, args.population),
            config_hash=hashes["config_hash"],
            snapshot_hash=hashes["snapshot_hash"],
            deadline=deadline,
            device=device,
            champion_fitness=champion_fitness,
        )

    if scorer is not None:

        def cpu_fast(net: Network) -> float:
            return float(ev.fast(net).fitness)

        state = evolve(scorer.score, cpu_fast)
    else:
        for var in BLAS_VARS:
            os.environ[var] = "1"
        with ProcessPoolExecutor(
            max_workers=args.workers,
            mp_context=get_context("spawn"),
            initializer=_init_worker,
            initargs=(str(snap_path), str(rail_path), dict(config), str(run_dir / BASELINE_FILE)),
        ) as pool:

            def fitness(nets: list[Network]) -> list[float]:
                chunk = max(1, len(nets) // (4 * args.workers))
                return list(pool.map(_fast_job, nets, chunksize=chunk))

            state = evolve(fitness)
    done = time.perf_counter()
    champion = state["champion"]
    print(
        json.dumps(
            {
                "run_dir": str(run_dir),
                "generation": state["generation"],
                "finished": state["finished"],
                "stopped_by_time": (
                    not state["finished"] and int(state["generation"]) < args.generations
                ),
                "champion_fitness": None if champion is None else champion["fitness"],
                "budget": budget,
                "max_lines": max_lines,
                **({} if device == DEFAULT_DEVICE else {"device": device}),
                "seconds": {
                    "load": round(loaded - start, 1),
                    "baseline": round(baseline_done - loaded, 1),
                    "evolve": round(done - baseline_done, 1),
                },
            },
            indent=2,
        )
    )
    return 0
