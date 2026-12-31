"""Evolutionary search over metro networks (design section 7, requirement 6).

This module sees only a `CityInputs` object, the budget and line limit as numbers, a cost
callable and a fitness callable. It never reads city data.

Generation 0 is the initial population. Each later generation keeps the elites and breeds the
rest by tournament selection, crossover or copy, mutation and repair. Every random draw for
individual `i` of generation `g` comes from `np.random.default_rng([seed, g, i])`; the whole
initial population comes from `np.random.default_rng([seed, 0])`. `run_dir/state.json` holds
everything needed to continue a run so that the result equals an uninterrupted run.
"""

from __future__ import annotations

import json
import os
import statistics
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from metro.genome import (
    CityInputs,
    Network,
    crossover,
    genome_hash,
    initial_population,
    is_valid,
    mutate,
    random_network,
    repair,
)

SCHEMA_VERSION = 1
STATE_FILE = "state.json"
HISTORY_FILE = "history.jsonl"
CHAMPION_DIR = "champions"

CHAMPION_TOL_MIN = 0.001  # largest allowed gap between device and CPU fitness of a champion
DEFAULT_DEVICE = "cpu"

CostFn = Callable[[Network], float]
FitnessFn = Callable[[list[Network]], list[float]]
CheckFn = Callable[[Network], float]


@dataclass(frozen=True)
class EvolveConfig:
    seed: int
    population: int = 160
    tournament: int = 4
    elites: int = 8
    crossover_rate: float = 0.4
    stagnation_reset: int = 200
    reset_fraction: float = 0.3
    finish_after: int = 1500
    finish_tol: float = 0.001

    def check(self) -> None:
        if self.population < 2:
            raise ValueError("population must be at least 2")
        if not 0 <= self.elites < self.population:
            raise ValueError("elites must be in [0, population)")
        if self.tournament < 1:
            raise ValueError("tournament must be at least 1")
        if not 0.0 <= self.crossover_rate <= 1.0:
            raise ValueError("crossover_rate must be in [0, 1]")
        if self.stagnation_reset < 1 or self.finish_after < 1:
            raise ValueError("stagnation_reset and finish_after must be at least 1")
        if not 0.0 <= self.reset_fraction <= 1.0 or self.finish_tol < 0:
            raise ValueError("reset_fraction must be in [0, 1] and finish_tol non-negative")


# ---------------------------------------------------------------------------
# pure helpers


def rank(population: Sequence[Network], fitness: Sequence[float]) -> list[int]:
    """Indices from best to worst: sorted by (fitness, genome_hash), stable."""
    hashes = [genome_hash(net) for net in population]
    return sorted(range(len(population)), key=lambda i: (fitness[i], hashes[i]))


def tournament(pool: Sequence[int], size: int, rng: np.random.Generator) -> int:
    """Draw `size` distinct entries of `pool` (ranked best first) and return the best one."""
    k = min(size, len(pool))
    picks = rng.choice(len(pool), size=k, replace=False)
    return pool[int(np.min(picks))]


def reset_count(config: EvolveConfig) -> int:
    """Number of individuals a stagnation reset replaces."""
    k = int(round(config.reset_fraction * config.population))
    return min(k, config.population - config.elites)


def next_population(
    population: Sequence[Network],
    fitness: Sequence[float],
    generation: int,
    reset: bool,
    city: CityInputs,
    budget: float,
    max_lines: int,
    cost: CostFn,
    config: EvolveConfig,
) -> list[Network]:
    """Breed generation `generation` from the evaluated previous one.

    With `reset`, the worst `reset_count` parents are left out of selection and the last
    `reset_count` places are filled with fresh random networks.
    """
    order = rank(population, fitness)
    n_reset = reset_count(config) if reset else 0
    pool = order[: len(order) - n_reset] if n_reset else order
    out: list[Network] = [[list(line) for line in population[i]] for i in order[: config.elites]]
    for idx in range(config.elites, config.population):
        rng = np.random.default_rng([config.seed, generation, idx])
        if idx >= config.population - n_reset:
            out.append(random_network(city, rng, budget, max_lines, cost))
            continue
        p1 = population[tournament(pool, config.tournament, rng)]
        if rng.random() < config.crossover_rate:
            p2 = population[tournament(pool, config.tournament, rng)]
            child = crossover([list(x) for x in p1], [list(x) for x in p2], rng)
        else:
            child = [list(x) for x in p1]
        child = mutate(child, city, rng)
        out.append(repair(child, city, budget, max_lines, cost))
    return out


def _evaluate(
    population: Sequence[Network],
    cache: dict[str, float],
    fitness: FitnessFn,
    check: Callable[[Network], bool],
) -> list[float]:
    """Fitness of every individual. One `fitness` call with the networks not in the cache."""
    hashes = [genome_hash(net) for net in population]
    batch: list[Network] = []
    batch_hashes: list[str] = []
    seen: set[str] = set()
    for net, h in zip(population, hashes, strict=True):
        if h in cache or h in seen:
            continue
        if not check(net):
            raise RuntimeError(f"invalid network produced: {net}")
        seen.add(h)
        batch.append([list(line) for line in net])
        batch_hashes.append(h)
    if batch:
        values = fitness(batch)
        if len(values) != len(batch):
            raise ValueError(f"fitness returned {len(values)} values for {len(batch)} networks")
        for h, v in zip(batch_hashes, values, strict=True):
            cache[h] = float(v)
    return [cache[h] for h in hashes]


def _improved(new: float, reference: float, tol: float) -> bool:
    """True if `new` beats `reference` by at least `tol` relative."""
    return new <= reference - tol * abs(reference)


# ---------------------------------------------------------------------------
# files


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _dump(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, allow_nan=False)


def load_state(run_dir: Path) -> dict[str, Any]:
    """Read `run_dir/state.json`."""
    state: dict[str, Any] = json.loads((Path(run_dir) / STATE_FILE).read_text(encoding="utf-8"))
    return state


def _history_lines(run_dir: Path, upto: int) -> list[str]:
    path = run_dir / HISTORY_FILE
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [x for x in lines if x.strip() and int(json.loads(x)["generation"]) <= upto]


# ---------------------------------------------------------------------------
# loop


def run(
    city: CityInputs,
    *,
    budget: float,
    max_lines: int,
    cost: CostFn,
    fitness: FitnessFn,
    run_dir: Path,
    generations: int,
    config: EvolveConfig,
    config_hash: str,
    snapshot_hash: str,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    device: str = DEFAULT_DEVICE,
    champion_fitness: CheckFn | None = None,
) -> dict[str, Any]:
    """Evolve until the state reaches `generations` or the run is finished. Returns the state.

    Resumes from `run_dir/state.json` if it exists; refuses (ValueError) if the configuration
    hash, snapshot hash, evolution settings, budget, line limit or device differ.

    `device` names where `fitness` runs. A run on another device than "cpu" stores it in the
    state as `device`; a state without it was made on "cpu". With `champion_fitness` (the CPU
    fast evaluation), every new champion is scored again by it before it is saved: the
    champion stores that value as `fitness` and the device value as `device_fitness`, and a
    gap over `CHAMPION_TOL_MIN` minutes raises RuntimeError.

    With `deadline` (a `clock()` value, by default `time.monotonic`), no new generation starts
    once `clock() >= deadline`. The check sits only between generations, so the saved state is
    always a complete generation and resuming gives the same result as an uninterrupted run.
    No time is stored in the state or history.
    """
    config.check()
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    settings = asdict(config)

    def check(net: Network) -> bool:
        return is_valid(net, city, budget, max_lines, cost)

    cache: dict[str, float] = {}
    if (run_dir / STATE_FILE).exists():
        state = load_state(run_dir)
        expected = {
            "schema_version": SCHEMA_VERSION,
            "config_hash": config_hash,
            "snapshot_hash": snapshot_hash,
            "seed": config.seed,
            "settings": settings,
            "budget": float(budget),
            "max_lines": int(max_lines),
        }
        for key, value in expected.items():
            if state.get(key) != value:
                raise ValueError(f"cannot resume {run_dir}: {key} differs")
        made_on = state.get("device", DEFAULT_DEVICE)
        if made_on != device:
            raise ValueError(
                f"cannot resume {run_dir}: it was made on device {made_on!r}, not {device!r}"
            )
        for net, fit in zip(state["population"], state["fitness"], strict=True):
            cache.setdefault(genome_hash(net), float(fit))
        history = _history_lines(run_dir, int(state["generation"]))
        _write_atomic(run_dir / HISTORY_FILE, "".join(x + "\n" for x in history))
    else:
        rng = np.random.default_rng([config.seed, 0])
        pop = initial_population(city, rng, config.population, budget, max_lines, cost)
        fit = _evaluate(pop, cache, fitness, check)
        state = {
            "schema_version": SCHEMA_VERSION,
            "seed": config.seed,
            "config_hash": config_hash,
            "snapshot_hash": snapshot_hash,
            "settings": settings,
            "budget": float(budget),
            "max_lines": int(max_lines),
            "generation": 0,
            "population": pop,
            "fitness": fit,
            "champion": None,
            "stagnation": 0,
            "stagnation_reference": None,
            "finished": False,
        }
        if device != DEFAULT_DEVICE:
            state["device"] = device
        _write_atomic(run_dir / HISTORY_FILE, "")
        _write_atomic(run_dir / STATE_FILE, _dump(state))

    while int(state["generation"]) < generations and not state["finished"]:
        if deadline is not None and clock() >= deadline:
            break
        state = _step(
            state,
            city,
            budget,
            max_lines,
            cost,
            fitness,
            check,
            cache,
            config,
            run_dir,
            champion_fitness,
        )
    return state


def _step(
    state: dict[str, Any],
    city: CityInputs,
    budget: float,
    max_lines: int,
    cost: CostFn,
    fitness: FitnessFn,
    check: Callable[[Network], bool],
    cache: dict[str, float],
    config: EvolveConfig,
    run_dir: Path,
    champion_fitness: CheckFn | None = None,
) -> dict[str, Any]:
    gen = int(state["generation"]) + 1
    parents: list[Network] = state["population"]
    parent_fit: list[float] = state["fitness"]
    champion: dict[str, Any] | None = state["champion"]
    reset = champion is not None and int(state["stagnation"]) == config.stagnation_reset

    pop = next_population(parents, parent_fit, gen, reset, city, budget, max_lines, cost, config)
    fit = _evaluate(pop, cache, fitness, check)

    candidates = [(fit[i], genome_hash(pop[i]), pop[i]) for i in range(len(pop))]
    if champion is None:  # the first champion is the best of generations 0 and 1
        candidates += [(parent_fit[i], genome_hash(net), net) for i, net in enumerate(parents)]
    best_fit, best_hash, best_net = min(candidates, key=lambda c: (c[0], c[1]))

    stagnation = int(state["stagnation"])
    reference = state["stagnation_reference"]
    # On another device the champion's `fitness` is its CPU value; compare like with like.
    improved = champion is None or best_fit < float(
        champion.get("device_fitness", champion["fitness"])
    )
    if improved:
        champion = {
            "generation": gen,
            "fitness": best_fit,
            "lines": [list(line) for line in best_net],
            "hash": best_hash,
        }
        if champion_fitness is not None:
            cpu_fit = float(champion_fitness([list(line) for line in best_net]))
            if not abs(cpu_fit - best_fit) <= CHAMPION_TOL_MIN:
                raise RuntimeError(
                    f"champion of generation {gen}: device fitness {best_fit!r} and CPU fast "
                    f"fitness {cpu_fit!r} differ by more than {CHAMPION_TOL_MIN} min"
                )
            champion["fitness"] = cpu_fit
            champion["device_fitness"] = best_fit
        _write_atomic(run_dir / CHAMPION_DIR / f"gen-{gen:05d}.json", _dump(champion))
    assert champion is not None
    champ_fit = float(champion["fitness"])
    if reference is None or _improved(champ_fit, float(reference), config.finish_tol):
        stagnation, reference = 0, champ_fit
    else:
        stagnation += 1
    finished = stagnation >= config.finish_after

    entry = {
        "generation": gen,
        "champion_fitness": float(champion["fitness"]),
        "best_fitness": float(min(fit)),
        "median_fitness": float(statistics.median(fit)),
        "stagnation": stagnation,
        "reset": reset,
    }
    with (run_dir / HISTORY_FILE).open("a", encoding="utf-8") as f:
        f.write(_dump(entry) + "\n")

    new_state = {
        **state,
        "generation": gen,
        "population": pop,
        "fitness": fit,
        "champion": champion,
        "stagnation": stagnation,
        "stagnation_reference": reference,
        "finished": finished,
    }
    _write_atomic(run_dir / STATE_FILE, _dump(new_state))
    return new_state
