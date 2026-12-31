"""Compare an evolved network with the real U-Bahn (design section 8, requirement 7).

Geometry. Stations are candidate positions (`Study.candidate_xy`, metres) of the stops of a
network, each candidate once. Track is the straight segments between consecutive stops, each
unordered stop pair once, for evolved and real networks alike (so real track is not the curved
OSM path). Station overlap is the share of real stations with an evolved station within 750 m,
and the reverse. Track overlap is the share of evolved track length within 500 m of real track:
each evolved segment is cut into equal pieces of at most 50 m, and a piece counts when its
midpoint is within 500 m of the nearest real segment.

Chance level. The same three figures for `--chance` (200) random networks, as the median and
5th and 95th percentiles. The networks fill the budget like the champion does: each starts as
`genome.random_network` on the real network's budget and line limit, then `genome.add_line` (or
`genome.extend_end` once it has the line limit) followed by `genome.repair` grows it, keeping a
step only when it raises the cost, until it uses at least `FILL_SHARE` (90%) of the budget. A
network that has not reached that share after `GROW_STEPS` steps is dropped and a new one is
drawn. Everything comes from one generator seeded with `--chance-seed`, so the sample is
deterministic. Only genome functions build the networks (they never see the real U-Bahn) and
repair keeps each one valid. `chance.cost_share_of_budget` records the share they use.

Cached full results. The baseline, real network and champion full evaluations are taken from
`run_dir/full_results.npz` (written by `metro export`) when an entry there has the same config
hash, snapshot hash and lines (`metro.export.network_key`); their `source` then names that file.
The baseline still runs when its car times (`baseline_car.npy`) are missing. The sensitivity
case baselines always run.

Sensitivity. Twelve cases: theta, trips per resident, mean trip distance, headway (U-Bahn and
S-Bahn headways together), transfer penalty and the station cost weight, each times 0.7 and 1.3,
one at a time. Each case compares the champion's and the real network's fitness (lower is better)
under the changed value, using the FAST evaluation, never the full one:

- theta, headway, transfer penalty: car times stay frozen at the main baseline's full solution,
  as during evolution. They are not re-solved under the changed value.
- trips per resident, mean trip distance: these change the trip matrix, which the main
  baseline's car times do not match (and a uniform scaling of trips cancels out of the
  trip-weighted fitness when car times are frozen). So each of these four cases runs its own
  full baseline evaluation with the changed demand and freezes its car times. These runs go in
  parallel with the main full evaluations.
- station cost weight: fitness does not change, so the case uses the main fast fitness. Both
  networks' cost is recomputed with the changed weight; the real network's cost is the changed
  budget. The champion beats the real network in this case only if its fitness is lower AND its
  cost is within the changed budget.

Headline. "Rediscovered" only if the share of real stations matched is above the chance 95th
percentile. "Beat" only if the champion wins the main full evaluation and at least 80% of the
sensitivity cases; its copy says "in this simulation". Otherwise a neutral headline.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib
import json
import os
import sys
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import Future, ProcessPoolExecutor
from dataclasses import dataclass
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np

from metro import cost as cost_module
from metro.city import CityError, add_city_argument, load_city
from metro.cost import NetworkCost
from metro.evaluate import Evaluator, FloatArray, Result, Study
from metro.evolve import CHAMPION_DIR, STATE_FILE
from metro.export import FULL_RESULTS, cached_summaries
from metro.genome import CityInputs, CostFn, Network, add_line, extend_end, random_network, repair
from metro.pipeline import BASELINE_FILE, BASELINE_META, BLAS_VARS, city_inputs
from metro.snapshot import load_config

STATION_RADIUS_M = 750.0
TRACK_RADIUS_M = 500.0
TRACK_STEP_M = 50.0
CHANCE_NETWORKS = 200
CHANCE_SEED = 20240
FILL_SHARE = 0.9
GROW_STEPS = 400
MAX_FAILED_PER_NETWORK = 5
SENSITIVITY = 0.3
BEAT_SHARE = 0.8
OUTPUT_JSON = "comparison.json"
OUTPUT_PNG = "comparison.png"
STATION_WEIGHT_CASE = "station_cost_weight"

Lines = Sequence[Sequence[int]]


# ---------------------------------------------------------------------------
# geometry


def network_stops_xy(lines: Lines, candidate_xy: FloatArray) -> FloatArray:
    """Positions of the network's stops, each candidate once, in id order."""
    ids = sorted({int(c) for line in lines for c in line})
    return np.asarray(candidate_xy[ids], dtype=np.float64).reshape(-1, 2)


def network_segments(lines: Lines, candidate_xy: FloatArray) -> FloatArray:
    """Straight segments (x0, y0, x1, y1) between consecutive stops, each stop pair once."""
    pairs = sorted(
        {
            (min(int(a), int(b)), max(int(a), int(b)))
            for line in lines
            for a, b in zip(line, line[1:], strict=False)
            if int(a) != int(b)
        }
    )
    if not pairs:
        return np.zeros((0, 4), dtype=np.float64)
    idx = np.asarray(pairs, dtype=np.int64)
    return np.hstack([candidate_xy[idx[:, 0]], candidate_xy[idx[:, 1]]]).astype(np.float64)


def point_segment_distance(points: FloatArray, segments: FloatArray) -> FloatArray:
    """Distance from each point (p x 2) to each segment (k x 4). Returns p x k."""
    a = segments[None, :, 0:2]
    ab = segments[None, :, 2:4] - a
    ap = points[:, None, :] - a
    denom = (ab**2).sum(axis=-1)
    safe = np.where(denom > 0, denom, 1.0)
    t = np.clip(np.where(denom > 0, (ap * ab).sum(axis=-1) / safe, 0.0), 0.0, 1.0)
    d = ap - t[..., None] * ab
    out: FloatArray = np.hypot(d[..., 0], d[..., 1])
    return out


def _nearest_segment_distance(points: FloatArray, segments: FloatArray) -> FloatArray:
    if segments.shape[0] == 0:
        return np.full(points.shape[0], np.inf)
    chunks = [
        point_segment_distance(points[i : i + 4096], segments).min(axis=1)
        for i in range(0, points.shape[0], 4096)
    ]
    return np.concatenate(chunks) if chunks else np.zeros(0)


def station_overlap(
    real_xy: FloatArray, evolved_xy: FloatArray, radius_m: float = STATION_RADIUS_M
) -> tuple[float, float]:
    """(share of real stations with an evolved one within radius, share of evolved with a real).

    A share over an empty set is 0.
    """
    if real_xy.shape[0] == 0 or evolved_xy.shape[0] == 0:
        return 0.0, 0.0
    diff = real_xy[:, None, :] - evolved_xy[None, :, :]
    close = np.hypot(diff[..., 0], diff[..., 1]) <= radius_m
    return float(close.any(axis=1).mean()), float(close.any(axis=0).mean())


def track_overlap(
    real_segments: FloatArray,
    evolved_segments: FloatArray,
    radius_m: float = TRACK_RADIUS_M,
    step_m: float = TRACK_STEP_M,
) -> float:
    """Share of evolved track length within radius of real track. 0 for no evolved track."""
    if evolved_segments.shape[0] == 0:
        return 0.0
    a = evolved_segments[:, 0:2]
    ab = evolved_segments[:, 2:4] - a
    length = np.hypot(ab[:, 0], ab[:, 1])
    total = float(length.sum())
    if total <= 0:
        return 0.0
    pieces = np.maximum(1, np.ceil(length / step_m)).astype(np.int64)
    seg = np.repeat(np.arange(length.size), pieces)
    j = np.arange(seg.size) - np.repeat(np.cumsum(pieces) - pieces, pieces)
    t = (j + 0.5) / pieces[seg]
    points = a[seg] + t[:, None] * ab[seg]
    weight = (length / pieces)[seg]
    near = _nearest_segment_distance(points, real_segments) <= radius_m
    return float(weight[near].sum() / total)


def overlaps(lines: Lines, real_lines: Lines, candidate_xy: FloatArray) -> dict[str, float]:
    real_st, evo_st = station_overlap(
        network_stops_xy(real_lines, candidate_xy), network_stops_xy(lines, candidate_xy)
    )
    track = track_overlap(
        network_segments(real_lines, candidate_xy), network_segments(lines, candidate_xy)
    )
    return {
        "real_stations_matched": real_st,
        "evolved_stations_matched": evo_st,
        "evolved_track_near_real": track,
    }


def chance_summary(values: Sequence[float]) -> dict[str, float]:
    """Median and 5th and 95th percentiles (linear interpolation), and the sample size."""
    arr = np.asarray(values, dtype=np.float64)
    p5, median, p95 = np.percentile(arr, [5.0, 50.0, 95.0])
    return {"median": float(median), "p5": float(p5), "p95": float(p95), "n": int(arr.size)}


def budget_filling_network(
    city: CityInputs,
    rng: np.random.Generator,
    budget: float,
    max_lines: int,
    cost: CostFn,
    fill_share: float = FILL_SHARE,
    steps: int = GROW_STEPS,
) -> Network | None:
    """A random network grown until it uses at least fill_share of the budget, else None."""
    net = random_network(city, rng, budget, max_lines, cost)
    current = cost(net)
    for _ in range(steps):
        if current >= fill_share * budget:
            break
        grow = add_line if len(net) < max_lines else extend_end
        trial = repair(grow(net, city, rng), city, budget, max_lines, cost)
        trial_cost = cost(trial)
        if trial_cost > current:
            net, current = trial, trial_cost
    return net if current >= fill_share * budget else None


def chance_networks(
    city: CityInputs,
    rng: np.random.Generator,
    n: int,
    budget: float,
    max_lines: int,
    cost: CostFn,
    fill_share: float = FILL_SHARE,
) -> tuple[list[Network], int]:
    """n budget-filling networks and the number of dropped attempts.

    Raises RuntimeError after MAX_FAILED_PER_NETWORK * n dropped attempts.
    """
    nets: list[Network] = []
    failed = 0
    while len(nets) < n:
        net = budget_filling_network(city, rng, budget, max_lines, cost, fill_share)
        if net is not None:
            nets.append(net)
            continue
        failed += 1
        if failed > MAX_FAILED_PER_NETWORK * max(n, 1):
            raise RuntimeError(
                f"only {len(nets)} of {n} random networks reached {fill_share:.0%} of the budget"
            )
    return nets, failed


# ---------------------------------------------------------------------------
# headline


@dataclass(frozen=True)
class Headline:
    text: str
    rediscovered: bool
    beat: bool


def headline(
    *,
    station_overlap_real: float,
    chance_p95: float,
    champion_wins_full: bool,
    sensitivity_win_share: float,
    city: str,
) -> Headline:
    """The headline allowed by the results (design section 8).

    `city` is the display name from config/cities/<city>.yaml; there is no default, so each
    city's headline names its own city.
    """
    rediscovered = station_overlap_real > chance_p95
    beat = champion_wins_full and sensitivity_win_share >= BEAT_SHARE
    if rediscovered and beat:
        text = f"Evolution rediscovered much of {city}'s U-Bahn and beat it in this simulation"
    elif rediscovered:
        text = f"Evolution rediscovered much of {city}'s U-Bahn"
    elif beat:
        text = f"An evolved network beat {city}'s U-Bahn in this simulation"
    else:
        text = f"An evolved metro for {city}, compared with the real U-Bahn"
    return Headline(text=text, rediscovered=rediscovered, beat=beat)


# ---------------------------------------------------------------------------
# sensitivity


@dataclass(frozen=True)
class Case:
    name: str
    parameters: tuple[str, ...]  # config parameters scaled; empty for the station cost weight
    factor: float
    demand: bool  # changes the trip matrix


_GROUPS: tuple[tuple[str, tuple[str, ...], bool], ...] = (
    ("theta", ("theta",), False),
    ("trips_per_resident", ("trips_per_resident_peak_hour",), True),
    ("mean_trip_distance", ("target_mean_trip_km",), True),
    ("headway", ("ubahn_headway_min", "sbahn_headway_min"), False),
    ("transfer_penalty", ("transfer_penalty_min",), False),
    (STATION_WEIGHT_CASE, (), False),
)
SENSITIVITY_CASES: tuple[Case, ...] = tuple(
    Case(name, params, factor, demand)
    for name, params, demand in _GROUPS
    for factor in (round(1.0 - SENSITIVITY, 10), round(1.0 + SENSITIVITY, 10))
)


def scaled_config(
    config: Mapping[str, Any], parameters: Sequence[str], factor: float
) -> dict[str, Any]:
    """A deep copy of config with each named parameter value multiplied by factor."""
    out = copy.deepcopy(dict(config))
    for name in parameters:
        out["parameters"][name]["value"] = float(out["parameters"][name]["value"]) * factor
    return out


def station_cost_total(cost: NetworkCost, station_weight: float) -> float:
    """Total cost with a different station weight (design section 6)."""
    return cost.total + (station_weight - cost_module.STATION_WEIGHT) * cost.stations


# ---------------------------------------------------------------------------
# worker jobs


def _summary(result: Result, seconds: float) -> dict[str, Any]:
    return {
        "fitness_min": result.fitness,
        "mean_time_min": result.mean_time_min,
        "shares": result.shares,
        "iterations": result.iterations,
        "road_gap": result.road_gap,
        "seconds": seconds,
    }


def _full_job(
    snap: str, rail: str, config: dict[str, Any], lines: list[list[int]]
) -> tuple[dict[str, Any], FloatArray]:
    start = time.perf_counter()
    ev = Evaluator(Study.load(Path(snap), Path(rail), config), config)
    result = ev.full(lines)
    return _summary(result, time.perf_counter() - start), result.car_times


def _case_job(
    snap: str, rail: str, config: dict[str, Any], nets: list[list[list[int]]]
) -> dict[str, Any]:
    """A full baseline under this config, then fast fitness of each network on its car times."""
    start = time.perf_counter()
    ev = Evaluator(Study.load(Path(snap), Path(rail), config), config)
    base = ev.full([])
    ev.freeze(base.car_times)
    return {
        "baseline": _summary(base, time.perf_counter() - start),
        "fast": [ev.fast(net).fitness for net in nets],
    }


# ---------------------------------------------------------------------------
# run


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def latest_champion(run_dir: Path) -> dict[str, Any]:
    files = sorted((run_dir / CHAMPION_DIR).glob("gen-*.json"))
    if not files:
        raise FileNotFoundError(f"no champion in {run_dir / CHAMPION_DIR}")
    champ: dict[str, Any] = json.loads(files[-1].read_text(encoding="utf-8"))
    return champ


def _matching_report(path: Path, hashes: Mapping[str, str]) -> dict[str, Any] | None:
    """The evaluation report if it records the same config and snapshot hashes, else None."""
    if not path.exists():
        return None
    report: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if all(report.get(k) == v for k, v in hashes.items()):
        return report
    return None


def _cached_car(run_dir: Path, hashes: Mapping[str, str]) -> FloatArray | None:
    path, meta = run_dir / BASELINE_FILE, run_dir / BASELINE_META
    if path.exists() and meta.exists():
        if json.loads(meta.read_text(encoding="utf-8")) == dict(hashes):
            car: FloatArray = np.load(path, allow_pickle=False)
            return car
    return None


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="metro compare", description="Compare champion and real.")
    add_city_argument(p)
    p.add_argument("--run-dir", type=Path, default=None, help="default runs/<city>/seed-42")
    p.add_argument("--chance", type=int, default=CHANCE_NETWORKS, help="random networks")
    p.add_argument("--chance-seed", type=int, default=CHANCE_SEED)
    p.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    return p


def run_default(argv: Sequence[str] | None = None) -> int:
    """`metro compare`: write run_dir/comparison.json and, with matplotlib, comparison.png."""
    parser = _parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    t0 = time.perf_counter()
    try:
        city = load_city(args.city)
    except CityError as exc:
        parser.error(str(exc))
    run_dir: Path = args.run_dir or city.runs_dir / "seed-42"
    snap_path = city.snapshot_path
    rail_path = city.rail_path
    hashes = {
        "config_hash": _sha256(city.config_path),
        "snapshot_hash": _sha256(snap_path),
    }
    champ = latest_champion(run_dir)
    champion: list[list[int]] = [[int(c) for c in line] for line in champ["lines"]]
    warnings: list[str] = []
    state_path = run_dir / STATE_FILE
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        for key, value in hashes.items():
            if state.get(key) != value:
                warnings.append(f"{key} of the run differs from the current one")
    for w in warnings:
        print(f"metro compare: warning: {w}", file=sys.stderr)

    config = load_config(city.config_path)
    study = Study.load(snap_path, rail_path, config)
    ev = Evaluator(study, config)
    real = [list(line) for line in study.real_u_lines]
    budget_cost = ev.u_cost(real)
    champ_cost = ev.u_cost(champion)
    budget = float(budget_cost.total)
    max_lines = len(real)

    report = _matching_report(city.evaluation_report, hashes)
    car = _cached_car(run_dir, hashes)
    cached = cached_summaries(
        run_dir,
        {"baseline": [], "real": real, "champion": champion},
        hashes["config_hash"],
        hashes["snapshot_hash"],
    )
    cache_source = (run_dir / FULL_RESULTS).as_posix()
    run_champ = "champion" not in cached
    run_base = car is None or (report is None and "baseline" not in cached)
    run_real = report is None and "real" not in cached
    for var in BLAS_VARS:
        os.environ[var] = "1"
    common = (str(snap_path), str(rail_path))
    demand_cases = [c for c in SENSITIVITY_CASES if c.demand]
    jobs = int(run_champ) + int(run_base) + int(run_real) + len(demand_cases)
    with ProcessPoolExecutor(
        max_workers=max(1, min(args.workers, jobs)), mp_context=get_context("spawn")
    ) as pool:
        champ_f: Future[tuple[dict[str, Any], FloatArray]] | None = None
        base_f: Future[tuple[dict[str, Any], FloatArray]] | None = None
        real_f: Future[tuple[dict[str, Any], FloatArray]] | None = None
        if run_champ:
            champ_f = pool.submit(_full_job, *common, dict(config), champion)
        if run_base:
            base_f = pool.submit(_full_job, *common, dict(config), [])
        if run_real:
            real_f = pool.submit(_full_job, *common, dict(config), real)
        case_f = {
            c: pool.submit(
                _case_job, *common, scaled_config(config, c.parameters, c.factor), [champion, real]
            )
            for c in demand_cases
        }

        # Geometry and chance level in this process while the full runs work.
        cxy = study.candidate_xy
        champ_overlap = overlaps(champion, real, cxy)
        city_in = city_inputs(study, config)
        rng = np.random.default_rng(args.chance_seed)
        samples: dict[str, list[float]] = {k: [] for k in champ_overlap}
        cost_share: list[float] = []
        chance_nets, chance_failed = chance_networks(
            city_in, rng, args.chance, budget, max_lines, lambda n: float(ev.u_cost(n).total)
        )
        for net in chance_nets:
            for k, v in overlaps(net, real, cxy).items():
                samples[k].append(v)
            cost_share.append(float(ev.u_cost(net).total) / budget)
        chance = {k: chance_summary(v) for k, v in samples.items()}
        chance_done = time.perf_counter()

        if champ_f is not None:
            champ_full, _ = champ_f.result()
        else:
            champ_full = {**cached["champion"], "source": cache_source}
        base_full: dict[str, Any] | None = None
        if base_f is not None:
            base_full, fresh_car = base_f.result()
            car = fresh_car if car is None else car
        if report is not None:
            source = city.evaluation_report.relative_to(city.root).as_posix()
            base_full = {**report["baseline"], "source": source}
            real_full = {**report["real"], "source": source}
        else:
            if base_full is None:
                base_full = {**cached["baseline"], "source": cache_source}
            if real_f is not None:
                real_full, _ = real_f.result()
            else:
                real_full = {**cached["real"], "source": cache_source}
        case_results = {c: f.result() for c, f in case_f.items()}
    full_done = time.perf_counter()
    assert car is not None

    ev.freeze(car)
    main_fast = {"champion": ev.fast(champion).fitness, "real": ev.fast(real).fitness}
    cases: list[dict[str, Any]] = []
    for c in SENSITIVITY_CASES:
        entry: dict[str, Any] = {
            "case": c.name,
            "parameters": list(c.parameters),
            "factor": c.factor,
        }
        if c.name == STATION_WEIGHT_CASE:
            weight = cost_module.STATION_WEIGHT * c.factor
            b = station_cost_total(budget_cost, weight)
            cc = station_cost_total(champ_cost, weight)
            ch_fit, re_fit = main_fast["champion"], main_fast["real"]
            within = cc <= b
            entry |= {
                "station_weight": weight,
                "budget": b,
                "champion_cost": cc,
                "champion_within_budget": within,
                "car_times": "main baseline",
            }
            wins = ch_fit < re_fit and within
        elif c.demand:
            res = case_results[c]
            ch_fit, re_fit = res["fast"]
            entry |= {"car_times": "case baseline (full)", "case_baseline": res["baseline"]}
            wins = ch_fit < re_fit
        else:
            case_ev = Evaluator(study, scaled_config(config, c.parameters, c.factor))
            case_ev.freeze(car)
            ch_fit, re_fit = case_ev.fast(champion).fitness, case_ev.fast(real).fitness
            entry["car_times"] = "main baseline"
            wins = ch_fit < re_fit
        entry |= {"champion_fitness": ch_fit, "real_fitness": re_fit, "champion_wins": wins}
        cases.append(entry)
    main_fast_wins = main_fast["champion"] < main_fast["real"]
    win_share = sum(e["champion_wins"] for e in cases) / len(cases)
    wins_full = float(champ_full["fitness_min"]) < float(real_full["fitness_min"])
    head = headline(
        station_overlap_real=champ_overlap["real_stations_matched"],
        chance_p95=chance["real_stations_matched"]["p95"],
        champion_wins_full=wins_full,
        sensitivity_win_share=win_share,
        city=city.display_name,
    )

    out = {
        "run_dir": str(run_dir),
        **hashes,
        "warnings": warnings,
        "champion": {
            "generation": champ["generation"],
            "hash": champ["hash"],
            "evolve_fitness": champ["fitness"],
            "lines": champion,
            "cost_total": champ_cost.total,
        },
        "budget": budget,
        "max_lines": max_lines,
        "full": {"baseline": base_full, "real": real_full, "champion": champ_full},
        "champion_wins_full": wins_full,
        "fast": main_fast,
        "overlap": champ_overlap,
        "chance": {
            **chance,
            "networks": args.chance,
            "seed": args.chance_seed,
            "cost_share_of_budget": chance_summary(cost_share),
            "lines": chance_summary([len(net) for net in chance_nets]),
            "fill_share": FILL_SHARE,
            "failed_attempts": chance_failed,
            "method": "genome.random_network grown with add_line/extend_end and repair "
            "to at least fill_share of the budget",
        },
        "sensitivity": {
            "cases": cases,
            "champion_win_share": win_share,
            "ranking_changes": sum(e["champion_wins"] != main_fast_wins for e in cases),
            "evaluation": "fast; see metro.compare docstring for the car times of each case",
        },
        "headline": {"text": head.text, "rediscovered": head.rediscovered, "beat": head.beat},
        "method": {
            "station_radius_m": STATION_RADIUS_M,
            "track_radius_m": TRACK_RADIUS_M,
            "track_step_m": TRACK_STEP_M,
            "sensitivity": SENSITIVITY,
            "beat_share": BEAT_SHARE,
            "positions": "Study.candidate_xy; track is straight segments between stops",
        },
        "seconds": {
            "chance": round(chance_done - t0, 1),
            "full_evaluations": round(full_done - t0, 1),
            "total": round(time.perf_counter() - t0, 1),
        },
    }
    path = run_dir / OUTPUT_JSON
    path.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {path}")
    _draw(study, real, champion, champ_overlap, run_dir / OUTPUT_PNG)
    print(json.dumps({"headline": out["headline"], "seconds": out["seconds"]}, indent=2))
    return 0


def _draw(
    study: Study, real: Lines, champion: Lines, overlap: Mapping[str, float], path: Path
) -> None:
    """Map of both networks over the S-Bahn, if matplotlib can be imported."""
    try:
        mpl: Any = importlib.import_module("matplotlib")
    except ImportError:
        print("matplotlib not installed; skipping the map (use uv run --with matplotlib)")
        return
    mpl.use("Agg")
    plt: Any = importlib.import_module("matplotlib.pyplot")
    xy = study.candidate_xy
    fig, axes = plt.subplots(1, 2, figsize=(14, 7), sharex=True, sharey=True)
    for ax, lines, title, colour in (
        (axes[0], real, "Real U-Bahn", "tab:blue"),
        (axes[1], champion, "Champion", "tab:red"),
    ):
        for s_line in study.s_lines:
            pts = study.s_xy[list(s_line.stations)]
            ax.plot(pts[:, 0], pts[:, 1], color="0.8", lw=1, zorder=1)
        for line in lines:
            pts = xy[list(line)]
            ax.plot(pts[:, 0], pts[:, 1], color=colour, lw=2, zorder=2)
            ax.scatter(pts[:, 0], pts[:, 1], s=8, color=colour, zorder=3)
        ax.set_title(title)
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
    fig.suptitle(
        f"Real stations matched {overlap['real_stations_matched']:.0%}, "
        f"evolved stations matched {overlap['evolved_stations_matched']:.0%}, "
        f"evolved track near real {overlap['evolved_track_near_real']:.0%} (grey: S-Bahn)"
    )
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"wrote {path}")


if __name__ == "__main__":
    raise SystemExit(run_default())
