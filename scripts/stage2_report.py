"""Numbers and fitness curve for the Checkpoint 2 report (reports/stage-2.md).

Run from the project root:

    MPLCONFIGDIR=status/logs/mpl uv run --with matplotlib python scripts/stage2_report.py

matplotlib is not a project dependency; `--with matplotlib` adds it for this run only.

Reads runs/munich/seed-42/ (state.json, history.jsonl, comparison.json, baseline_car.npy) and
writes reports/stage-2-numbers.json and reports/stage-2-fitness.png. No full evaluation runs.
It uses fast evaluation (frozen baseline car times, as in evolution and in the sensitivity
cases) and the geometry functions of metro.compare.

Checks (see reports/stage-2.md):
- structure of the champion and the real network: stop spacing before and after stops merge
  into S-Bahn stations, merges, shared stop pairs between lines, turns, circuity, cost split;
- what common-lines waiting (D28 P1) is worth: fast fitness with the common-lines nodes
  removed from the rail graph (an analysis-only patch inside this process, model code is not
  changed), and fast fitness with each champion line left out;
- chance level for budget-filling random networks: (a) the compare.py sample re-drawn, as a
  check; (b) random networks grown with genome.add_line / extend_end and repair until they use
  at least 90% of the budget; (c) the standard random networks filtered to >= 90% of budget.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

import metro.evaluate as evaluate_module
from metro import compare, genome
from metro.evaluate import Evaluator, Study
from metro.pipeline import city_inputs
from metro.rail import RailLine, rail_graph
from metro.snapshot import load_config

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "runs/munich/seed-42"
SNAP = ROOT / "data/munich/snapshot.json"
RAIL = ROOT / "data/munich/rail.json"
CONFIG = ROOT / "config/munich.yaml"
OUT_JSON = ROOT / "reports/stage-2-numbers.json"
OUT_PNG = ROOT / "reports/stage-2-fitness.png"
OUT_LINES_PNG = ROOT / "reports/stage-2-champion-lines.png"
OUT_FULL = ROOT / "reports/stage-2-fullcheck.json"
FULL_CASE = ("target_mean_trip_km", 0.7)  # the sensitivity case with the smallest fast margin
FILL_SHARE = 0.9


# ---------------------------------------------------------------------------
# fitness curve


def fitness_curve(history: list[dict[str, Any]], path: Path) -> dict[str, Any]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    gen = [h["generation"] for h in history]
    fig, ax = plt.subplots(figsize=(9, 5), dpi=120)
    ax.plot(gen, [h["median_fitness"] for h in history], color="0.6", label="median of population")
    ax.plot(
        gen,
        [h["best_fitness"] for h in history],
        color="tab:blue",
        lw=1,
        label="best of generation",
    )
    ax.plot(gen, [h["champion_fitness"] for h in history], color="tab:red", lw=2, label="champion")
    resets = [h["generation"] for h in history if h["reset"]]
    for r in resets:
        ax.axvline(r, color="0.8", ls=":", lw=1)
    ax.set_xlabel("generation")
    ax.set_ylabel("fast fitness, perceived minutes (lower is better)")
    ax.set_title("Munich, seed 42: fast fitness per generation")
    ax.legend()
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    champ = [h["champion_fitness"] for h in history]
    improvements = [
        h["generation"]
        for a, h in zip(champ, history[1:], strict=False)
        if h["champion_fitness"] < a
    ]
    return {
        "generations": len(history),
        "champion_first": champ[0],
        "champion_last": champ[-1],
        "champion_at": {
            str(g): champ[g - 1] for g in (1, 20, 50, 100, 150, 200, 250, 300) if g <= len(champ)
        },
        "median_last": history[-1]["median_fitness"],
        "resets": resets,
        "last_improvement": improvements[-1] if improvements else None,
        "improvements_after_200": sum(1 for g in improvements if g > 200),
        "gain_last_100": champ[-101] - champ[-1] if len(champ) > 100 else None,
        "stagnation_last": history[-1]["stagnation"],
    }


# ---------------------------------------------------------------------------
# structure


def _angle_deg(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    u, v = b - a, c - b
    cos = float(np.dot(u, v) / (np.linalg.norm(u) * np.linalg.norm(v)))
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


def _stats(values: Sequence[float]) -> dict[str, float]:
    arr = np.asarray(values, dtype=np.float64)
    return {
        "n": int(arr.size),
        "min": float(arr.min()),
        "p5": float(np.percentile(arr, 5)),
        "median": float(np.median(arr)),
        "max": float(arr.max()),
    }


def structure(
    ev: Evaluator, study: Study, lines: Sequence[Sequence[int]], u_headway: float
) -> dict[str, Any]:
    cxy = study.candidate_xy
    cand_gaps = [
        float(np.hypot(*(cxy[b] - cxy[a])))
        for line in lines
        for a, b in zip(line, line[1:], strict=False)
    ]
    built, node_xy, merged = ev._build(lines, with_s=False)
    built_s, node_xy_s, _ = ev._build(lines, with_s=True)
    n_s_lines = len(study.s_lines)
    node_gaps = [t for rl in built for t in rl.track_m]
    unique_cands = sorted({int(c) for line in lines for c in line})
    cand_merges = sum(1 for c in unique_cands if ev.cand_station[c] >= 0)
    collapsed = sum(len(line) - len(rl.stations) for line, rl in zip(lines, built, strict=False))
    repeated_nodes = sum(len(rl.stations) - len(set(rl.stations)) for rl in built)

    # shared stop pairs between U lines (node level, as the rail graph sees them)
    hop_lines: dict[tuple[int, int], set[int]] = {}
    hop_len: dict[tuple[int, int], float] = {}
    for li, rl in enumerate(built):
        for a, b, t in zip(rl.stations, rl.stations[1:], rl.track_m, strict=False):
            key = (min(a, b), max(a, b))
            hop_lines.setdefault(key, set()).add(li)
            hop_len[key] = t
    mult = Counter(len(v) for v in hop_lines.values())
    shared_km = sum(hop_len[k] for k, v in hop_lines.items() if len(v) >= 2) / 1000
    unique_km = sum(hop_len.values()) / 1000
    pair_shared: dict[str, int] = {}
    for i in range(len(built)):
        for j in range(i + 1, len(built)):
            n = sum(1 for v in hop_lines.values() if i in v and j in v)
            if n:
                pair_shared[f"{i + 1}-{j + 1}"] = n
    # hop-level first wait: one line h/2, k lines sharing the hop h/(2k)
    wait_by_mult = {str(k): u_headway / (2 * k) for k in sorted(mult)}

    # U hops that coincide with an S-Bahn hop (U + S common lines)
    s_hops = set()
    for rl in built_s[:n_s_lines]:
        for a, b in zip(rl.stations, rl.stations[1:], strict=False):
            s_hops.add((min(a, b), max(a, b)))
    u_s_hops = 0
    for rl in built_s[n_s_lines:]:
        for a, b in zip(rl.stations, rl.stations[1:], strict=False):
            if (min(a, b), max(a, b)) in s_hops:
                u_s_hops += 1

    turns: list[float] = []
    circuity: list[float] = []
    for rl in built:
        pts = node_xy[list(rl.stations)]
        for k in range(len(pts) - 2):
            turns.append(_angle_deg(pts[k], pts[k + 1], pts[k + 2]))
        end = float(np.hypot(*(pts[-1] - pts[0])))
        circuity.append(sum(rl.track_m) / end if end > 0 else float("inf"))
    cost = ev.u_cost(lines)
    return {
        "lines": len(lines),
        "stops_per_line": [len(line) for line in lines],
        "unique_candidate_stops": len(unique_cands),
        "unique_nodes_after_merge": cost.stations,
        "candidate_stops_merged_into_s": cand_merges,
        "s_stations_used": len(merged),
        "stops_collapsed_in_lines": collapsed,
        "repeated_nodes_in_a_line": repeated_nodes,
        "spacing_candidates_m": _stats(cand_gaps),
        "spacing_after_merge_m": _stats(node_gaps),
        "hops_after_merge_under_500m": sum(1 for g in node_gaps if g < 500),
        "hops_after_merge_under_300m": sum(1 for g in node_gaps if g < 300),
        "unique_hops": len(hop_lines),
        "hops_by_number_of_lines": {str(k): v for k, v in sorted(mult.items())},
        "line_hops_total": sum(len(v) for v in hop_lines.values()),
        "shared_track_km": shared_km,
        "unique_track_km": unique_km,
        "shared_track_share": shared_km / unique_km,
        "line_pairs_sharing_hops": pair_shared,
        "first_wait_min_by_lines_on_hop": wait_by_mult,
        "u_hops_on_s_hops": u_s_hops,
        "turns_over_90_deg": sum(1 for t in turns if t > 90),
        "turns_over_60_deg": sum(1 for t in turns if t > 60),
        "max_turn_deg": max(turns),
        "circuity_per_line": circuity,
        "cost": {
            "total": cost.total,
            "unique_track_km": cost.unique_track_km,
            "stations": cost.stations,
            "line_km": cost.line_km,
            "line_km_over_unique_km": cost.line_km / cost.unique_track_km,
            "track_part": 1.0 * cost.unique_track_km,
            "station_part": 0.5 * cost.stations,
            "line_km_part": 0.1 * cost.line_km,
        },
    }


# ---------------------------------------------------------------------------
# common lines counterfactual (analysis only)


def _station_times_no_common(
    n_stations: int,
    lines: Sequence[RailLine],
    *,
    boarding_penalty_min: float,
    transfer_penalty_min: float,
) -> np.ndarray:
    """metro.rail.station_times without the common-lines nodes: every line waits h/2."""
    n = n_stations
    if n == 0:
        return np.zeros((0, 0), dtype=np.float64)
    graph = rail_graph(
        n,
        lines,
        boarding_penalty_min=boarding_penalty_min,
        transfer_penalty_min=transfer_penalty_min,
    )
    sets = {node for node, (_, (kind, _)) in graph.vehicles.items() if kind == "set"}
    edges = {k: v for k, v in graph.edges.items() if k[0] not in sets and k[1] not in sets}
    rows = np.array([a for a, _ in edges], dtype=np.int64)
    cols = np.array([b for _, b in edges], dtype=np.int64)
    weights = np.array(list(edges.values()), dtype=np.float64)
    matrix = csr_matrix((weights, (rows, cols)), shape=(graph.n_nodes, graph.n_nodes))
    dist = dijkstra(matrix, directed=True, indices=np.arange(n))
    return np.asarray(dist[:, n : 2 * n], dtype=np.float64)


def common_lines_effect(
    ev: Evaluator, champion: list[list[int]], real: list[list[int]]
) -> dict[str, Any]:
    with_cl = {
        "champion": ev.fast(champion).fitness,
        "real": ev.fast(real).fitness,
        "baseline": ev.fast([]).fitness,
    }
    original = evaluate_module.station_times
    evaluate_module.station_times = _station_times_no_common  # type: ignore[assignment]
    try:
        without = {
            "champion": ev.fast(champion).fitness,
            "real": ev.fast(real).fitness,
            "baseline": ev.fast([]).fitness,
        }
    finally:
        evaluate_module.station_times = original
    return {
        "fast_with_common_lines": with_cl,
        "fast_without_common_lines": without,
        "margin_with": with_cl["real"] - with_cl["champion"],
        "margin_without": without["real"] - without["champion"],
        "common_lines_gain_champion": without["champion"] - with_cl["champion"],
        "common_lines_gain_real": without["real"] - with_cl["real"],
    }


def leave_one_out(ev: Evaluator, champion: list[list[int]]) -> dict[str, float]:
    full = ev.fast(champion).fitness
    return {
        str(i + 1): ev.fast(champion[:i] + champion[i + 1 :]).fitness - full
        for i in range(len(champion))
    }


# ---------------------------------------------------------------------------
# chance


def _overlap_samples(
    nets: list[list[list[int]]], real: list[list[int]], cxy: np.ndarray
) -> dict[str, Any]:
    keys = ("real_stations_matched", "evolved_stations_matched", "evolved_track_near_real")
    vals: dict[str, list[float]] = {k: [] for k in keys}
    for net in nets:
        for k, v in compare.overlaps(net, real, cxy).items():
            vals[k].append(v)
    return {k: compare.chance_summary(v) for k, v in vals.items()}


def chance_sets(
    ev: Evaluator,
    study: Study,
    config: dict[str, Any],
    real: list[list[int]],
    budget: float,
    n: int,
    filter_n: int,
) -> dict[str, Any]:
    city = city_inputs(study, config)
    max_lines = len(real)
    cxy = study.candidate_xy

    def cost(net: genome.Network) -> float:
        return float(ev.u_cost(net).total)

    out: dict[str, Any] = {}

    # (a) the compare.py sample, re-drawn with its seed (a reproducibility check)
    rng = np.random.default_rng(compare.CHANCE_SEED)
    nets = [
        genome.random_network(city, rng, budget, max_lines, cost)
        for _ in range(compare.CHANCE_NETWORKS)
    ]
    out["standard"] = _overlap_samples(nets, real, cxy)
    out["standard"]["cost_share"] = compare.chance_summary([cost(x) / budget for x in nets])
    out["standard"]["lines"] = compare.chance_summary([len(x) for x in nets])

    # (b) grown until they use at least FILL_SHARE of the budget
    t0 = time.perf_counter()
    rng = np.random.default_rng(20250)
    grown: list[list[list[int]]] = []
    failed = 0
    while len(grown) < n and failed < 5 * n:
        net = genome.random_network(city, rng, budget, max_lines, cost)
        c = cost(net)
        for _ in range(400):
            if c >= FILL_SHARE * budget:
                break
            if len(net) < max_lines:
                trial = genome.add_line(net, city, rng)
            else:
                trial = genome.extend_end(net, city, rng)
            trial = genome.repair(trial, city, budget, max_lines, cost)
            tc = cost(trial)
            if tc > c:
                net, c = trial, tc
        if c >= FILL_SHARE * budget:
            grown.append(net)
        else:
            failed += 1
    out["grown_to_90pct"] = _overlap_samples(grown, real, cxy)
    out["grown_to_90pct"]["cost_share"] = compare.chance_summary([cost(x) / budget for x in grown])
    out["grown_to_90pct"]["lines"] = compare.chance_summary([len(x) for x in grown])
    out["grown_to_90pct"]["stations"] = compare.chance_summary(
        [ev.u_cost(x).stations for x in grown]
    )
    out["grown_to_90pct"]["failed_attempts"] = failed
    out["grown_to_90pct"]["seed"] = 20250
    out["grown_to_90pct"]["seconds"] = round(time.perf_counter() - t0, 1)

    # (c) standard random networks, kept only if they use at least FILL_SHARE of the budget
    rng = np.random.default_rng(20260)
    kept: list[list[list[int]]] = []
    drawn = 0
    while drawn < filter_n:
        net = genome.random_network(city, rng, budget, max_lines, cost)
        drawn += 1
        if cost(net) >= FILL_SHARE * budget:
            kept.append(net)
    out["filtered_to_90pct"] = _overlap_samples(kept, real, cxy) if kept else {}
    out["filtered_to_90pct"]["drawn"] = drawn
    out["filtered_to_90pct"]["kept"] = len(kept)
    out["filtered_to_90pct"]["seed"] = 20260
    return out


def line_panels(study: Study, champion: list[list[int]], real: list[list[int]], path: Path) -> None:
    """One small map per champion line, over all real lines (grey) and the other champion lines."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    cxy = study.candidate_xy
    fig, axes = plt.subplots(2, 4, figsize=(16, 8.4), dpi=100)
    for i, ax in enumerate(axes.flat):
        for line in real:
            xy = cxy[line]
            ax.plot(xy[:, 0], xy[:, 1], color="0.85", lw=1)
        for j, line in enumerate(champion):
            if j != i:
                xy = cxy[line]
                ax.plot(xy[:, 0], xy[:, 1], color="tab:blue", lw=0.8, alpha=0.4)
        if i < len(champion):
            xy = cxy[champion[i]]
            ax.plot(xy[:, 0], xy[:, 1], color="tab:red", lw=2.2, marker="o", ms=3)
            ax.plot(xy[0, 0], xy[0, 1], marker="s", color="k", ms=6)
            ax.set_title(
                f"champion line {i + 1} ({len(champion[i])} stops; square = first)", fontsize=9
            )
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
    fig.suptitle("Champion lines one by one (red), other champion lines (blue), real U-Bahn (grey)")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def full_check(champion: list[list[int]], real: list[list[int]]) -> dict[str, Any]:
    """Full evaluation of champion and real network in the weakest sensitivity case (2 runs)."""
    import os
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context

    from metro.pipeline import BLAS_VARS

    for var in BLAS_VARS:
        os.environ[var] = "1"
    name, factor = FULL_CASE
    config = compare.scaled_config(load_config(CONFIG), [name], factor)
    t0 = time.perf_counter()
    with ProcessPoolExecutor(max_workers=2, mp_context=get_context("spawn")) as pool:
        futs = {
            k: pool.submit(compare._full_job, str(SNAP), str(RAIL), config, net)
            for k, net in (("champion", champion), ("real", real))
        }
        res = {k: f.result()[0] for k, f in futs.items()}
    return {
        "case": f"{name} x{factor}",
        "full": res,
        "full_margin": res["real"]["fitness_min"] - res["champion"]["fitness_min"],
        "champion_wins": res["champion"]["fitness_min"] < res["real"]["fitness_min"],
        "seconds": round(time.perf_counter() - t0, 1),
    }


# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--chance", type=int, default=200, help="budget-filling random networks")
    parser.add_argument("--filter-draws", type=int, default=2000, help="standard draws to filter")
    parser.add_argument("--no-png", action="store_true")
    parser.add_argument(
        "--full-check",
        action="store_true",
        help=f"run 2 full evaluations ({FULL_CASE}) into {OUT_FULL.name}",
    )
    args = parser.parse_args()
    if args.full_check:
        comp = json.loads((RUN / "comparison.json").read_text())
        champ = [[int(c) for c in line] for line in comp["champion"]["lines"]]
        study0 = Study.load(SNAP, RAIL, load_config(CONFIG))
        res = full_check(champ, [list(x) for x in study0.real_u_lines])
        OUT_FULL.write_text(json.dumps(res, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps(res, indent=2))
        return 0

    history = [json.loads(x) for x in (RUN / "history.jsonl").read_text().splitlines() if x.strip()]
    comp = json.loads((RUN / "comparison.json").read_text())
    out: dict[str, Any] = {}
    if not args.no_png:
        out["fitness_curve"] = fitness_curve(history, OUT_PNG)

    config = load_config(CONFIG)
    study = Study.load(SNAP, RAIL, config)
    ev = Evaluator(study, config)
    ev.freeze(np.load(RUN / "baseline_car.npy"))
    champion = [[int(c) for c in line] for line in comp["champion"]["lines"]]
    real = [list(line) for line in study.real_u_lines]
    budget = float(ev.u_cost(real).total)
    u_headway = float(config["parameters"]["ubahn_headway_min"]["value"])

    if not args.no_png:
        line_panels(study, champion, real, OUT_LINES_PNG)
    out["structure"] = {
        "champion": structure(ev, study, champion, u_headway),
        "real": structure(ev, study, real, u_headway),
    }
    out["common_lines"] = common_lines_effect(ev, champion, real)
    out["leave_one_out_fast_loss"] = leave_one_out(ev, champion)
    full = comp["full"]
    out["margin"] = {
        "full_champion": full["champion"]["fitness_min"],
        "full_real": full["real"]["fitness_min"],
        "full_margin": full["real"]["fitness_min"] - full["champion"]["fitness_min"],
        "full_margin_share": (full["real"]["fitness_min"] - full["champion"]["fitness_min"])
        / full["real"]["fitness_min"],
        "fast_champion": comp["fast"]["champion"],
        "fast_real": comp["fast"]["real"],
        "fast_margin": comp["fast"]["real"] - comp["fast"]["champion"],
        "fast_minus_full_champion": comp["fast"]["champion"] - full["champion"]["fitness_min"],
        "fast_minus_full_real": comp["fast"]["real"] - full["real"]["fitness_min"],
        "gain_over_baseline_full_champion": full["baseline"]["fitness_min"]
        - full["champion"]["fitness_min"],
        "gain_over_baseline_full_real": full["baseline"]["fitness_min"]
        - full["real"]["fitness_min"],
        "sensitivity_margins": {
            f"{c['case']} x{c['factor']}": c["real_fitness"] - c["champion_fitness"]
            for c in comp["sensitivity"]["cases"]
        },
    }
    out["chance"] = chance_sets(ev, study, config, real, budget, args.chance, args.filter_draws)
    out["overlap_champion"] = comp["overlap"]
    if OUT_FULL.exists():
        out["full_check"] = json.loads(OUT_FULL.read_text())
    out["chance_compare_json"] = {k: v for k, v in comp["chance"].items() if isinstance(v, dict)}
    OUT_JSON.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {OUT_JSON}" + ("" if args.no_png else f" and {OUT_PNG}"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
