"""`metro evolve`: run the evolver on Munich with the fast fitness in worker processes.

This module wires the data to `metro.evolve`, which itself never sees the data. The budget and
line limit come from the real U-Bahn lines here, as numbers only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import time
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np

from metro import snapshot
from metro.evaluate import Evaluator, FloatArray, Study
from metro.evolve import EvolveConfig, run
from metro.genome import CityInputs, Network
from metro.snapshot import load_config, param

BLAS_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
BASELINE_FILE = "baseline_car.npy"
BASELINE_META = "baseline_car.json"
DEFAULT_POPULATION = EvolveConfig(seed=0).population
DEFAULT_ELITES = EvolveConfig(seed=0).elites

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


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="metro evolve", description="Evolve a metro for Munich.")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--generations", type=int, default=300)
    p.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    p.add_argument("--run-dir", type=Path, default=None, help="default runs/munich/seed-{seed}")
    p.add_argument("--population", type=int, default=DEFAULT_POPULATION)
    return p


def evolve_config(seed: int, population: int) -> EvolveConfig:
    """Design defaults; a smaller population keeps elites at the same share (8 of 160)."""
    if population == DEFAULT_POPULATION:
        return EvolveConfig(seed=seed)
    elites = max(1, round(population * DEFAULT_ELITES / DEFAULT_POPULATION))
    return EvolveConfig(seed=seed, population=population, elites=elites)


def run_default(argv: Sequence[str] | None = None) -> int:
    """`metro evolve`. Returns an exit code."""
    args = _parser().parse_args(list(argv) if argv is not None else None)
    root = snapshot.CONFIG_PATH.parent.parent
    run_dir: Path = args.run_dir or root / "runs" / "munich" / f"seed-{args.seed}"
    snap_path = root / "data/munich/snapshot.json"
    rail_path = root / "data/munich/rail.json"
    hashes = {
        "config_hash": _sha256(snapshot.CONFIG_PATH),
        "snapshot_hash": _sha256(snap_path),
    }
    start = time.perf_counter()
    config = load_config(snapshot.CONFIG_PATH)
    study = Study.load(snap_path, rail_path, config)
    ev = Evaluator(study, config)
    real = [list(line) for line in study.real_u_lines]
    budget = float(ev.u_cost(real).total)
    max_lines = len(real)
    loaded = time.perf_counter()
    car = baseline_car(ev, run_dir, hashes)
    ev.freeze(car)
    baseline_done = time.perf_counter()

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

        def cost(net: Network) -> float:
            return float(ev.u_cost(net).total)

        state = run(
            city_inputs(study, config),
            budget=budget,
            max_lines=max_lines,
            cost=cost,
            fitness=fitness,
            run_dir=run_dir,
            generations=args.generations,
            config=evolve_config(args.seed, args.population),
            **hashes,
        )
    done = time.perf_counter()
    champion = state["champion"]
    print(
        json.dumps(
            {
                "run_dir": str(run_dir),
                "generation": state["generation"],
                "finished": state["finished"],
                "champion_fitness": None if champion is None else champion["fitness"],
                "budget": budget,
                "max_lines": max_lines,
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
