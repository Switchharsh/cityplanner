"""Numbers and map for the Checkpoint 1 report (reports/stage-1.md).

Run from the project root:

    uv run --with matplotlib python scripts/stage1_report.py

Writes reports/stage-1-numbers.json and reports/stage-1-network.png, and prints a summary.
matplotlib is not a project dependency; `--with matplotlib` adds it for this run only.

The baseline full evaluation (no U-Bahn) gives the link flows for the most congested roads.
It takes several minutes, so its output is cached in /tmp, keyed on the input file hashes.
Pass --no-tests to skip the pytest run, --map-only to redraw only the PNG, and
--cache-dir DIR to keep the cache somewhere that survives between runs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from metro import snapshot
from metro.evaluate import Evaluator, Study
from metro.snapshot import load_config, metres

ROOT = Path(__file__).resolve().parent.parent
SNAP = ROOT / "data/munich/snapshot.json"
RAIL = ROOT / "data/munich/rail.json"
MANIFEST = ROOT / "data/munich/manifest.json"
EVALUATION = ROOT / "runs/evaluation.json"
AGREEMENT = ROOT / "runs/agreement.json"
OUT_JSON = ROOT / "reports/stage-1-numbers.json"
OUT_PNG = ROOT / "reports/stage-1-network.png"
CACHE_DIR = Path("/tmp")  # --cache-dir overrides; some sandboxes clear /tmp between commands

TESTS = [
    "tests/test_snapshot.py",
    "tests/test_demand.py",
    "tests/test_rail.py",
    "tests/test_roads.py",
    "tests/test_validate.py",
    "tests/test_fetch.py",
    "tests/test_setup.py",
    "tests/reference/test_rail_cost.py",
    "tests/reference/test_roads.py",
]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_tests() -> dict[str, Any]:
    start = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *TESTS],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    summary = lines[-1] if lines else "(no output)"
    pattern = r"(\d+) (passed|failed|error|errors|skipped)"
    counts = {k: int(v) for v, k in re.findall(pattern, summary)}
    return {
        "command": "pytest -q " + " ".join(TESTS),
        "summary": summary,
        "counts": counts,
        "exit_code": proc.returncode,
        "seconds": time.perf_counter() - start,
    }


def baseline_full(study: Study, config: dict[str, Any], cache_dir: Path) -> dict[str, Any]:
    """Full baseline evaluation (no U-Bahn), cached in /tmp."""
    key = hashlib.sha256(
        (sha(SNAP) + sha(RAIL) + sha(snapshot.CONFIG_PATH)).encode()
    ).hexdigest()[:16]
    cache = cache_dir / f"stage1_baseline_full_{key}.npz"
    if cache.exists():
        data = np.load(cache, allow_pickle=False)
        meta = json.loads(str(data["meta"]))
        return {**meta, "link_flows": data["link_flows"], "cache": str(cache), "cached": True}
    ev = Evaluator(study, config)
    start = time.perf_counter()
    result = ev.full([])
    seconds = time.perf_counter() - start
    assert result.link_flows is not None
    meta = {
        "seconds": seconds,
        "fitness_min": result.fitness,
        "iterations": result.iterations,
        "road_gap": result.road_gap,
        "shares": result.shares,
    }
    np.savez(cache, link_flows=result.link_flows, meta=np.array(json.dumps(meta)))
    return {**meta, "link_flows": result.link_flows, "cache": str(cache), "cached": False}


def road_groups(links: list[Any], flows: Any, vc: Any) -> list[list[int]]:
    """Road links over capacity, joined into stretches, most congested stretch first.

    The snapshot keeps no road names or OSM ids, so one road is split into many links. Links
    of the same class and direction that meet end to end with the same flow (within 1 vehicle
    per hour) count as one stretch.
    """
    over = [i for i in range(len(links)) if vc[i] > 1.0]
    by_tail: dict[int, list[int]] = {}
    for i in over:
        by_tail.setdefault(int(links[i][0]), []).append(i)
    parent = {i: i for i in over}

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in over:
        for j in by_tail.get(int(links[i][1]), []):
            if links[j][5] == links[i][5] and abs(flows[i] - flows[j]) < 1.0:
                parent[find(i)] = find(j)
    groups: dict[int, list[int]] = {}
    for i in over:
        groups.setdefault(find(i), []).append(i)
    return sorted(groups.values(), key=lambda g: -max(vc[j] for j in g))


def nearest_station_name(
    lon: float, lat: float, stations: list[dict[str, Any]]
) -> tuple[str, float]:
    xy = np.asarray(metres([(lon, lat)])[0])
    sxy = np.asarray(metres([(float(s["lon"]), float(s["lat"])) for s in stations]))
    d = np.hypot(sxy[:, 0] - xy[0], sxy[:, 1] - xy[1])
    i = int(np.argmin(d))
    return str(stations[i]["name"]), float(d[i])


def compute(run_pytest: bool, cache_dir: Path = CACHE_DIR) -> dict[str, Any]:
    out: dict[str, Any] = {}
    out["tests"] = run_tests() if run_pytest else None

    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    rail = json.loads(RAIL.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    evaluation = json.loads(EVALUATION.read_text(encoding="utf-8"))
    agreement = json.loads(AGREEMENT.read_text(encoding="utf-8"))
    config = load_config(snapshot.CONFIG_PATH)

    zones = snap["zones"]
    pop = np.array([float(z["population"]) for z in zones])
    att = np.array([float(z["attraction"]) for z in zones])
    lons = [float(z["lon"]) for z in zones]
    lats = [float(z["lat"]) for z in zones]
    out["snapshot"] = {
        "zones": len(zones),
        "population_total": float(pop.sum()),
        "population_max_zone": float(pop.max()),
        "zones_zero_population": int((pop == 0).sum()),
        "attraction_total": float(att.sum()),
        "candidates": len(snap["candidates"]),
        "road_nodes": int(snap["network"]["n_road_nodes"]),
        "links": len(snap["network"]["links"]),
        "zone_extent": {
            "lon": [min(lons), max(lons)],
            "lat": [min(lats), max(lats)],
        },
        "manifest_files": [f["name"] for f in manifest["files"]],
    }

    # Rail: stations and lines.
    lines = rail["lines"]
    stations = rail["stations"]
    by_id = {int(s["id"]): s for s in stations}
    u_lines = [ln for ln in lines if ln["system"] == "U"]
    s_lines = [ln for ln in lines if ln["system"] == "S"]
    u_ids = {int(x) for ln in u_lines for x in ln["stations"]}
    s_ids = {int(x) for ln in s_lines for x in ln["stations"]}
    u_names = {str(by_id[i]["name"]) for i in u_ids}
    out["rail"] = {
        "stations_total": len(stations),
        "u_stations": len(u_ids),
        "u_station_names_distinct": len(u_names),
        "s_stations": len(s_ids),
        "both": len(u_ids & s_ids),
        "u_lines": sorted(str(ln["ref"]) for ln in u_lines),
        "s_lines": sorted(str(ln["ref"]) for ln in s_lines),
        "per_line": {
            str(ln["ref"]): {
                "system": ln["system"],
                "stations": len(ln["stations"]),
                "track_km": sum(float(e["track_m"]) for e in ln["edges"]) / 1000.0,
                "fallback_edges": sum(1 for e in ln["edges"] if e.get("fallback")),
            }
            for ln in lines
        },
    }

    # Snapping: each real U-Bahn station to its candidate.
    cands = {int(c["id"]): c for c in snap["candidates"]}
    u_sorted = sorted(u_ids)
    s_xy = np.asarray(metres([(float(by_id[i]["lon"]), float(by_id[i]["lat"])) for i in u_sorted]))
    c_ids = [int(by_id[i]["candidate_id"]) for i in u_sorted]
    c_xy = np.asarray(metres([(float(cands[c]["lon"]), float(cands[c]["lat"])) for c in c_ids]))
    dist = np.hypot(s_xy[:, 0] - c_xy[:, 0], s_xy[:, 1] - c_xy[:, 1])
    shift = np.array([float(by_id[i]["shift_m"]) for i in u_sorted])
    worst = np.argsort(dist)[::-1][:5]
    shared_cands = {c for c in c_ids if c_ids.count(c) > 1}
    out["snapping"] = {
        "n": int(dist.size),
        "median_m": float(np.median(dist)),
        "p95_m": float(np.percentile(dist, 95)),
        "max_m": float(dist.max()),
        "mean_m": float(dist.mean()),
        "max_abs_diff_vs_shift_m": float(np.abs(dist - shift).max()),
        "worst": [
            {"station": str(by_id[u_sorted[i]]["name"]), "metres": float(dist[i])} for i in worst
        ],
        "candidates_shared_by_several_stations": [
            [str(by_id[u_sorted[j]]["name"]) for j in range(len(c_ids)) if c_ids[j] == c]
            for c in sorted(shared_cands)
        ],
    }

    # Evaluation results from runs/.
    out["evaluation"] = {
        k: evaluation[k] for k in ("baseline", "real", "fast", "budget", "max_lines")
    }
    nets = agreement["networks"]
    out["agreement"] = {
        "networks": len(nets),
        "spearman_rho": agreement["spearman_rho"],
        "threshold_rho": agreement["threshold_rho"],
        "timing_max_ms": agreement["timing_max_ms"],
        "timing_threshold_ms": agreement["timing_threshold_ms"],
        "fast_median_ms_median": float(np.median([n["fast_median_ms"] for n in nets])),
        "fast_median_ms_min": float(min(n["fast_median_ms"] for n in nets)),
        "full_iterations": sorted({int(n["full_iterations"]) for n in nets}),
        "max_abs_fast_minus_full_min": float(
            max(abs(n["fast_fitness_min"] - n["full_fitness_min"]) for n in nets)
        ),
        "random_full_fitness_min": [
            n["full_fitness_min"] for n in nets if str(n["name"]).startswith("random")
        ],
    }

    # Demand and baseline link flows.
    t0 = time.perf_counter()
    study = Study.load(SNAP, RAIL, config)
    load_s = time.perf_counter() - t0
    trips = study.trips
    out["demand"] = {
        "peak_trips_total": float(trips.sum()),
        "trips_per_resident": float(trips.sum() / pop.sum()),
        "study_load_seconds": load_s,
        "real_u_lines_as_candidates": [len(x) for x in study.real_u_lines],
    }
    full = baseline_full(study, config, cache_dir)
    flows = np.asarray(full["link_flows"], dtype=np.float64)
    links = snap["network"]["links"]
    cap = np.array([float(ln[6]) for ln in links])
    cls = [str(ln[5]) for ln in links]
    road = np.array([c != "connector" for c in cls])
    vc = np.where(road, flows / cap, -1.0)
    top = np.argsort(vc)[::-1][:10]
    rows = []
    for i in top:
        ln = links[int(i)]
        path = ln[7]
        mid = path[len(path) // 2]
        name, d = nearest_station_name(float(mid[0]), float(mid[1]), stations)
        rows.append(
            {
                "link": int(i),
                "class": cls[int(i)],
                "lanes": int(ln[4]),
                "length_m": float(ln[2]),
                "capacity_vph": float(cap[int(i)]),
                "flow_vph": float(flows[int(i)]),
                "vc": float(vc[int(i)]),
                "mid_lon": float(mid[0]),
                "mid_lat": float(mid[1]),
                "nearest_station": name,
                "nearest_station_m": d,
            }
        )
    road_vc = vc[road]
    groups = road_groups(links, flows, vc)
    group_rows = []
    for g in groups[:10]:
        best = max(g, key=lambda j: vc[j])
        mid = links[best][7][len(links[best][7]) // 2]
        name, d = nearest_station_name(float(mid[0]), float(mid[1]), stations)
        group_rows.append(
            {
                "links": [int(j) for j in g],
                "class": cls[best],
                "lanes": int(links[best][4]),
                "length_m": float(sum(float(links[j][2]) for j in g)),
                "capacity_vph": float(cap[best]),
                "flow_vph": float(flows[best]),
                "vc": float(vc[best]),
                "mid_lon": float(mid[0]),
                "mid_lat": float(mid[1]),
                "nearest_station": name,
                "nearest_station_m": d,
            }
        )
    out["congestion"] = {
        "top10_roads": group_rows,
        "source": "Evaluator.full([]) baseline (no U-Bahn), link flows in vehicles per hour",
        "seconds": full["seconds"],
        "cached": full["cached"],
        "cache": full["cache"],
        "fitness_min": full["fitness_min"],
        "iterations": full["iterations"],
        "road_gap": full["road_gap"],
        "shares": full["shares"],
        "road_links": int(road.sum()),
        "links_vc_over_1": int((road_vc > 1.0).sum()),
        "links_vc_over_2": int((road_vc > 2.0).sum()),
        "links_unused": int((flows[road] <= 1e-9).sum()),
        "top10_links": rows,
    }
    return out


LINE_COLOURS = {
    "U1": "#3c7233", "U2": "#c4022e", "U3": "#ed6720", "U4": "#00ab85",
    "U5": "#bc7a00", "U6": "#0065ae", "U7": "#3c7233", "U8": "#c4022e",
}


def draw(path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    rail = json.loads(RAIL.read_text(encoding="utf-8"))
    fig, ax = plt.subplots(figsize=(11, 10), dpi=120)
    zones = snap["zones"]
    zxy = np.asarray(metres([(float(z["lon"]), float(z["lat"])) for z in zones])) / 1000.0
    pop = np.array([float(z["population"]) for z in zones])
    ax.scatter(zxy[:, 0], zxy[:, 1], s=pop / pop.max() * 60, c="#bbbbbb", alpha=0.6,
               linewidths=0, zorder=1, label="zone (size = population)")
    for line in rail["lines"]:
        u = line["system"] == "U"
        colour = LINE_COLOURS.get(line["ref"], "#333333") if u else "#2e9e3b"
        for k, e in enumerate(line["edges"]):
            xy = np.asarray(metres([(float(p[0]), float(p[1])) for p in e["path"]])) / 1000.0
            ax.plot(xy[:, 0], xy[:, 1], color=colour, lw=2.2 if u else 1.4,
                    ls="--" if line["ref"] in ("U7", "U8") else "-",
                    alpha=0.95 if u else 0.6, zorder=3 if u else 2,
                    label=line["ref"] if k == 0 and u else None)
    s_label = "S-Bahn (all S lines)"
    ax.plot([], [], color="#2e9e3b", lw=1.4, alpha=0.6, label=s_label)
    st = rail["stations"]
    sxy = np.asarray(metres([(float(s["lon"]), float(s["lat"])) for s in st])) / 1000.0
    is_u = np.array([any(str(x).startswith("U") for x in s["lines"]) for s in st])
    ax.scatter(sxy[~is_u, 0], sxy[~is_u, 1], s=10, c="white", edgecolors="#2e9e3b",
               linewidths=0.8, zorder=4)
    ax.scatter(sxy[is_u, 0], sxy[is_u, 1], s=12, c="white", edgecolors="black",
               linewidths=0.8, zorder=5)
    ax.set_aspect("equal")
    ax.set_xlabel("EPSG:25832 x (km)")
    ax.set_ylabel("EPSG:25832 y (km)")
    ax.set_title("Munich real rail network in rail.json (U-Bahn U7/U8 dashed)")
    ax.legend(loc="lower left", fontsize=8, ncol=2, framealpha=0.9)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-tests", action="store_true")
    parser.add_argument("--map-only", action="store_true", help="only redraw the PNG")
    parser.add_argument("--cache-dir", type=Path, default=CACHE_DIR)
    args = parser.parse_args()
    if args.map_only:
        draw(OUT_PNG)
        print(f"wrote {OUT_PNG}")
        return 0
    numbers = compute(run_pytest=not args.no_tests, cache_dir=args.cache_dir)
    OUT_JSON.write_text(json.dumps(numbers, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    draw(OUT_PNG)
    print(json.dumps(numbers, indent=1, sort_keys=True))
    print(f"wrote {OUT_JSON} and {OUT_PNG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
