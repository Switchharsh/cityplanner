"""`metro validate`: checks on the committed snapshot (design section 3, requirement 6).

Reads only committed files: data/<city>/snapshot.json, rail.json, layers.geojson,
manifest.json and config/cities/<city>.yaml (study area, projection and population bounds).
Never touches data/raw, so it runs in CI without downloads.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO, cast

import numpy as np
import yaml
from pyproj import Transformer
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from metro.city import City
from metro.fetch import Bbox, load_study_area
from metro.snapshot import snapshot_crs

SCC_MIN_SHARE = 0.95
MARGIN_M = 2000.0
MAX_BYTES = 20_000_000
CONNECTOR = "connector"
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class InputError(Exception):
    """A required input is missing, unreadable, empty or malformed."""


@dataclass(frozen=True)
class Inputs:
    """The five committed files that validate reads."""

    snapshot: Path
    rail: Path
    layers: Path
    manifest: Path
    config: Path

    @classmethod
    def for_city(cls, city: City) -> Inputs:
        return cls(
            snapshot=city.snapshot_path,
            rail=city.rail_path,
            layers=city.layers_path,
            manifest=city.manifest_path,
            config=city.city_path,
        )


@dataclass(frozen=True)
class CityKeys:
    """What validate reads from the city config."""

    area: Bbox
    projection: str
    population_min: int
    population_max: int


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)
    stats: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c.passed for c in self.checks)


def _load_text(path: Path) -> str:
    if not path.is_file():
        raise InputError(f"{path}: file not found")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"{path}: cannot read ({exc})") from exc
    if not text.strip():
        raise InputError(f"{path}: file is empty")
    return text


def _load_object(path: Path) -> dict[str, Any]:
    text = _load_text(path)
    try:
        data: Any = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(f"{path}: not valid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise InputError(f"{path}: top level must be a JSON object")
    return cast(dict[str, Any], data)


def _city_keys(path: Path) -> CityKeys:
    _load_text(path)
    try:
        area = load_study_area(path)
    except (KeyError, TypeError, ValueError, AttributeError, yaml.YAMLError) as exc:
        raise InputError(f"{path}: no valid study_area ({exc!r})") from exc
    doc: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    projection = doc.get("projection")
    population = doc.get("population")
    if not isinstance(projection, str) or not projection:
        raise InputError(f"{path}: no projection")
    if not isinstance(population, dict) or not all(
        isinstance(population.get(k), int) for k in ("min", "max")
    ):
        raise InputError(f"{path}: population needs integer min and max")
    return CityKeys(area, projection, int(population["min"]), int(population["max"]))


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and bool(np.isfinite(float(value)))
    )


def _to_metres(projection: str) -> Transformer:
    return Transformer.from_crs("EPSG:4326", projection, always_xy=True)


def _study_box_metres(area: Bbox, projection: str) -> tuple[float, float, float, float]:
    """Bounding box (min x, min y, max x, max y) of the study box in projected metres."""
    t = np.linspace(area.west, area.east, 201)
    s = np.linspace(area.south, area.north, 201)
    lons = np.concatenate([t, t, np.full_like(s, area.west), np.full_like(s, area.east)])
    lats = np.concatenate([np.full_like(t, area.south), np.full_like(t, area.north), s, s])
    xs, ys = _to_metres(projection).transform(lons, lats)
    x = np.asarray(xs, dtype=float)
    y = np.asarray(ys, dtype=float)
    return float(x.min()), float(y.min()), float(x.max()), float(y.max())


def _check_population(zones: list[dict[str, Any]], low: int, high: int) -> Check:
    total = sum(float(z["population"]) for z in zones)
    passed = low <= total <= high
    detail = f"{total:,.0f} residents, bounds {low:,} to {high:,}"
    return Check("population", passed, detail)


def _check_scc(n: int, n_road: int, road_links: list[list[Any]]) -> Check:
    if n_road <= 0 or n_road > n:
        return Check("road connectivity", False, f"n_road_nodes={n_road} with {n} nodes")
    tails = np.array([int(link[0]) for link in road_links], dtype=np.int64)
    heads = np.array([int(link[1]) for link in road_links], dtype=np.int64)
    if tails.size and (min(tails.min(), heads.min()) < 0 or max(tails.max(), heads.max()) >= n):
        return Check("road connectivity", False, "a road link points outside the node list")
    graph = csr_matrix((np.ones(tails.size), (tails, heads)), shape=(n, n))
    _, labels = connected_components(graph, directed=True, connection="strong")
    largest = int(np.bincount(labels[:n_road]).max())
    share = largest / n_road
    passed = share >= SCC_MIN_SHARE
    detail = (
        f"largest strongly connected component holds {largest} of {n_road} road nodes "
        f"({share:.1%}), need {SCC_MIN_SHARE:.0%}"
    )
    return Check("road connectivity", passed, detail)


def _check_zone_connectors(connectors: list[list[Any]], n_road: int, n_zones: int) -> Check:
    out_to_road: set[int] = set()
    in_from_road: set[int] = set()
    for link in connectors:
        tail, head = int(link[0]), int(link[1])
        if tail >= n_road and head < n_road:
            out_to_road.add(tail)
        if head >= n_road and tail < n_road:
            in_from_road.add(head)
    missing = [
        z
        for z in range(n_zones)
        if (n_road + z) not in out_to_road or (n_road + z) not in in_from_road
    ]
    detail = f"{n_zones - len(missing)} of {n_zones} zones connect to and from a road node"
    if missing:
        detail += f"; zone indices without both connectors: {missing[:5]}"
    return Check("zone connectors", not missing, detail)


def _check_non_empty(counts: dict[str, int]) -> Check:
    empty = [name for name, n in counts.items() if n == 0]
    detail = ", ".join(f"{name}={n}" for name, n in counts.items())
    return Check("non-empty", not empty, detail + (f"; empty: {empty}" if empty else ""))


def _check_margin(
    stations: dict[Any, dict[str, Any]],
    u_ids: list[Any],
    box: tuple[float, float, float, float],
    projection: str,
) -> Check:
    known = [sid for sid in u_ids if sid in stations]
    if not known:
        return Check("U-Bahn inside box", False, "no U-Bahn stations to check")
    lons = np.array([float(stations[s]["lon"]) for s in known], dtype=float)
    lats = np.array([float(stations[s]["lat"]) for s in known], dtype=float)
    xs, ys = _to_metres(projection).transform(lons, lats)
    x = np.asarray(xs, dtype=float)
    y = np.asarray(ys, dtype=float)
    min_x, min_y, max_x, max_y = box
    margins = np.stack([x - min_x, max_x - x, y - min_y, max_y - y]).min(axis=0)
    i = int(np.argmin(margins))
    smallest = float(margins[i])
    passed = smallest >= MARGIN_M
    detail = (
        f"smallest margin {smallest:,.0f} m at station {known[i]}, need {MARGIN_M:,.0f} m "
        f"on all four sides"
    )
    return Check("U-Bahn inside box", passed, detail)


def _check_u_candidates(
    stations: dict[Any, dict[str, Any]], u_ids: list[Any], candidate_ids: set[Any]
) -> Check:
    bad: list[str] = []
    bad_ids: set[Any] = set()
    for sid in u_ids:
        station = stations.get(sid)
        if station is None:
            bad.append(f"{sid}: listed on a U line but not in stations")
            bad_ids.add(sid)
            continue
        if station.get("candidate_id") not in candidate_ids:
            bad.append(f"{sid}: candidate_id {station.get('candidate_id')!r} not found")
            bad_ids.add(sid)
        if not _is_number(station.get("shift_m")):
            bad.append(f"{sid}: shift_m missing")
            bad_ids.add(sid)
    ok = len(u_ids) - len(bad_ids)
    detail = f"{ok} of {len(u_ids)} U-Bahn stations have a valid candidate and shift_m"
    if bad:
        detail += "; " + "; ".join(bad[:3])
    return Check("U-Bahn candidates", not bad and bool(u_ids), detail)


def _check_manifest(manifest: dict[str, Any]) -> Check:
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        return Check("manifest", False, "no files listed")
    bad: list[str] = []
    for entry in files:
        name = entry.get("name", "?")
        for key in ("source_url", "download_date", "licence"):
            value = entry.get(key)
            if not isinstance(value, str) or not value.strip():
                bad.append(f"{name}: {key} empty")
        sha = entry.get("sha256")
        if not isinstance(sha, str) or not SHA256_RE.match(sha):
            bad.append(f"{name}: sha256 is not 64 hex digits")
    detail = f"{len(files)} files; " + ("; ".join(bad[:3]) if bad else "all fields present")
    return Check("manifest", not bad, detail)


def _check_size(paths: list[Path]) -> Check:
    total = sum(p.stat().st_size for p in paths)
    detail = f"{total:,} bytes for {', '.join(p.name for p in paths)}, limit {MAX_BYTES:,}"
    return Check("size", total <= MAX_BYTES, detail)


def _validate(inputs: Inputs) -> Report:
    snap = _load_object(inputs.snapshot)
    rail = _load_object(inputs.rail)
    layers = _load_object(inputs.layers)
    manifest = _load_object(inputs.manifest)
    keys = _city_keys(inputs.config)
    if snapshot_crs(snap) != keys.projection:
        raise InputError(
            f"{inputs.snapshot}: built in {snapshot_crs(snap)}, but {inputs.config} says "
            f"{keys.projection}"
        )
    box = _study_box_metres(keys.area, keys.projection)

    zones: list[dict[str, Any]] = snap["zones"]
    candidates: list[dict[str, Any]] = snap["candidates"]
    network: dict[str, Any] = snap["network"]
    nodes: list[Any] = network["nodes"]
    links: list[list[Any]] = network["links"]
    n_road = int(network["n_road_nodes"])
    stations: dict[Any, dict[str, Any]] = {s["id"]: s for s in rail["stations"]}
    lines: list[dict[str, Any]] = rail["lines"]
    features: list[Any] = layers["features"]

    connectors = [link for link in links if link[5] == CONNECTOR]
    road_links = [link for link in links if link[5] != CONNECTOR]
    u_lines = [line for line in lines if line["system"] == "U"]
    s_lines = [line for line in lines if line["system"] == "S"]
    u_ids = list(dict.fromkeys(sid for line in u_lines for sid in line["stations"]))
    s_ids = set(sid for line in s_lines for sid in line["stations"])
    candidate_ids = {c["id"] for c in candidates}

    report = Report()
    report.checks = [
        _check_population(zones, keys.population_min, keys.population_max),
        _check_scc(len(nodes), n_road, road_links),
        _check_zone_connectors(connectors, n_road, len(zones)),
        _check_non_empty(
            {
                "zones": len(zones),
                "candidates": len(candidates),
                "road links": len(road_links),
                "U lines": len(u_lines),
                "S lines": len(s_lines),
                "layer features": len(features),
            }
        ),
        _check_margin(stations, u_ids, box, keys.projection),
        _check_u_candidates(stations, u_ids, candidate_ids),
        _check_manifest(manifest),
        _check_size([inputs.snapshot, inputs.rail, inputs.layers]),
    ]

    both = len(set(u_ids) & s_ids)
    report.stats.append(
        f"Stations: {len(stations)} unique; U-Bahn {len(u_ids)}; S-Bahn {len(s_ids)}; "
        f"served by both {both}"
    )
    report.stats.append(f"Lines: U {len(u_lines)}; S {len(s_lines)}")
    for line in lines:
        report.stats.append(
            f"  {line['ref']} ({line['system']}): {len(line['stations'])} stations, "
            f"{len(line['edges'])} edges"
        )
    shift_values: list[Any] = [stations.get(s, {}).get("shift_m") for s in u_ids]
    shifts = [float(v) for v in shift_values if _is_number(v)]
    if shifts:
        report.stats.append(
            f"U-Bahn snapping: mean {np.mean(shifts):.1f} m, max {max(shifts):.1f} m"
        )
    else:
        report.stats.append("U-Bahn snapping: no shift_m values")
    return report


def validate(inputs: Inputs) -> Report:
    """Run every check. Raises InputError when an input cannot be used at all."""
    try:
        return _validate(inputs)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        raise InputError(f"malformed input: {type(exc).__name__}: {exc}") from exc


def run(inputs: Inputs, out: TextIO) -> int:
    """Print PASS/FAIL per check and the counts. Returns 1 on any failure or bad input."""
    try:
        report = validate(inputs)
    except InputError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for check in report.checks:
        status = "PASS" if check.passed else "FAIL"
        print(f"{status} {check.name}: {check.detail}", file=out)
    for line in report.stats:
        print(line, file=out)
    failed = [c.name for c in report.checks if not c.passed]
    if failed:
        print(f"FAILED: {', '.join(failed)}", file=out)
        return 1
    print("All checks passed.", file=out)
    return 0


def run_default(city: City) -> int:
    """`metro validate` on the committed files in data/<city> and config/cities/<city>.yaml."""
    return run(Inputs.for_city(city), sys.stdout)
