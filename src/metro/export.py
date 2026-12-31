"""`metro export`: write the website data files from a run (design section 9, requirement 7.5).

Five files go to the output folder, each matching its JSON Schema in `web/schemas/`:

- `summary.json`: run identity, headline and comparison figures from `comparison.json`. When
  comparison.json is missing, made for other hashes, or made for another champion, `headline` and
  `comparison` are null and `notes` says why. Nothing is filled in by hand.
- `networks.json`: baseline (S-Bahn only), real U-Bahn and champion, with full-evaluation metrics
  and per-station population within 750 m (residents of zones whose centroid is within 750 m).
- `timeline.json`: at most 60 champions, evenly thinned, first and last always kept.
- `city.geojson`: simplified water and main roads (motorway, trunk, primary) from
  `data/<city>/layers.geojson`. The snapshot has no park layer; `missing_layers` says so.
- `traffic.json`: volume/capacity per road segment for each network.

Congestion needs link flows, which only a full evaluation gives and no result file stores. The
export runs the full evaluations it lacks in parallel processes and caches the flows and
summaries in `run_dir/full_results.npz`, keyed per network by the config and snapshot hashes and
the network's lines, so a later export only evaluates a new champion. All per-network metrics come
from these full evaluations. Figures in comparison.json and the evaluation report are checked
against them, and a difference is reported in `notes`.

With `--seeds runs/<city>/seeds.json` (written by `python -m metro.seeds`), summary.json also gets
`seeds`: the spread of the full evaluation over all seeds of the city, shown beside the champion
(requirement 11.5). The exported run must be the published seed of that file.

Each city's files go to `web/public/data/<city>/`. When the export folder is named after the
city, `metro export` also rewrites `cities.json` in its parent folder: every city in
config/cities/ that has a summary.json there, with its display name and folder. The site reads
that index first and then only the chosen city's files.

`validate_dir` checks every file against its schema, sizes (each file and the first view, which is
every file except traffic.json, at most 5 MB) and that `sample` is false, and the city index in
the parent folder when there is one. It needs `jsonschema`, a development dependency.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np
import shapely
from shapely.geometry import LineString, MultiLineString, Polygon, shape
from shapely.geometry.polygon import orient
from shapely.ops import linemerge

from metro.city import (
    DEFAULT_CITY,
    City,
    CityError,
    add_city_argument,
    available_cities,
    load_city,
)
from metro.evaluate import Evaluator, FloatArray, Study, _running_orders
from metro.evolve import CHAMPION_DIR, HISTORY_FILE, STATE_FILE
from metro.roads import CONNECTOR_CLASS
from metro.snapshot import DEFAULT_CRS, load_config, metres, snapshot_crs

SCHEMA_VERSION = 1
ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "web" / "schemas"
FILES: tuple[str, ...] = (
    "summary.json",
    "networks.json",
    "timeline.json",
    "city.geojson",
    "traffic.json",
)
FIRST_VIEW: tuple[str, ...] = ("summary.json", "networks.json", "timeline.json", "city.geojson")
MAX_FILE_BYTES = 5_000_000
MAX_FIRST_VIEW_BYTES = 5_000_000
MAX_FRAMES = 60
MAX_HISTORY_POINTS = 500
MAX_LINES = 8
STATION_RADIUS_M = 750
CONGESTED_ABOVE = 1
SIMPLIFY_DEG = 5e-5  # about 4 to 5 m at German latitudes
MIN_WATER_DEG2 = 1e-7  # about 750 m^2; smaller ponds are dropped
ROAD_CLASSES: tuple[str, ...] = ("motorway", "trunk", "primary")
FULL_RESULTS = "full_results.npz"
COMPARISON = "comparison.json"
CITY_INDEX = "cities.json"
OVERLAP_KEYS = ("real_stations_matched", "evolved_stations_matched", "evolved_track_near_real")
NETWORKS: tuple[str, ...] = ("baseline", "real", "champion")
MATCH_TOL = 1e-6  # minutes; larger differences from comparison.json are reported

Lines = Sequence[Sequence[int]]
JSON = dict[str, Any]


class ExportError(RuntimeError):
    """The run cannot be exported as it is."""


@dataclass(frozen=True)
class FullResult:
    """Summary and link flows (vehicles per hour, one per snapshot link) of a full evaluation."""

    summary: JSON  # fitness_min, mean_time_min, shares, iterations, road_gap, seconds
    flows: FloatArray


FullRunner = Callable[[Mapping[str, list[list[int]]]], dict[str, FullResult]]


@dataclass(frozen=True)
class ExportInputs:
    """The data the export reads besides the run directory."""

    snapshot: JSON  # snapshot.json: candidates, zones, network.links
    rail: JSON  # rail.json
    layers: JSON  # layers.geojson
    real_lines: list[list[int]]  # real U-Bahn lines as candidate ids
    cost: Callable[[Lines], float]  # U-Bahn build cost
    config_hash: str
    snapshot_hash: str
    city: str = DEFAULT_CITY  # city name, as in config/cities/<city>.yaml


# ---------------------------------------------------------------------------
# small helpers


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _r(value: float, digits: int = 4) -> float:
    return round(float(value), digits)


def _pt(lon: float, lat: float) -> list[float]:
    return [round(float(lon), 5), round(float(lat), 5)]


def _coords(points: Any) -> list[list[float]]:
    """Rounded [lon, lat] points without consecutive duplicates."""
    out: list[list[float]] = []
    for p in points:
        q = _pt(p[0], p[1])
        if not out or out[-1] != q:
            out.append(q)
    return out


def _natural(ref: str) -> tuple[str, int, str]:
    m = re.match(r"^([A-Za-z]*)(\d*)(.*)$", ref)
    assert m is not None
    return m.group(1), int(m.group(2) or 0), m.group(3)


def thin_indices(n: int, k: int = MAX_FRAMES) -> list[int]:
    """At most k evenly spaced indices into n items, always the first and the last."""
    if n <= 0:
        return []
    if n <= k:
        return list(range(n))
    if k == 1:
        return [n - 1]
    return sorted({round(i * (n - 1) / (k - 1)) for i in range(k)})


def population_within(
    points_lonlat: Sequence[Sequence[float]],
    zone_xy: FloatArray,
    zone_pop: FloatArray,
    radius_m: float = STATION_RADIUS_M,
    crs: str = DEFAULT_CRS,
) -> list[int]:
    """Residents of zones whose centroid is within radius_m of each point, rounded."""
    if not points_lonlat:
        return []
    xy = np.asarray(metres([(float(p[0]), float(p[1])) for p in points_lonlat], crs))
    out: list[int] = []
    for i in range(0, xy.shape[0], 1024):
        d = xy[i : i + 1024, None, :] - zone_xy[None, :, :]
        near = np.hypot(d[..., 0], d[..., 1]) <= radius_m
        out.extend(int(round(float(v))) for v in (near * zone_pop[None, :]).sum(axis=1))
    return out


def _paths(lines: Sequence[LineString]) -> list[list[list[float]]]:
    """Merged, simplified and rounded polylines."""
    if not lines:
        return []
    merged = linemerge(MultiLineString(list(lines)))
    parts = getattr(merged, "geoms", [merged])
    out = []
    for part in parts:
        c = _coords(part.simplify(SIMPLIFY_DEG).coords)
        if len(c) >= 2:
            out.append(c)
    return out


# ---------------------------------------------------------------------------
# full evaluations and their cache


def network_key(lines: Lines, config_hash: str, snapshot_hash: str) -> str:
    doc = {
        "config_hash": config_hash,
        "snapshot_hash": snapshot_hash,
        "lines": [[int(c) for c in line] for line in lines],
    }
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()


def _load_cache(path: Path) -> dict[str, tuple[str, FullResult]]:
    if not path.exists():
        return {}
    with np.load(path, allow_pickle=False) as npz:
        meta = json.loads(str(npz["meta"]))
        return {
            name: (
                entry["key"],
                FullResult(entry["summary"], np.asarray(npz[f"flows_{name}"], dtype=np.float64)),
            )
            for name, entry in meta["networks"].items()
        }


def _save_cache(path: Path, entries: Mapping[str, tuple[str, FullResult]]) -> None:
    meta = {
        "schema_version": SCHEMA_VERSION,
        "networks": {n: {"key": k, "summary": r.summary} for n, (k, r) in entries.items()},
    }
    arrays: dict[str, Any] = {f"flows_{n}": r.flows for n, (_, r) in entries.items()}
    arrays["meta"] = np.asarray(json.dumps(meta, sort_keys=True))
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            np.savez_compressed(f, **arrays)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def cached_summaries(
    run_dir: Path, nets: Mapping[str, Lines], config_hash: str, snapshot_hash: str
) -> dict[str, JSON]:
    """Full-evaluation summaries from run_dir/full_results.npz for the networks whose entry has
    the same key (config hash, snapshot hash and lines). Networks without one are left out."""
    cache = _load_cache(run_dir / FULL_RESULTS)
    out: dict[str, JSON] = {}
    for name, lines in nets.items():
        entry = cache.get(name)
        if entry is not None and entry[0] == network_key(lines, config_hash, snapshot_hash):
            out[name] = dict(entry[1].summary)
    return out


def full_results(
    run_dir: Path,
    nets: Mapping[str, list[list[int]]],
    config_hash: str,
    snapshot_hash: str,
    runner: FullRunner,
) -> tuple[dict[str, FullResult], list[str]]:
    """Full results of each network from the cache, running the missing ones with runner.

    Returns the results and the names that were evaluated now.
    """
    path = run_dir / FULL_RESULTS
    cache = _load_cache(path)
    keys = {n: network_key(lines, config_hash, snapshot_hash) for n, lines in nets.items()}
    missing = [n for n in nets if n not in cache or cache[n][0] != keys[n]]
    if missing:
        fresh = runner({n: nets[n] for n in missing})
        for n in missing:
            cache[n] = (keys[n], fresh[n])
        _save_cache(path, {n: cache[n] for n in nets})
    return {n: cache[n][1] for n in nets}, missing


def _full_job(
    snap: str, rail: str, config: dict[str, Any], lines: list[list[int]]
) -> tuple[JSON, FloatArray]:
    start = time.perf_counter()
    ev = Evaluator(Study.load(Path(snap), Path(rail), config), config)
    result = ev.full(lines)
    assert result.link_flows is not None
    summary = {
        "fitness_min": result.fitness,
        "mean_time_min": result.mean_time_min,
        "shares": result.shares,
        "iterations": result.iterations,
        "road_gap": result.road_gap,
        "seconds": round(time.perf_counter() - start, 1),
    }
    return summary, np.asarray(result.link_flows, dtype=np.float64)


def process_runner(city: City, config: Mapping[str, Any], workers: int) -> FullRunner:
    """Full evaluations in spawned processes with one BLAS thread each."""

    def run(nets: Mapping[str, list[list[int]]]) -> dict[str, FullResult]:
        for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            os.environ[var] = "1"
        snap = str(city.snapshot_path)
        rail = str(city.rail_path)
        with ProcessPoolExecutor(
            max_workers=max(1, min(workers, len(nets))), mp_context=get_context("spawn")
        ) as pool:
            futures = {
                n: pool.submit(_full_job, snap, rail, dict(config), lines)
                for n, lines in nets.items()
            }
            return {n: FullResult(*f.result()) for n, f in futures.items()}

    return run


# ---------------------------------------------------------------------------
# builders


def _links(inputs: ExportInputs) -> list[list[Any]]:
    links: list[list[Any]] = inputs.snapshot["network"]["links"]
    return links


def congested_km(links: Sequence[Sequence[Any]], flows: FloatArray) -> float:
    """Length of directed road links, without zone connectors, with volume/capacity above 1."""
    total = 0.0
    for link, v in zip(links, flows, strict=True):
        if link[5] != CONNECTOR_CLASS and float(v) / float(link[6]) > CONGESTED_ABOVE:
            total += float(link[2])
    return total / 1000.0


def _metrics(
    result: FullResult, links: Sequence[Sequence[Any]], cost: float, n_lines: int, n_stations: int
) -> JSON:
    s = result.summary
    return {
        "perceived_time_min": _r(s["fitness_min"]),
        "mean_trip_time_min": _r(s["mean_time_min"]),
        "rail_share": _r(s["shares"]["rail"]),
        "mode_shares": {m: _r(s["shares"][m]) for m in ("walk", "cycle", "car", "rail")},
        "congested_road_km": _r(congested_km(links, result.flows), 2),
        "cost": _r(cost),
        "lines": n_lines,
        "stations": n_stations,
    }


class _Pop:
    def __init__(self, inputs: ExportInputs) -> None:
        zones = inputs.snapshot["zones"]
        self.crs = snapshot_crs(inputs.snapshot)
        self.xy = np.asarray(metres([(float(z["lon"]), float(z["lat"])) for z in zones], self.crs))
        self.pop = np.asarray([float(z["population"]) for z in zones], dtype=np.float64)

    def __call__(self, points: Sequence[Sequence[float]]) -> list[int]:
        return population_within(
            points, self.xy.reshape(-1, 2), self.pop, STATION_RADIUS_M, self.crs
        )


def _candidates(inputs: ExportInputs) -> dict[int, list[float]]:
    return {int(c["id"]): _pt(c["lon"], c["lat"]) for c in inputs.snapshot["candidates"]}


def evolved_network(
    lines: Lines, cand: Mapping[int, list[float]], pop: Callable[[Sequence[Sequence[float]]], Any]
) -> tuple[list[JSON], list[JSON]]:
    """Lines and stations of an evolved network; stations are candidates, each once."""
    order: list[int] = []
    pos: dict[int, int] = {}
    served: dict[int, list[int]] = {}
    out_lines: list[JSON] = []
    for i, line in enumerate(lines):
        idx: list[int] = []
        for c in line:
            c = int(c)
            if c not in pos:
                pos[c] = len(order)
                order.append(c)
            if i not in served.setdefault(c, []):
                served[c].append(i)
            idx.append(pos[c])
        out_lines.append(
            {
                "index": i,
                "name": f"Line {i + 1}",
                "stations": idx,
                "paths": [_coords([cand[int(c)] for c in line])],
            }
        )
    people = pop([cand[c] for c in order])
    stations = [
        {
            "id": c,
            "name": None,
            "lon": cand[c][0],
            "lat": cand[c][1],
            "lines": served[c],
            "population_750m": people[k],
        }
        for k, c in enumerate(order)
    ]
    return out_lines, stations


def rail_network(
    rail: JSON,
    system: str,
    pop: Callable[[Sequence[Sequence[float]]], Any],
    crs: str = DEFAULT_CRS,
) -> tuple[list[JSON], list[JSON]]:
    """Lines (running order, edge geometry) and stations of one system of rail.json."""
    st = {int(s["id"]): s for s in rail["stations"]}
    xy = dict(
        zip(
            st,
            metres([(float(s["lon"]), float(s["lat"])) for s in st.values()], crs),
            strict=True,
        )
    )
    lines = sorted(
        (x for x in rail["lines"] if x["system"] == system), key=lambda x: _natural(str(x["ref"]))
    )
    order: list[int] = []
    pos: dict[int, int] = {}
    served: dict[int, list[int]] = {}
    out_lines: list[JSON] = []
    for i, line in enumerate(lines):
        services = _running_orders(
            str(line["ref"]), [int(s) for s in line["stations"]], xy, line["edges"], crs
        )
        # A branched or ring line lists each station once, in the order of its services.
        ids = list(dict.fromkeys(sid for order, _ in services for sid in order))
        idx: list[int] = []
        for sid in ids:
            if sid not in pos:
                pos[sid] = len(order)
                order.append(sid)
            if i not in served.setdefault(sid, []):
                served[sid].append(i)
            idx.append(pos[sid])
        edges = [LineString(e["path"]) for e in line["edges"] if len(e["path"]) >= 2]
        out_lines.append(
            {"index": i, "name": str(line["ref"]), "stations": idx, "paths": _paths(edges)}
        )
    people = pop([(float(st[s]["lon"]), float(st[s]["lat"])) for s in order])
    stations = [
        {
            "id": sid,
            "name": str(st[sid].get("name") or "") or None,
            "lon": _pt(st[sid]["lon"], st[sid]["lat"])[0],
            "lat": _pt(st[sid]["lon"], st[sid]["lat"])[1],
            "lines": served[sid],
            "population_750m": people[k],
        }
        for k, sid in enumerate(order)
    ]
    return out_lines, stations


def build_city(layers: JSON) -> JSON:
    """Water as one MultiPolygon, main roads as one MultiLineString per class."""
    features: list[JSON] = []
    water = [
        shapely.make_valid(shape(f["geometry"]))
        for f in layers["features"]
        if f["properties"].get("layer") == "water"
    ]
    polys: list[list[list[list[float]]]] = []
    if water:
        merged = shapely.union_all(water).simplify(SIMPLIFY_DEG, preserve_topology=True)
        for part in getattr(merged, "geoms", [merged]):
            if not isinstance(part, Polygon) or part.area < MIN_WATER_DEG2:
                continue
            part = orient(part, 1.0)
            rings = [_coords(part.exterior.coords)] + [_coords(r.coords) for r in part.interiors]
            rings = [r for r in rings if len(r) >= 4]
            if rings and len(_coords(part.exterior.coords)) >= 4:
                polys.append(rings)
    if polys:
        features.append(
            {
                "type": "Feature",
                "properties": {"layer": "water"},
                "geometry": {"type": "MultiPolygon", "coordinates": polys},
            }
        )
    for cls in ROAD_CLASSES:
        roads = [
            shape(f["geometry"])
            for f in layers["features"]
            if f["properties"].get("layer") == "major_road"
            and f["properties"].get("road_class") == cls
        ]
        paths = _paths([r for r in roads if isinstance(r, LineString)])
        if paths:
            features.append(
                {
                    "type": "Feature",
                    "properties": {"layer": "road", "class": cls},
                    "geometry": {"type": "MultiLineString", "coordinates": paths},
                }
            )
    present = {f["properties"]["layer"] for f in features}
    xs = [p[0] for f in features for p in _all_points(f["geometry"]["coordinates"])]
    ys = [p[1] for f in features for p in _all_points(f["geometry"]["coordinates"])]
    bbox = [min(xs), min(ys), max(xs), max(ys)] if xs else [0.0, 0.0, 0.0, 0.0]
    return {
        "type": "FeatureCollection",
        "schema_version": SCHEMA_VERSION,
        "sample": False,
        "bbox": bbox,
        "missing_layers": [x for x in ("water", "park", "road") if x not in present],
        "features": features,
    }


def _all_points(coords: Any) -> list[list[float]]:
    if coords and isinstance(coords[0], (int, float)):
        return [coords]
    return [p for c in coords for p in _all_points(c)]


def build_traffic(links: Sequence[Sequence[Any]], flows: Mapping[str, FloatArray | None]) -> JSON:
    """Road segments (both directions merged) and their volume/capacity per network."""
    groups: dict[tuple[int, int], list[int]] = {}
    for i, link in enumerate(links):
        if link[5] == CONNECTOR_CLASS:
            continue
        a, b = int(link[0]), int(link[1])
        groups.setdefault((min(a, b), max(a, b)), []).append(i)
    roads: list[JSON] = []
    members: list[list[int]] = []
    for idx in groups.values():
        first = links[idx[0]]
        path = _coords(LineString(first[7]).simplify(SIMPLIFY_DEG).coords)
        if len(path) < 2:
            path = _coords(first[7])
        if len(path) < 2:
            continue
        roads.append({"class": str(first[5]), "path": path})
        members.append(idx)
    cap = np.asarray([float(link[6]) for link in links], dtype=np.float64)
    nets: dict[str, JSON | None] = {}
    for name in NETWORKS:
        v = flows.get(name)
        if v is None:
            nets[name] = None
            continue
        vc = np.asarray(v, dtype=np.float64) / cap
        nets[name] = {"vc": [round(float(vc[idx].max()), 2) for idx in members]}
    return {
        "schema_version": SCHEMA_VERSION,
        "sample": False,
        "congested_above": CONGESTED_ABOVE,
        "roads": roads,
        "networks": nets,
    }


def build_timeline(
    champions: Sequence[JSON],
    history: Sequence[JSON],
    generations: int,
    cand: Mapping[int, list[float]],
    pop: Callable[[Sequence[Sequence[float]]], Any],
    cost: Callable[[Lines], float],
) -> JSON:
    picked = [champions[i] for i in thin_indices(len(champions), MAX_FRAMES)]
    frames: list[JSON] = [
        {
            "generation": int(c["generation"]),
            "fitness_min": _r(c["fitness"]),
            "cost": _r(cost(c["lines"])),
            "lines": [[int(x) for x in line] for line in c["lines"]],
        }
        for c in picked
    ]
    ids = sorted({int(x) for c in picked for line in c["lines"] for x in line})
    people = pop([cand[i] for i in ids])
    stops = {str(i): [cand[i][0], cand[i][1], people[k]] for k, i in enumerate(ids)}
    hist = [history[i] for i in thin_indices(len(history), MAX_HISTORY_POINTS)]
    return {
        "schema_version": SCHEMA_VERSION,
        "sample": False,
        "generations": generations,
        "champions_total": len(champions),
        "stops": stops,
        "frames": frames,
        "history": {
            "generation": [int(h["generation"]) for h in hist],
            "champion_fitness": [_r(h["champion_fitness"]) for h in hist],
            "median_fitness": [_r(h["median_fitness"]) for h in hist],
        },
    }


def _comparison(
    comp: JSON | None, champion: JSON, hashes: Mapping[str, str], notes: list[str]
) -> tuple[JSON | None, JSON | None]:
    """(headline, comparison) from comparison.json, or (None, None) with a note."""
    if comp is None:
        notes.append(
            "comparison.json not found in the run folder: headline and comparison are null "
            "(run metro compare)"
        )
        return None, None
    for key, value in hashes.items():
        if comp.get(key) != value:
            notes.append(f"comparison.json has another {key}: headline and comparison are null")
            return None, None
    if comp["champion"]["hash"] != champion["hash"]:
        notes.append(
            f"comparison.json is for the champion of generation {comp['champion']['generation']}, "
            f"not the current one of generation {champion['generation']}: headline and "
            "comparison are null (run metro compare)"
        )
        return None, None
    notes.extend(f"comparison.json: {w}" for w in comp.get("warnings", []))
    ch = comp["chance"]
    sens = comp["sensitivity"]
    keys = ("real_stations_matched", "evolved_stations_matched", "evolved_track_near_real")
    out = {
        "champion_generation": int(comp["champion"]["generation"]),
        "champion_hash": comp["champion"]["hash"],
        "champion_wins_full": bool(comp["champion_wins_full"]),
        "budget": _r(comp["budget"]),
        "max_lines": int(comp["max_lines"]),
        "station_radius_m": float(comp["method"]["station_radius_m"]),
        "track_radius_m": float(comp["method"]["track_radius_m"]),
        "overlap": {k: _r(comp["overlap"][k]) for k in keys},
        "chance": {
            "networks": int(ch["networks"]),
            "seed": int(ch["seed"]),
            **{k: {q: _r(ch[k][q]) for q in ("median", "p5", "p95")} for k in keys},
        },
        "sensitivity": {
            "champion_win_share": _r(sens["champion_win_share"]),
            "ranking_changes": int(sens["ranking_changes"]),
            "cases": [
                {
                    "case": str(c["case"]),
                    "factor": float(c["factor"]),
                    "champion_wins": bool(c["champion_wins"]),
                }
                for c in sens["cases"]
            ],
        },
    }
    h = comp["headline"]
    head = {
        "text": str(h["text"]),
        "rediscovered": bool(h["rediscovered"]),
        "beat": bool(h["beat"]),
    }
    return head, out


def _seeds(doc: JSON, seed: int, champion: JSON, hashes: Mapping[str, str]) -> JSON:
    """The spread over seeds for summary.json. Raises ExportError when it does not fit the run."""
    for key, value in hashes.items():
        if doc.get(key) != value:
            raise ExportError(f"the seeds file has another {key}; run metro.seeds again")
    if int(doc["published_seed"]) != seed:
        raise ExportError(
            f"the seeds file publishes seed {doc['published_seed']}, this run is seed {seed}"
        )
    mine = [e for e in doc["seeds"] if int(e["seed"]) == seed]
    if len(mine) != 1 or mine[0]["champion_hash"] != champion["hash"]:
        raise ExportError("the seeds file is for another champion of this run; run metro.seeds")
    return {
        "metric": str(doc["metric"]),
        "published_seed": seed,
        "fitness_min": {q: _r(float(doc["fitness_min"][q])) for q in ("min", "median", "max")},
        "seeds": [
            {
                "seed": int(e["seed"]),
                "run": str(e["run"]),
                "generation": int(e["generation"]),
                "champion_generation": int(e["champion_generation"]),
                "fitness_min": _r(float(e["fitness_min"])),
                "champion_wins_full": bool(e["champion_wins_full"]),
                "overlap": {k: _r(float(e["overlap"][k])) for k in OVERLAP_KEYS},
            }
            for e in doc["seeds"]
        ],
    }


def _check_against(
    label: str, figures: Mapping[str, Any], full: Mapping[str, FullResult], notes: list[str]
) -> None:
    for name, fig in figures.items():
        if name not in full or not isinstance(fig, Mapping) or "fitness_min" not in fig:
            continue
        mine = float(full[name].summary["fitness_min"])
        theirs = float(fig["fitness_min"])
        if abs(mine - theirs) > MATCH_TOL:
            notes.append(
                f"{label} gives {name} perceived time {theirs:.4f} min, the export's full "
                f"evaluation {mine:.4f} min; the site shows the export's"
            )


def _run_id(run_dir: Path) -> str:
    parts = run_dir.resolve().parts
    return "/".join(parts[-2:])


def build_files(
    run_dir: Path,
    inputs: ExportInputs,
    runner: FullRunner,
    *,
    evaluation_report: JSON | None = None,
    evaluation_label: str = "runs/evaluation.json",
    generated_at: str | None = None,
    seeds: JSON | None = None,
) -> tuple[dict[str, JSON], list[str]]:
    """The five documents, and the names of networks evaluated now. Raises ExportError."""
    state_path = run_dir / STATE_FILE
    if not state_path.exists():
        raise ExportError(f"no {STATE_FILE} in {run_dir}")
    state: JSON = _read_json(state_path)
    hashes = {"config_hash": inputs.config_hash, "snapshot_hash": inputs.snapshot_hash}
    for key, value in hashes.items():
        if state.get(key) != value:
            raise ExportError(
                f"the run's {key} differs from the current files; a replaced run is not exported"
            )
    generation = int(state["generation"])
    champions: list[JSON] = [
        c
        for c in (_read_json(p) for p in sorted((run_dir / CHAMPION_DIR).glob("gen-*.json")))
        if int(c["generation"]) <= generation
    ]
    if not champions:
        raise ExportError(f"no champion in {run_dir / CHAMPION_DIR}")
    champions.sort(key=lambda c: int(c["generation"]))
    champion = champions[-1]
    history: list[JSON] = []
    hist_path = run_dir / HISTORY_FILE
    if hist_path.exists():
        for line in hist_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                h = json.loads(line)
                if int(h["generation"]) <= generation:
                    history.append(h)
    comp_path = run_dir / COMPARISON
    comp: JSON | None = _read_json(comp_path) if comp_path.exists() else None

    notes: list[str] = []
    if "park" not in {f["properties"].get("layer") for f in inputs.layers["features"]}:
        notes.append("the snapshot has no park layer, so the base map shows none")
    head, comparison = _comparison(comp, champion, hashes, notes)

    champ_lines = [[int(c) for c in line] for line in champion["lines"]]
    nets = {"baseline": [], "real": inputs.real_lines, "champion": champ_lines}
    full, evaluated = full_results(run_dir, nets, inputs.config_hash, inputs.snapshot_hash, runner)
    if comparison is not None and comp is not None:
        _check_against("comparison.json", comp.get("full", {}), full, notes)
    if evaluation_report is not None:
        _check_against(
            evaluation_label,
            {k: evaluation_report.get(k) for k in ("baseline", "real")},
            full,
            notes,
        )

    links = _links(inputs)
    pop = _Pop(inputs)
    cand = _candidates(inputs)
    budget = inputs.cost(inputs.real_lines)
    s_lines, s_stations = rail_network(inputs.rail, "S", pop, pop.crs)
    u_lines, u_stations = rail_network(inputs.rail, "U", pop, pop.crs)
    c_lines, c_stations = evolved_network(champ_lines, cand, pop)
    networks = {
        "schema_version": SCHEMA_VERSION,
        "sample": False,
        "station_radius_m": STATION_RADIUS_M,
        "budget": _r(budget),
        "sbahn": {
            "lines": [{"name": x["name"], "paths": x["paths"]} for x in s_lines],
            "stations": [
                {
                    "name": s["name"] or "",
                    "lon": s["lon"],
                    "lat": s["lat"],
                    "lines": [s_lines[i]["name"] for i in s["lines"]],
                    "population_750m": s["population_750m"],
                }
                for s in s_stations
            ],
        },
        "networks": {
            "baseline": {
                "generation": None,
                "metrics": _metrics(full["baseline"], links, 0.0, 0, 0),
                "lines": [],
                "stations": [],
            },
            "real": {
                "generation": None,
                "metrics": _metrics(full["real"], links, budget, len(u_lines), len(u_stations)),
                "lines": u_lines,
                "stations": u_stations,
            },
            "champion": {
                "generation": int(champion["generation"]),
                "metrics": _metrics(
                    full["champion"],
                    links,
                    inputs.cost(champ_lines),
                    len(c_lines),
                    len(c_stations),
                ),
                "lines": c_lines,
                "stations": c_stations,
            },
        },
    }
    summary = {
        "schema_version": SCHEMA_VERSION,
        "sample": False,
        "generated_at": generated_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "city": inputs.city,
        "run": {
            "id": _run_id(run_dir),
            "seed": int(state["seed"]),
            "generation": generation,
            "champion_generation": int(champion["generation"]),
            "finished": bool(state.get("finished", False)),
            **hashes,
        },
        "headline": head,
        "comparison": comparison,
        "notes": notes,
    }
    if seeds is not None:
        summary["seeds"] = _seeds(seeds, int(state["seed"]), champion, hashes)
    docs = {
        "summary.json": summary,
        "networks.json": networks,
        "timeline.json": build_timeline(champions, history, generation, cand, pop, inputs.cost),
        "city.geojson": build_city(inputs.layers),
        "traffic.json": build_traffic(links, {n: full[n].flows for n in NETWORKS}),
    }
    return docs, evaluated


def write_files(out_dir: Path, docs: Mapping[str, JSON]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, doc in docs.items():
        text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        (out_dir / name).write_text(text + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# city index


def build_index(data_root: Path, root: Path = ROOT) -> JSON:
    """cities.json for data_root: the cities of config/cities/ with a summary.json there."""
    cities = []
    for name in available_cities(root):
        if (data_root / name / "summary.json").is_file():
            cities.append({"id": name, "name": load_city(name, root).display_name, "path": name})
    ids = [c["id"] for c in cities]
    default = DEFAULT_CITY if DEFAULT_CITY in ids or not ids else ids[0]
    return {"schema_version": SCHEMA_VERSION, "default": default, "cities": cities}


def write_index(data_root: Path, root: Path = ROOT) -> JSON:
    doc = build_index(data_root, root)
    text = json.dumps(doc, indent=2, ensure_ascii=False)
    (data_root / CITY_INDEX).write_text(text + "\n", encoding="utf-8")
    return doc


def validate_index(data_root: Path, schema_dir: Path = SCHEMA_DIR) -> list[str]:
    """Problems with data_root/cities.json: schema, unique ids, default, and each city's folder."""
    from jsonschema import Draft202012Validator

    try:
        doc = json.loads((data_root / CITY_INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return [f"{CITY_INDEX}: not readable JSON ({exc})"]
    schema = json.loads((schema_dir / "cities.schema.json").read_text(encoding="utf-8"))
    errors = sorted(Draft202012Validator(schema).iter_errors(doc), key=lambda e: e.path)
    if errors:
        return [
            f"{CITY_INDEX}: {'/'.join(str(p) for p in e.absolute_path) or '(root)'}: "
            f"{e.message[:200]}"
            for e in errors[:5]
        ]
    problems: list[str] = []
    ids = [c["id"] for c in doc["cities"]]
    if len(set(ids)) != len(ids):
        problems.append(f"{CITY_INDEX}: a city is listed twice")
    if doc["default"] not in ids:
        problems.append(f"{CITY_INDEX}: default {doc['default']!r} is not listed")
    for c in doc["cities"]:
        summary = data_root / c["path"] / "summary.json"
        if not summary.is_file():
            problems.append(f"{CITY_INDEX}: {c['id']}: {c['path']}/summary.json missing")
            continue
        try:
            city = json.loads(summary.read_text(encoding="utf-8")).get("city")
        except (ValueError, UnicodeDecodeError, AttributeError):
            continue  # reported by validate_dir of that folder
        if city != c["id"]:
            problems.append(f"{CITY_INDEX}: {c['id']}: summary.json is for {city!r}")
    return problems


# ---------------------------------------------------------------------------
# validation


def validate_dir(
    path: Path,
    schema_dir: Path = SCHEMA_DIR,
    *,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_first_view_bytes: int = MAX_FIRST_VIEW_BYTES,
    require_real: bool = True,
) -> list[str]:
    """Problems with the data files in path; an empty list when they are all fine.

    Checks each file against its schema, the size of each file and of the first view, that
    `sample` is false (with require_real), and cross-references the schemas cannot express.
    """
    from jsonschema import Draft202012Validator

    problems: list[str] = []
    docs: dict[str, Any] = {}
    first_view = 0
    for name in FILES:
        file = path / name
        if not file.exists():
            problems.append(f"{name}: missing")
            continue
        size = file.stat().st_size
        if size > max_file_bytes:
            problems.append(f"{name}: {size} bytes, above the limit of {max_file_bytes}")
        if name in FIRST_VIEW:
            first_view += size
        try:
            doc = json.loads(file.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            problems.append(f"{name}: not valid JSON ({exc})")
            continue
        docs[name] = doc
        schema_file = schema_dir / (name.rsplit(".", 1)[0] + ".schema.json")
        schema = json.loads(schema_file.read_text(encoding="utf-8"))
        errors = sorted(Draft202012Validator(schema).iter_errors(doc), key=lambda e: e.path)
        for err in errors[:5]:
            where = "/".join(str(p) for p in err.absolute_path) or "(root)"
            problems.append(f"{name}: {where}: {err.message[:200]}")
        if len(errors) > 5:
            problems.append(f"{name}: {len(errors) - 5} more schema errors")
        if require_real and isinstance(doc, dict) and doc.get("sample") is not False:
            problems.append(f"{name}: sample is not false")
    if first_view > max_first_view_bytes:
        problems.append(
            f"first view ({', '.join(FIRST_VIEW)}): {first_view} bytes, "
            f"above the limit of {max_first_view_bytes}"
        )
    if not problems:
        problems.extend(_cross_checks(docs))
    if (path.parent / CITY_INDEX).exists():
        problems.extend(validate_index(path.parent, schema_dir))
    return problems


def _cross_checks(docs: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    traffic = docs.get("traffic.json")
    if traffic is not None:
        n = len(traffic["roads"])
        for name, load in traffic["networks"].items():
            if load is not None and len(load["vc"]) != n:
                problems.append(f"traffic.json: {name} has {len(load['vc'])} values, {n} roads")
    networks = docs.get("networks.json")
    if networks is not None:
        for name, net in networks["networks"].items():
            k = len(net["stations"])
            for line in net["lines"]:
                if any(i >= k for i in line["stations"]):
                    problems.append(f"networks.json: {name} line {line['index']}: bad station")
            for st in net["stations"]:
                if any(i >= len(net["lines"]) for i in st["lines"]):
                    problems.append(f"networks.json: {name} station {st['id']}: bad line")
    timeline = docs.get("timeline.json")
    if timeline is not None:
        stops = timeline["stops"]
        for frame in timeline["frames"]:
            if any(str(c) not in stops for line in frame["lines"] for c in line):
                problems.append(f"timeline.json: generation {frame['generation']}: unknown stop")
    return problems


# ---------------------------------------------------------------------------
# command


def load_inputs(city: City) -> tuple[ExportInputs, dict[str, Any]]:
    """Inputs from the data files, and the config."""
    config = load_config(city.config_path)
    snap_path = city.snapshot_path
    rail_path = city.rail_path
    study = Study.load(snap_path, rail_path, config)
    ev = Evaluator(study, config)
    inputs = ExportInputs(
        snapshot=_read_json(snap_path),
        rail=_read_json(rail_path),
        layers=_read_json(city.layers_path),
        real_lines=[list(line) for line in study.real_u_lines],
        cost=lambda lines: float(ev.u_cost(lines).total),
        config_hash=_sha256(city.config_path),
        snapshot_hash=_sha256(snap_path),
        city=city.name,
    )
    return inputs, config


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="metro export", description="Write the website data.")
    add_city_argument(p)
    p.add_argument("--run-dir", type=Path, default=None, help="default runs/<city>/seed-42")
    p.add_argument(
        "--out", type=Path, default=None, help="default paths.web_data of the city config"
    )
    p.add_argument("--workers", type=int, default=len(NETWORKS))
    p.add_argument(
        "--seeds",
        type=Path,
        default=None,
        help="seeds.json from python -m metro.seeds: show the spread over seeds",
    )
    return p


def run_default(argv: Sequence[str] | None = None) -> int:
    """`metro export`. Returns 0, or 1 when the run cannot be exported or validation fails."""
    parser = _parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    t0 = time.perf_counter()
    try:
        city = load_city(args.city)
    except CityError as exc:
        parser.error(str(exc))
    run_dir: Path = args.run_dir or city.runs_dir / "seed-42"
    out_dir: Path = args.out or city.web_data
    inputs, config = load_inputs(city)
    report_path = city.evaluation_report
    report = _read_json(report_path) if report_path.exists() else None
    seeds = _read_json(args.seeds) if args.seeds is not None else None
    loaded = time.perf_counter()
    try:
        docs, evaluated = build_files(
            run_dir,
            inputs,
            process_runner(city, config, args.workers),
            evaluation_report=report,
            evaluation_label=report_path.relative_to(city.root).as_posix(),
            seeds=seeds,
        )
    except ExportError as exc:
        print(f"metro export: {exc}", file=sys.stderr)
        return 1
    built = time.perf_counter()
    write_files(out_dir, docs)
    index = None
    if out_dir.name == city.name:  # web/public/data/<city>: keep the city index up to date
        index = write_index(out_dir.parent, city.root)
    problems = validate_dir(out_dir)
    sizes = {name: (out_dir / name).stat().st_size for name in FILES}
    print(
        json.dumps(
            {
                "out": str(out_dir),
                "bytes": sizes,
                "first_view_bytes": sum(sizes[n] for n in FIRST_VIEW),
                "evaluated_now": evaluated,
                "city_index": None if index is None else [c["id"] for c in index["cities"]],
                "notes": docs["summary.json"]["notes"],
                "seconds": {
                    "load": round(loaded - t0, 1),
                    "build": round(built - loaded, 1),
                    "total": round(time.perf_counter() - t0, 1),
                },
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    if problems:
        for p in problems:
            print(f"metro export: invalid: {p}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(run_default())
