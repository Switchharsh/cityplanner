"""Study-area snapshot for one city: zones, candidates, roads, rail and display layers.

Units. Geometry is built in the city's projection (metres; `projection` in
config/cities/<city>.yaml, recorded as `crs.model` in snapshot.json). Files in `data/<city>/`
store WGS84 (lon, lat) rounded to 5 decimals. Roads: link length in metres, speed in km/h,
capacity in vehicles per hour per direction, free-flow time in minutes (`Snapshot.to_network`),
BPR b and power dimensionless. Rail: track distances in metres. Demand: trips per peak hour.

Outputs (written by `build`):
- snapshot.json: zones, candidates, candidate edges, road and connector network.
- rail.json: U-Bahn and S-Bahn stations, lines and edges with track paths.
- layers.geojson: water, major roads, zones, rail lines and stations for the website.
"""

from __future__ import annotations

import gzip
import hashlib
import heapq
import json
import math
import re
import shutil
import sqlite3
import sys
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import h3
import numpy as np
import shapely
import yaml
from pyproj import CRS, Transformer
from scipy.spatial import cKDTree
from shapely.geometry import Polygon
from shapely.strtree import STRtree

from metro.city import DEFAULT_CITY, ROOT, City
from metro.fetch import Bbox
from metro.roads import Network

# Model parameters of the default city. Other cities: `City.config_path`.
CONFIG_PATH = ROOT / "config" / f"{DEFAULT_CITY}.yaml"
# Projection of a snapshot document without a `crs` entry (small test fixtures).
DEFAULT_CRS = "EPSG:25832"

ZONE_RES = 8
CANDIDATE_RES = 9
ZONE_CONNECTORS = 3
MAX_WATER_SHARE = 0.5
STATION_MERGE_M = 200.0
ALIAS_MERGE_M = 500.0
NAME_MATCH_M = 50.0
SKIP_STATION_M = 50.0
SIMPLIFY_M = 5.0
DISPLAY_MAJOR = frozenset({"motorway", "motorway_link", "trunk", "trunk_link", "primary"})
COORD_DECIMALS = 5
OSM_FILES = (
    "osm_roads.json",
    "osm_rail_subway.json",
    "osm_rail_sbahn.json",
    "osm_stops.json",
    "osm_landuse.json",
    "osm_poi.json",
)


@cache
def _to_metres(crs: str) -> Transformer:
    return Transformer.from_crs("EPSG:4326", crs, always_xy=True)


@cache
def _to_wgs(crs: str) -> Transformer:
    return Transformer.from_crs(crs, "EPSG:4326", always_xy=True)


def snapshot_crs(doc: Mapping[str, Any]) -> str:
    """The metric projection a snapshot document was built in."""
    crs = doc.get("crs")
    return str(crs["model"]) if isinstance(crs, dict) and "model" in crs else DEFAULT_CRS


Point2 = tuple[float, float]


class SnapshotError(Exception):
    """A source is missing, changed or empty. The message names the source."""


# ---------------------------------------------------------------- sources and config


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sources(
    raw_dir: Path, manifest_path: Path, kontur_prefix: str, population_dir: Path | None = None
) -> dict[str, Path]:
    """Check every raw file against the manifest checksum. Returns name -> path.

    OSM files are in `raw_dir`, the Kontur file in `population_dir` (default `raw_dir`).
    """
    try:
        manifest: Any = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SnapshotError(f"manifest.json: cannot read: {exc}") from exc
    records = {f["name"]: f["sha256"] for f in manifest["files"]}
    names = list(OSM_FILES)
    kontur = [n for n in records if n.startswith(kontur_prefix) and n.endswith(".gpkg.gz")]
    names += kontur
    paths: dict[str, Path] = {}
    for name in names:
        if name not in records:
            raise SnapshotError(f"{name}: not listed in manifest.json")
        folder = (population_dir or raw_dir) if name in kontur else raw_dir
        path = folder / name
        if not path.is_file():
            raise SnapshotError(f"{name}: missing from {folder}")
        if sha256_of(path) != records[name]:
            raise SnapshotError(f"{name}: checksum does not match manifest.json")
        paths[name] = path
    if not kontur:
        raise SnapshotError("kontur population file: not listed in manifest.json")
    return paths


def load_config(path: Path) -> dict[str, Any]:
    loaded: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    return dict(loaded)


def param(config: Mapping[str, Any], name: str) -> float:
    return float(config["parameters"][name]["value"])


@dataclass(frozen=True)
class RoadClass:
    speed_kmh: float
    lanes: int
    capacity_per_lane_vph: float


def road_classes(config: Mapping[str, Any]) -> dict[str, RoadClass]:
    out: dict[str, RoadClass] = {}
    for name, entry in config["road_classes"].items():
        if name == "status":
            continue
        out[name] = RoadClass(
            float(entry["speed_kmh"]), int(entry["lanes"]), float(entry["capacity_per_lane_vph"])
        )
    return out


# ---------------------------------------------------------------- OSM input


@dataclass
class Osm:
    """One Overpass JSON file, indexed by element id."""

    name: str
    coords: dict[int, Point2] = field(default_factory=dict)  # node id -> (lon, lat)
    node_tags: dict[int, dict[str, str]] = field(default_factory=dict)
    ways: dict[int, tuple[list[int], dict[str, str]]] = field(default_factory=dict)
    centers: dict[int, Point2] = field(default_factory=dict)  # way id -> (lon, lat)
    relations: list[dict[str, Any]] = field(default_factory=list)


def load_osm(path: Path) -> Osm:
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SnapshotError(f"{path.name}: cannot read: {exc}") from exc
    elements: list[dict[str, Any]] = list(data.get("elements", []))
    if not elements:
        raise SnapshotError(f"{path.name}: no elements")
    osm = Osm(name=path.name)
    for el in elements:
        kind = el.get("type")
        if kind == "node":
            osm.coords[int(el["id"])] = (float(el["lon"]), float(el["lat"]))
            if el.get("tags"):
                osm.node_tags[int(el["id"])] = dict(el["tags"])
        elif kind == "way":
            osm.ways[int(el["id"])] = (
                [int(n) for n in el.get("nodes", [])],
                dict(el.get("tags", {})),
            )
            if "center" in el:
                osm.centers[int(el["id"])] = (
                    float(el["center"]["lon"]),
                    float(el["center"]["lat"]),
                )
        elif kind == "relation":
            osm.relations.append(el)
    return osm


def require_nonempty(source: str, count: int) -> None:
    if count == 0:
        raise SnapshotError(f"{source}: layer is empty")


def metres(points: Sequence[Point2], crs: str = DEFAULT_CRS) -> list[Point2]:
    """Convert (lon, lat) pairs to metres in the projection `crs`."""
    if not points:
        return []
    arr = np.asarray(points, dtype=np.float64)
    xs, ys = _to_metres(crs).transform(arr[:, 0], arr[:, 1])
    return [(float(x), float(y)) for x, y in zip(xs, ys, strict=True)]


def wgs(points: Sequence[Point2], crs: str = DEFAULT_CRS) -> list[list[float]]:
    """Convert metres in the projection `crs` to rounded [lon, lat] lists."""
    if not points:
        return []
    arr = np.asarray(points, dtype=np.float64)
    lons, lats = _to_wgs(crs).transform(arr[:, 0], arr[:, 1])
    return [
        [round(float(lo), COORD_DECIMALS), round(float(la), COORD_DECIMALS)]
        for lo, la in zip(lons, lats, strict=True)
    ]


def in_box(lon: float, lat: float, box: Bbox) -> bool:
    return box.south <= lat <= box.north and box.west <= lon <= box.east


def cells_in_box(box: Bbox, res: int) -> list[str]:
    """H3 cells whose centre lies in the box, found by a breadth-first walk over neighbours."""
    starts = {
        h3.latlng_to_cell(lat, lon, res)
        for lat in np.linspace(box.south, box.north, 7)
        for lon in np.linspace(box.west, box.east, 7)
    }
    seen: set[str] = set(starts)
    queue = sorted(starts)
    inside: list[str] = []
    while queue:
        cell = queue.pop()
        lat, lon = h3.cell_to_latlng(cell)
        if not in_box(lon, lat, box):
            continue
        inside.append(cell)
        for nb in h3.grid_disk(cell, 1):
            if nb not in seen:
                seen.add(nb)
                queue.append(nb)
    return sorted(inside)


def cell_polygon(cell: str, crs: str = DEFAULT_CRS) -> Polygon:
    """H3 cell boundary as a polygon in metres."""
    boundary = h3.cell_to_boundary(cell)
    pts = metres([(lng, lat) for lat, lng in boundary], crs)
    return Polygon(pts)


def cell_centre(cell: str, crs: str = DEFAULT_CRS) -> tuple[float, float, float, float]:
    """Return lon, lat, x, y of a cell centre."""
    lat, lon = h3.cell_to_latlng(cell)
    x, y = metres([(lon, lat)], crs)[0]
    return lon, lat, x, y


# ---------------------------------------------------------------- population and POIs


def gpkg_wkb(blob: bytes) -> bytes:
    """Strip the GeoPackage geometry header and return the WKB payload."""
    if blob[:2] != b"GP":
        raise SnapshotError("kontur population: geometry is not a GeoPackage blob")
    flags = blob[3]
    envelope = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}.get((flags >> 1) & 7)
    if envelope is None:
        raise SnapshotError("kontur population: unknown envelope flag")
    return blob[8 + envelope :]


def read_kontur(path: Path, box: Bbox) -> list[tuple[float, float, float]]:
    """Kontur hexagons inside the box as (lon, lat of centroid, population).

    The gzip file is unpacked to a temporary file, which is removed afterwards.
    """
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "kontur.gpkg"
        with gzip.open(path, "rb") as src, db_path.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        con = sqlite3.connect(db_path)
        try:
            row = con.execute(
                "select table_name, column_name, srs_id from gpkg_geometry_columns"
            ).fetchone()
            if row is None:
                raise SnapshotError(f"{path.name}: no geometry column")
            table, geom_col, srs_id = row
            org, code = con.execute(
                "select organization, organization_coordsys_id from gpkg_spatial_ref_sys"
                " where srs_id = ?",
                (srs_id,),
            ).fetchone()
            crs = CRS.from_user_input(f"{org}:{code}")
            columns = [r[1] for r in con.execute(f'pragma table_info("{table}")')]
            if "population" not in columns:
                raise SnapshotError(f"{path.name}: no population column")
            rows = con.execute(f'select "{geom_col}", population from "{table}"').fetchall()
        finally:
            con.close()
    to_wgs = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    xs: list[float] = []
    ys: list[float] = []
    pops: list[float] = []
    for blob, pop in rows:
        if blob is None or pop is None or float(pop) <= 0:
            continue
        geom = shapely.from_wkb(gpkg_wkb(bytes(blob)))
        if geom.is_empty:
            continue
        c = geom.centroid
        xs.append(float(c.x))
        ys.append(float(c.y))
        pops.append(float(pop))
    if not xs:
        raise SnapshotError(f"{path.name}: layer is empty")
    lons, lats = to_wgs.transform(np.asarray(xs), np.asarray(ys))
    return [
        (float(lo), float(la), p)
        for lo, la, p in zip(lons, lats, pops, strict=True)
        if in_box(float(lo), float(la), box)
    ]


def poi_category(tags: Mapping[str, str]) -> str | None:
    if "office" in tags:
        return "office"
    if "shop" in tags:
        return "shop"
    if tags.get("amenity") in {"school", "university", "hospital"}:
        return tags["amenity"]
    return None


def poi_points(osm: Osm) -> list[tuple[Point2, str]]:
    """Points of interest as ((lon, lat), category). Ways use their OSM centre."""
    out: list[tuple[Point2, str]] = []
    for nid, tags in osm.node_tags.items():
        cat = poi_category(tags)
        if cat is not None and nid in osm.coords:
            out.append((osm.coords[nid], cat))
    for wid, (_, tags) in osm.ways.items():
        cat = poi_category(tags)
        if cat is not None and wid in osm.centers:
            out.append((osm.centers[wid], cat))
    return sorted(out)


# ---------------------------------------------------------------- polygons for land use and water


def assemble_rings(segments: list[list[int]]) -> list[list[int]]:
    """Join open node-id sequences that share end points into closed rings."""
    pool = [list(s) for s in segments if len(s) > 1]
    rings: list[list[int]] = []
    while pool:
        ring = pool.pop(0)
        grew = True
        while ring[0] != ring[-1] and grew:
            grew = False
            for i, seg in enumerate(pool):
                if seg[0] == ring[-1]:
                    ring = ring + seg[1:]
                elif seg[-1] == ring[-1]:
                    ring = ring + seg[-2::-1]
                elif seg[-1] == ring[0]:
                    ring = seg[:-1] + ring
                elif seg[0] == ring[0]:
                    ring = seg[::-1][:-1] + ring
                else:
                    continue
                pool.pop(i)
                grew = True
                break
        if ring[0] == ring[-1] and len(ring) > 3:
            rings.append(ring)
    return rings


def _ring_polygon(osm: Osm, node_ids: list[int], source: str, crs: str) -> Polygon:
    try:
        pts = [osm.coords[n] for n in node_ids]
    except KeyError as exc:
        raise SnapshotError(f"{source}: node {exc.args[0]} missing") from exc
    poly = Polygon(metres(pts, crs))
    return poly if poly.is_valid else poly.buffer(0)


def polygons_with(
    osm: Osm, match: Mapping[str, Iterable[str]], crs: str = DEFAULT_CRS
) -> list[Polygon]:
    """Closed ways and multipolygon relations whose tags match. Values per key are allowed."""

    def ok(tags: Mapping[str, str]) -> bool:
        return any(tags.get(k) in set(v) for k, v in match.items())

    polys: list[Polygon] = []
    for wid in sorted(osm.ways):
        nodes, tags = osm.ways[wid]
        if ok(tags) and len(nodes) > 3 and nodes[0] == nodes[-1]:
            polys.append(_ring_polygon(osm, nodes, osm.name, crs))
    for rel in sorted(osm.relations, key=lambda r: int(r["id"])):
        tags = dict(rel.get("tags", {}))
        if not ok(tags) or tags.get("type") != "multipolygon":
            continue
        outer: list[list[int]] = []
        inner: list[list[int]] = []
        for m in rel.get("members", []):
            if m.get("type") != "way" or int(m["ref"]) not in osm.ways:
                continue
            nodes = osm.ways[int(m["ref"])][0]
            (inner if m.get("role") == "inner" else outer).append(nodes)
        shells = [_ring_polygon(osm, r, osm.name, crs) for r in assemble_rings(outer)]
        holes = [_ring_polygon(osm, r, osm.name, crs) for r in assemble_rings(inner)]
        for shell in shells:
            for hole in holes:
                shell = shell.difference(hole)
            polys.append(shell)
    return [p for p in polys if not p.is_empty]


# ---------------------------------------------------------------- candidates and zones


def build_candidates(
    box: Bbox, water: Sequence[Polygon], crs: str = DEFAULT_CRS
) -> tuple[list[str], dict[str, float]]:
    """Resolution-9 cells whose centre is in the box and whose water share is at most 50%.

    Returns the kept cells, and the water share of every cell that was tested.
    """
    tree = STRtree(list(water)) if water else None
    kept: list[str] = []
    shares: dict[str, float] = {}
    for cell in cells_in_box(box, CANDIDATE_RES):
        share = 0.0
        if tree is not None:
            poly = cell_polygon(cell, crs)
            for idx in tree.query(poly):
                share += poly.intersection(water[int(idx)]).area
            share = min(1.0, share / poly.area)
        shares[cell] = share
        if share <= MAX_WATER_SHARE:
            kept.append(cell)
    return kept, shares


def candidate_edges(cells: Sequence[str]) -> list[tuple[int, int]]:
    """Pairs of candidate indices whose cells are H3 neighbours, each pair once."""
    index = {c: i for i, c in enumerate(cells)}
    edges: set[tuple[int, int]] = set()
    for cell, i in index.items():
        for nb in h3.grid_disk(cell, 1):
            j = index.get(nb)
            if j is not None and j != i:
                edges.add((min(i, j), max(i, j)))
    return sorted(edges)


def normalise_attraction(raw: Mapping[str, float], productions: float) -> dict[str, float]:
    """Scale raw attraction so the total equals total productions."""
    total = sum(raw.values())
    if total <= 0:
        raise SnapshotError("attraction: no weighted features inside the study area")
    scale = productions / total
    return {zone: value * scale for zone, value in sorted(raw.items())}


# ---------------------------------------------------------------- road network


@dataclass
class _Seg:
    tail: int
    head: int
    coords: list[Point2]
    cls: str
    speed: float
    lanes: int
    cap_per_lane: float


def _same_attr(a: _Seg, b: _Seg) -> bool:
    return (a.cls, a.speed, a.lanes, a.cap_per_lane) == (b.cls, b.speed, b.lanes, b.cap_per_lane)


_SPEED_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(mph)?$")


def parse_speed(value: str | None) -> float | None:
    """maxspeed in km/h. Accepts '50' and '30 mph'. Other values such as 'DE:urban' give None."""
    if value is None:
        return None
    m = _SPEED_RE.match(value.strip())
    if m is None:
        return None
    speed = float(m.group(1))
    return speed * 1.609344 if m.group(2) else speed


def parse_lanes(value: str | None) -> int | None:
    if value is None or not value.strip().isdigit() or int(value) < 1:
        return None
    return int(value)


def oneway_direction(tags: Mapping[str, str]) -> int:
    """1 for travel in way order, -1 against it, 0 for both ways."""
    value = tags.get("oneway")
    if value is None:
        implied = tags.get("highway") in {"motorway", "motorway_link"}
        implied = implied or tags.get("junction") == "roundabout"
        return 1 if implied else 0
    v = value.strip().lower()
    if v in {"yes", "true", "1"}:
        return 1
    if v == "-1":
        return -1
    return 0


def road_segments(
    osm: Osm, classes: Mapping[str, RoadClass], xy: Mapping[int, Point2]
) -> list[_Seg]:
    """Split each way into segments between consecutive nodes, one per allowed direction."""
    segs: list[_Seg] = []
    for wid in sorted(osm.ways):
        nodes, tags = osm.ways[wid]
        cls = tags.get("highway", "")
        if cls not in classes:
            continue
        base = classes[cls]
        speed = parse_speed(tags.get("maxspeed")) or base.speed_kmh
        dedup = [n for i, n in enumerate(nodes) if i == 0 or n != nodes[i - 1]]
        for n in dedup:
            if n not in xy:
                raise SnapshotError(f"{osm.name}: way {wid} refers to missing node {n}")
        direction = oneway_direction(tags)
        total = parse_lanes(tags.get("lanes"))
        dirs: list[tuple[list[int], int]]
        if direction == 0:
            # OSM `lanes` counts both directions. Odd counts give floor(lanes / 2) per direction,
            # so a middle turning lane is not counted. Class defaults are already per direction.
            per_dir = max(1, total // 2) if total else base.lanes
            fwd = parse_lanes(tags.get("lanes:forward")) or per_dir
            bwd = parse_lanes(tags.get("lanes:backward")) or per_dir
            dirs = [(dedup, fwd), (dedup[::-1], bwd)]
        else:
            seq = dedup if direction > 0 else dedup[::-1]
            dirs = [(seq, total or base.lanes)]
        for seq, lanes in dirs:
            for a, b in zip(seq, seq[1:], strict=False):
                segs.append(
                    _Seg(a, b, [xy[a], xy[b]], cls, speed, lanes, base.capacity_per_lane_vph)
                )
    return segs


def merge_degree_two(segs: Sequence[_Seg]) -> list[_Seg]:
    """Join links through nodes that have one route in and one out, with identical attributes.

    A node merges only when it has exactly two neighbours and every incoming link pairs with an
    outgoing link to a different neighbour that has the same class, speed, lanes and capacity.
    Length and travel time of the merged link equal the sum of its parts.
    """
    links: dict[int, _Seg] = dict(enumerate(segs))
    next_id = len(segs)
    outs: dict[int, set[int]] = defaultdict(set)
    ins: dict[int, set[int]] = defaultdict(set)
    for i, s in links.items():
        outs[s.tail].add(i)
        ins[s.head].add(i)
    for node in sorted(set(outs) | set(ins)):
        if not outs[node] or not ins[node]:
            continue
        neighbours = {links[i].tail for i in ins[node]} | {links[o].head for o in outs[node]}
        if len(neighbours) != 2 or len(ins[node]) != len(outs[node]):
            continue
        pairs = _through_pairs(links, sorted(ins[node]), sorted(outs[node]))
        if pairs is None:
            continue
        for i, o in pairs:
            a, b = links[i], links[o]
            merged = _Seg(
                a.tail, b.head, a.coords + b.coords[1:], a.cls, a.speed, a.lanes, a.cap_per_lane
            )
            outs[a.tail].discard(i)
            ins[node].discard(i)
            outs[node].discard(o)
            ins[b.head].discard(o)
            del links[i]
            del links[o]
            links[next_id] = merged
            outs[merged.tail].add(next_id)
            ins[merged.head].add(next_id)
            next_id += 1
    return [links[k] for k in sorted(links)]


def _through_pairs(
    links: Mapping[int, _Seg], ins: Sequence[int], outs: Sequence[int]
) -> list[tuple[int, int]] | None:
    used: set[int] = set()
    pairs: list[tuple[int, int]] = []
    for i in ins:
        li = links[i]
        match = next(
            (
                o
                for o in outs
                if o not in used and links[o].head != li.tail and _same_attr(li, links[o])
            ),
            None,
        )
        if match is None:
            return None
        used.add(match)
        pairs.append((i, match))
    return pairs if len(pairs) == len(outs) else None


@dataclass
class Link:
    tail: int
    head: int
    length_m: float
    speed_kmh: float
    lanes: int
    road_class: str
    capacity_vph: float
    coords: list[Point2]  # metres; empty for connectors

    @property
    def free_flow_min(self) -> float:
        return self.length_m / (self.speed_kmh * 1000.0 / 60.0)


def road_links_and_nodes(segs: Sequence[_Seg]) -> tuple[list[int], list[Link]]:
    """Index the merged segments. Returns OSM node ids (in index order) and links."""
    merged = merge_degree_two(segs)
    ids = sorted({s.tail for s in merged} | {s.head for s in merged})
    index = {n: i for i, n in enumerate(ids)}
    links = []
    for s in merged:
        length = sum(
            math.hypot(b[0] - a[0], b[1] - a[1])
            for a, b in zip(s.coords, s.coords[1:], strict=False)
        )
        links.append(
            Link(
                index[s.tail],
                index[s.head],
                length,
                s.speed,
                s.lanes,
                s.cls,
                s.lanes * s.cap_per_lane,
                s.coords,
            )
        )
    return ids, links


def simplify_links(links: Sequence[Link], tolerance_m: float) -> list[Link]:
    """Links with Douglas-Peucker simplified geometry; both end points and the length stay."""
    out: list[Link] = []
    for lk in links:
        coords = lk.coords
        if len(coords) > 2:
            line = shapely.LineString(coords).simplify(tolerance_m, preserve_topology=False)
            coords = [(float(x), float(y)) for x, y in line.coords]
        out.append(
            Link(
                lk.tail,
                lk.head,
                lk.length_m,
                lk.speed_kmh,
                lk.lanes,
                lk.road_class,
                lk.capacity_vph,
                coords,
            )
        )
    return out


def connect_zones(
    zone_xy: Sequence[Point2],
    road_xy: Sequence[Point2],
    base_index: int,
    connector: RoadClass,
    k: int = ZONE_CONNECTORS,
) -> list[Link]:
    """Link each zone to its k nearest road nodes, in both directions.

    Zone nodes are numbered after the road nodes, starting at `base_index`.
    """
    if not road_xy:
        raise SnapshotError("roads: no road nodes to connect zones to")
    tree = cKDTree(np.asarray(road_xy))
    kk = min(k, len(road_xy))
    links: list[Link] = []
    for z, (zx, zy) in enumerate(zone_xy):
        _, nearest = tree.query([zx, zy], k=kk)
        for n in np.atleast_1d(nearest):
            n_i = int(n)
            length = math.hypot(road_xy[n_i][0] - zx, road_xy[n_i][1] - zy)
            cap = connector.lanes * connector.capacity_per_lane_vph
            for tail, head in ((base_index + z, n_i), (n_i, base_index + z)):
                links.append(
                    Link(
                        tail,
                        head,
                        length,
                        connector.speed_kmh,
                        connector.lanes,
                        "connector",
                        cap,
                        [],
                    )
                )
    return links


def snap_points(points: Sequence[Point2], targets: Sequence[Point2]) -> list[tuple[int, float]]:
    """Index of the nearest target and the distance in metres, for each point."""
    if not targets:
        raise SnapshotError("snap: no targets")
    tree = cKDTree(np.asarray(targets))
    dists, idx = tree.query(np.asarray(points), k=1)
    return [(int(i), float(d)) for i, d in zip(idx, dists, strict=True)]


# ---------------------------------------------------------------- rail


@dataclass
class RailStop:
    node: int
    lon: float
    lat: float
    name: str | None
    x: float
    y: float


@dataclass
class RailEdge:
    a: int
    b: int
    track_m: float
    fallback: bool
    path: list[Point2]  # lon, lat


@dataclass
class RailLine:
    ref: str
    system: str  # "U" or "S"
    stations: list[int] = field(default_factory=list)
    edges: list[RailEdge] = field(default_factory=list)


@dataclass
class RailStation:
    id: int
    name: str | None
    lon: float
    lat: float
    x: float
    y: float
    lines: list[str] = field(default_factory=list)


@dataclass
class RailNetwork:
    stations: dict[int, RailStation]
    lines: list[RailLine]
    fallback_edges: int
    attached_stops: int
    unnamed_stops: int
    dropped_outside: int
    skipped_edges: int


def _polyline_distance(p: Point2, pts: Sequence[Point2]) -> float:
    best = math.inf
    for (ax, ay), (bx, by) in zip(pts, pts[1:], strict=False):
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = 0.0
        if length2 > 0:
            t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / length2))
        best = min(best, math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy)))
    return best


def _skips_station(
    edge: RailEdge, line_stations: Sequence[int], stations: Mapping[int, RailStation], crs: str
) -> bool:
    """True when the track path of `edge` runs within SKIP_STATION_M of another station of the line.

    Such an edge comes from a variant that lacks that stop, while other variants serve it.
    """
    path = metres(edge.path, crs)
    return any(
        c not in (edge.a, edge.b)
        and _polyline_distance((stations[c].x, stations[c].y), path) <= SKIP_STATION_M
        for c in line_stations
    )


def _nearest_node(adj: Mapping[int, object], xy: Mapping[int, Point2], p: Point2) -> int:
    return min(adj, key=lambda k: math.dist(xy[k], p))


def _adjacency(
    osm: Osm, rel: Mapping[str, Any], xy: Mapping[int, Point2]
) -> dict[int, dict[int, float]]:
    adj: dict[int, dict[int, float]] = defaultdict(dict)
    for m in rel.get("members", []):
        if m.get("type") != "way" or int(m["ref"]) not in osm.ways:
            continue
        nodes = osm.ways[int(m["ref"])][0]
        for a, b in zip(nodes, nodes[1:], strict=False):
            if a == b:
                continue
            d = math.hypot(xy[a][0] - xy[b][0], xy[a][1] - xy[b][1])
            adj[a][b] = min(d, adj[a].get(b, d))
            adj[b][a] = min(d, adj[b].get(a, d))
    return adj


def _shortest(
    adj: Mapping[int, Mapping[int, float]], src: int, dst: int
) -> tuple[float, list[int]] | None:
    dist: dict[int, float] = {src: 0.0}
    prev: dict[int, int] = {}
    heap: list[tuple[float, int]] = [(0.0, src)]
    while heap:
        d, u = heapq.heappop(heap)
        if u == dst:
            break
        if d > dist.get(u, math.inf):
            continue
        for v, w in adj.get(u, {}).items():
            nd = d + w
            if nd < dist.get(v, math.inf):
                dist[v] = nd
                prev[v] = u
                heapq.heappush(heap, (nd, v))
    if dst not in dist:
        return None
    path = [dst]
    while path[-1] != src:
        path.append(prev[path[-1]])
    return dist[dst], path[::-1]


def _union_find(n: int) -> list[int]:
    return list(range(n))


def _find(parent: list[int], i: int) -> int:
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


@dataclass(frozen=True)
class StationAlias:
    """Stop names that are one interchange. The station is named `canonical`."""

    canonical: str
    names: tuple[str, ...]


def station_aliases(config: Mapping[str, Any]) -> list[StationAlias]:
    """Read `station_aliases` from the config: a list of {canonical, names}."""
    groups = config.get("station_aliases") or []
    return [StationAlias(str(g["canonical"]), tuple(str(n) for n in g["names"])) for g in groups]


def build_rail(
    sources: Sequence[tuple[str, Osm, Sequence[str]]],
    stop_names: Osm | None,
    box: Bbox,
    aliases: Sequence[StationAlias] = (),
    crs: str = DEFAULT_CRS,
    line_merge_m: float | None = None,
) -> RailNetwork:
    """Build U-Bahn and S-Bahn lines from route relations.

    `sources` holds (system, osm, route refs allowed). Each relation with a ref matching the
    system is one variant of a line. Stations are the members with role `stop*`, in relation
    order. Track distance is the shortest path along the relation's own ways. A straight-line
    distance is used, and counted, only when no path exists.

    With `line_merge_m`, stop nodes of one name on one line (system and ref) within that
    distance are also one station: some cities map each direction's stop position at the far
    end of a long platform, more than STATION_MERGE_M apart. Each merged station then sits at
    the mean position of its stop nodes.

    `aliases` merge stop names that the name rule cannot join. Every alias name must be the
    name of some stop on a line, else SnapshotError. A merged group with a U-Bahn stop keeps
    that stop's id and position.
    """
    xy: dict[int, Point2] = {}
    coords: dict[int, Point2] = {}
    for _, osm, _ in sources:
        coords.update(osm.coords)
    if stop_names is not None:
        coords.update({k: v for k, v in stop_names.coords.items() if k not in coords})
    ids = sorted(coords)
    for nid, pt in zip(ids, metres([coords[i] for i in ids], crs), strict=True):
        xy[nid] = pt

    named: list[tuple[Point2, str]] = []
    if stop_names is not None:
        for nid, tags in stop_names.node_tags.items():
            if "name" in tags and nid in xy:
                named.append((xy[nid], tags["name"]))
    named_tree = cKDTree(np.asarray([p for p, _ in named])) if named else None

    def name_of(nid: int, tags: Mapping[str, str]) -> str | None:
        if tags.get("name"):
            return tags["name"]
        if named_tree is None:
            return None
        dist, idx = named_tree.query(np.asarray(xy[nid]), k=1)
        return named[int(idx)][1] if float(dist) <= NAME_MATCH_M else None

    raw_lines: list[tuple[str, str, list[int], list[tuple[int, int, float, bool, list[int]]]]] = []
    attached = 0
    fallback_edges = 0
    for system, osm, refs in sources:
        for rel in sorted(osm.relations, key=lambda r: int(r["id"])):
            tags = rel.get("tags", {})
            ref = str(tags.get("ref", ""))
            if ref not in refs:
                continue
            stop_ids = [
                int(m["ref"])
                for m in rel.get("members", [])
                if m.get("type") == "node" and str(m.get("role", "")).startswith("stop")
            ]
            if not stop_ids:
                continue
            adj = _adjacency(osm, rel, xy)
            for s in stop_ids:
                if s not in adj and adj:
                    nearest = _nearest_node(adj, xy, xy[s])
                    d = math.dist(xy[nearest], xy[s])
                    adj[s][nearest] = d
                    adj[nearest][s] = d
                    attached += 1
            steps: list[tuple[int, int, float, bool, list[int]]] = []
            for a, b in zip(stop_ids, stop_ids[1:], strict=False):
                if a == b:
                    continue
                found = _shortest(adj, a, b)
                if found is None:
                    fallback_edges += 1
                    d = math.hypot(xy[a][0] - xy[b][0], xy[a][1] - xy[b][1])
                    steps.append((a, b, d, True, [a, b]))
                else:
                    steps.append((a, b, found[0], False, found[1]))
            raw_lines.append((system, ref, stop_ids, steps))

    # Stop nodes in one name group within STATION_MERGE_M of each other are one station.
    stop_info: dict[int, RailStop] = {}
    for _, _, stop_ids, _ in raw_lines:
        for s in stop_ids:
            if s not in stop_info:
                lon, lat = coords[s]
                tags = _tags_of(sources, s)
                stop_info[s] = RailStop(s, lon, lat, name_of(s, tags), xy[s][0], xy[s][1])
    parent = _union_find(len(ids))
    pos = {n: i for i, n in enumerate(ids)}
    by_name: dict[str, list[int]] = defaultdict(list)
    for s, info in stop_info.items():
        if info.name is not None:
            by_name[info.name].append(s)
    for members in by_name.values():
        for i, a in enumerate(sorted(members)):
            for b in sorted(members)[i + 1 :]:
                pa, pb = stop_info[a], stop_info[b]
                if math.hypot(pa.x - pb.x, pa.y - pb.y) <= STATION_MERGE_M:
                    parent[_find(parent, pos[a])] = _find(parent, pos[b])
    if line_merge_m is not None:
        on_line: dict[tuple[str, str, str], set[int]] = defaultdict(set)
        for system, ref, stop_ids, _ in raw_lines:
            for s in stop_ids:
                name = stop_info[s].name
                if name is not None:
                    on_line[(system, ref, name)].add(s)
        for group in sorted(on_line):
            members = sorted(on_line[group])
            for i, a in enumerate(members):
                for b in members[i + 1 :]:
                    pa, pb = stop_info[a], stop_info[b]
                    if math.hypot(pa.x - pb.x, pa.y - pb.y) <= line_merge_m:
                        parent[_find(parent, pos[a])] = _find(parent, pos[b])
    u_ids = {s for system, _, stop_ids, _ in raw_lines if system == "U" for s in stop_ids}
    present = set(by_name)
    alias_members: list[tuple[str, list[int]]] = []
    for alias in aliases:
        missing = [n for n in alias.names if n not in present]
        if missing:
            raise SnapshotError(f"station alias {alias.canonical!r}: no stop named {missing}")
        members = sorted(s for n in alias.names for s in by_name[n])
        for i, a in enumerate(members):
            for b in members[i + 1 :]:
                pa, pb = stop_info[a], stop_info[b]
                if math.hypot(pa.x - pb.x, pa.y - pb.y) > ALIAS_MERGE_M:
                    raise SnapshotError(
                        f"station alias {alias.canonical!r}: stops {a} and {b} are over "
                        f"{ALIAS_MERGE_M:.0f} m apart"
                    )
                parent[_find(parent, pos[a])] = _find(parent, pos[b])
        alias_members.append((alias.canonical, members))
    alias_names = {_find(parent, pos[m[0]]): name for name, m in alias_members}
    rep: dict[int, int] = {}
    for s in sorted(stop_info):
        rep.setdefault(_find(parent, pos[s]), s)
    # A group with a U-Bahn stop uses that stop's id and position.
    for s in sorted(stop_info):
        root = _find(parent, pos[s])
        if root in alias_names and s in u_ids and rep[root] not in u_ids:
            rep[root] = s
    station_of = {s: rep[_find(parent, pos[s])] for s in stop_info}
    canonical_of = {rep[root]: name for root, name in alias_names.items()}

    stations: dict[int, RailStation] = {}
    dropped = 0
    unnamed = sum(1 for info in stop_info.values() if info.name is None)
    if line_merge_m is not None:
        # A station merged from far-apart stop positions sits at their mean position, so
        # that each edge end stays nearest its own station.
        members_of: dict[int, list[int]] = defaultdict(list)
        for s in sorted(stop_info):
            members_of[station_of[s]].append(s)
        for s, members in members_of.items():
            if len(members) > 1:
                lon = float(np.mean([stop_info[m].lon for m in members]))
                lat = float(np.mean([stop_info[m].lat for m in members]))
                ((x, y),) = metres([(lon, lat)], crs)
                stop_info[s] = RailStop(s, lon, lat, stop_info[s].name, x, y)
    for s in sorted(rep.values()):
        info = stop_info[s]
        if not in_box(info.lon, info.lat, box):
            if s in u_ids:
                raise SnapshotError(f"{sources[0][1].name}: U-Bahn station {s} is outside the box")
            dropped += 1
            continue
        name = canonical_of.get(s, info.name)
        stations[s] = RailStation(s, name, info.lon, info.lat, info.x, info.y)

    lines_by_key: dict[tuple[str, str], RailLine] = {}
    for system, ref, stop_ids, steps in raw_lines:
        line = lines_by_key.setdefault((system, ref), RailLine(ref, system))
        seq = [station_of[s] for s in stop_ids]
        for station in seq:
            if station in stations and station not in line.stations:
                line.stations.append(station)
        for (_a, _b, d, fb, path), ca, cb in zip(steps, seq, seq[1:], strict=False):
            if ca == cb or ca not in stations or cb not in stations:
                continue
            key = (min(ca, cb), max(ca, cb))
            if any((e.a, e.b) == key for e in line.edges):
                continue
            lonlat = [coords[n] for n in path]
            line.edges.append(RailEdge(key[0], key[1], d, fb, lonlat))
        for station in line.stations:
            if ref not in stations[station].lines:
                stations[station].lines.append(ref)
    lines = [lines_by_key[k] for k in sorted(lines_by_key)]
    skipped = 0
    for line in lines:
        line.stations = sorted(line.stations)
        kept = [e for e in line.edges if not _skips_station(e, line.stations, stations, crs)]
        skipped += len(line.edges) - len(kept)
        line.edges = kept
    return RailNetwork(stations, lines, fallback_edges, attached, unnamed, dropped, skipped)


def _tags_of(sources: Sequence[tuple[str, Osm, Sequence[str]]], node: int) -> dict[str, str]:
    for _, osm, _ in sources:
        if node in osm.node_tags:
            return osm.node_tags[node]
    return {}


# ---------------------------------------------------------------- snapshot assembly


@dataclass
class Zone:
    id: int
    cell: str
    lon: float
    lat: float
    x: float
    y: float
    population: float
    attraction: float


@dataclass
class Candidate:
    id: int
    cell: str
    lon: float
    lat: float
    x: float
    y: float
    water_share: float


@dataclass
class Snapshot:
    zones: list[Zone]
    candidates: list[Candidate]
    candidate_edges: list[tuple[int, int]]
    node_lonlat: list[Point2]  # road nodes first, then one node per zone
    node_xy: list[Point2]
    n_road_nodes: int
    links: list[Link]
    water: list[Polygon]
    b: float
    power: float
    crs: str = DEFAULT_CRS  # projection of node_xy, water and link coords

    def to_network(self) -> Network:
        """The road network as `metro.roads.Network`: metres, minutes, vehicles per hour."""
        m = len(self.links)
        return Network(
            n_nodes=len(self.node_xy),
            tail=[link.tail for link in self.links],
            head=[link.head for link in self.links],
            capacity=[link.capacity_vph for link in self.links],
            free_flow_time=[link.free_flow_min for link in self.links],
            b=[self.b] * m,
            power=[self.power] * m,
            no_through=range(self.n_road_nodes, len(self.node_xy)),
        )


def _largest_scc_share(n: int, links: Sequence[Link]) -> float:
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import connected_components

    if n == 0:
        return 0.0
    tails = np.asarray([lk.tail for lk in links], dtype=np.int64)
    heads = np.asarray([lk.head for lk in links], dtype=np.int64)
    graph = csr_matrix((np.ones(len(links)), (tails, heads)), shape=(n, n))
    _, labels = connected_components(graph, directed=True, connection="strong")
    counts = np.bincount(labels)
    return float(counts.max()) / n


def build_snapshot(
    city: City, config: Mapping[str, Any]
) -> tuple[Snapshot, RailNetwork, dict[int, tuple[int, float]], dict[str, Any]]:
    """Read the raw sources and assemble the snapshot. Raises SnapshotError on bad input."""
    box = city.study_area
    crs = city.projection
    paths = verify_sources(
        city.raw_dir, city.manifest_path, city.kontur_prefix, city.population_dir
    )
    kontur_name = next(n for n in paths if n.startswith(city.kontur_prefix))
    trips = param(config, "trips_per_resident_peak_hour")
    weights: Mapping[str, float] = {
        k: float(v) for k, v in config["attraction_weights"].items() if k != "status"
    }
    classes = road_classes(config)

    roads = load_osm(paths["osm_roads.json"])
    subway = load_osm(paths["osm_rail_subway.json"])
    sbahn = load_osm(paths["osm_rail_sbahn.json"])
    stops = load_osm(paths["osm_stops.json"])
    landuse = load_osm(paths["osm_landuse.json"])
    poi = load_osm(paths["osm_poi.json"])
    population = read_kontur(paths[kontur_name], box)
    require_nonempty(kontur_name, len(population))
    require_nonempty("osm_roads.json", len(roads.ways))
    require_nonempty("osm_stops.json", len(stops.coords))
    require_nonempty("osm_landuse.json", len(landuse.ways) + len(landuse.relations))
    require_nonempty("osm_poi.json", len(poi.coords) + len(poi.ways))

    water = polygons_with(landuse, {"natural": {"water"}, "waterway": {"riverbank"}}, crs)
    require_nonempty("water (osm_landuse.json)", len(water))
    land = polygons_with(landuse, {"landuse": {"commercial", "retail", "industrial"}}, crs)
    require_nonempty("commercial/retail/industrial (osm_landuse.json)", len(land))
    land_tree = STRtree(land)

    cand_cells, shares = build_candidates(box, water, crs)
    require_nonempty("candidates", len(cand_cells))

    # Zone population: Kontur hexagons are assigned by centroid to resolution-8 cells.
    pop_by_cell: dict[str, float] = defaultdict(float)
    for lon, lat, pop in population:
        pop_by_cell[h3.latlng_to_cell(lat, lon, ZONE_RES)] += pop
    in_population = sum(p for _, _, p in population)

    raw_attr: dict[str, float] = defaultdict(float)
    for (lon, lat), cat in poi_points(poi):
        if cat in weights and in_box(lon, lat, box):
            raw_attr[h3.latlng_to_cell(lat, lon, ZONE_RES)] += weights[cat]
    land_weight = weights["landuse_per_ha"]
    for cell in cells_in_box(box, ZONE_RES):
        poly = cell_polygon(cell, crs)
        area = sum(poly.intersection(land[int(i)]).area for i in land_tree.query(poly))
        if area > 0:
            raw_attr[cell] += area / 1e4 * land_weight

    zone_cells = sorted(
        c
        for c in set(pop_by_cell) | set(raw_attr)
        if pop_by_cell.get(c, 0) > 0 or raw_attr.get(c, 0) > 0
    )
    require_nonempty("zones", len(zone_cells))
    zone_pop = {c: pop_by_cell.get(c, 0.0) for c in zone_cells}
    if abs(sum(zone_pop.values()) - in_population) > 1e-6 * max(1.0, in_population):
        raise SnapshotError("population: zone totals do not equal the Kontur total")
    productions = trips * sum(zone_pop.values())
    attraction = normalise_attraction({c: raw_attr.get(c, 0.0) for c in zone_cells}, productions)

    # Roads.
    road_xy_map = dict(zip(roads.coords, metres(list(roads.coords.values()), crs), strict=True))
    segs = road_segments(roads, classes, road_xy_map)
    require_nonempty("roads (after class filter)", len(segs))
    road_ids, road_links = road_links_and_nodes(segs)
    require_nonempty("road network", len(road_ids))
    if city.road_simplify_m is not None:
        road_links = simplify_links(road_links, city.road_simplify_m)
    road_xy = [road_xy_map[n] for n in road_ids]
    road_lonlat = [roads.coords[n] for n in road_ids]

    zones: list[Zone] = []
    zone_xy: list[Point2] = []
    for z, cell in enumerate(zone_cells):
        lon, lat, x, y = cell_centre(cell, crs)
        zone_xy.append((x, y))
        zones.append(Zone(z, cell, lon, lat, x, y, zone_pop[cell], attraction[cell]))
    connector = classes["connector"]
    base = len(road_ids)
    links = road_links + connect_zones(zone_xy, road_xy, base, connector)

    candidates: list[Candidate] = []
    for i, c in enumerate(cand_cells):
        lon, lat, x, y = cell_centre(c, crs)
        candidates.append(Candidate(i, c, lon, lat, x, y, shares[c]))
    cand_xy = [(c.x, c.y) for c in candidates]
    cedges = candidate_edges(cand_cells)

    # Rail.
    (u_system, u_refs), (s_system, s_refs) = city.rail_sources()
    rail = build_rail(
        [(u_system, subway, u_refs), (s_system, sbahn, s_refs)],
        stops,
        box,
        station_aliases(config),
        crs,
        city.line_station_merge_m,
    )
    u_stations = sorted({s for line in rail.lines if line.system == "U" for s in line.stations})
    require_nonempty("U-Bahn stations", len(u_stations))
    snapped = snap_points([(rail.stations[s].x, rail.stations[s].y) for s in u_stations], cand_xy)
    shifts = [d for _, d in snapped]
    snapping = dict(zip(u_stations, snapped, strict=True))

    node_lonlat = road_lonlat + [(z.lon, z.lat) for z in zones]
    node_xy = road_xy + zone_xy
    zone_nodes_linked = {n for lk in links for n in (lk.tail, lk.head) if n >= base}
    snap = Snapshot(
        zones=zones,
        candidates=candidates,
        candidate_edges=cedges,
        node_lonlat=node_lonlat,
        node_xy=node_xy,
        n_road_nodes=base,
        links=links,
        water=water,
        b=param(config, "bpr_b"),
        power=param(config, "bpr_power"),
        crs=crs,
    )
    stats: dict[str, Any] = {
        "population_total": round(sum(z.population for z in zones), 1),
        "population_in_box_kontur": round(in_population, 1),
        "zones": len(zones),
        "candidates": len(candidates),
        "candidate_edges": len(cedges),
        "water_excluded_candidates": len(shares) - len(cand_cells),
        "road_nodes": base,
        "road_links": len(road_links),
        "connectors": len(links) - len(road_links),
        "largest_scc_share": round(_largest_scc_share(base, road_links), 4),
        "zones_without_road_connection": len(zones) - len(zone_nodes_linked),
        "attraction_total": round(sum(z.attraction for z in zones), 3),
        "productions_total": round(productions, 3),
        "u_stations": len(u_stations),
        "u_station_shift_mean_m": round(float(np.mean(shifts)), 1),
        "u_station_shift_max_m": round(float(np.max(shifts)), 1),
        "rail_fallback_edges": rail.fallback_edges,
        "rail_attached_stops": rail.attached_stops,
        "rail_unnamed_stops": rail.unnamed_stops,
        "rail_stations_dropped_outside_box": rail.dropped_outside,
        "rail_edges_skipping_station": rail.skipped_edges,
    }
    return snap, rail, snapping, stats


def _polygon_geojson(geom: Any, crs: str) -> list[dict[str, Any]]:
    parts = list(geom.geoms) if hasattr(geom, "geoms") else [geom]
    out: list[dict[str, Any]] = []
    for part in parts:
        if part.is_empty or part.geom_type != "Polygon":
            continue
        rings = [wgs(list(part.exterior.coords), crs)]
        rings += [wgs(list(hole.coords), crs) for hole in part.interiors]
        out.append({"type": "Polygon", "coordinates": rings})
    return out


def snapshot_document(snap: Snapshot) -> dict[str, Any]:
    """Zones, candidates and the road network. Links: tail, head, length_m, speed_kmh, lanes,
    road_class, capacity_vph, coords (WGS84, empty for connectors)."""
    links = [
        [
            lk.tail,
            lk.head,
            round(lk.length_m, 1),
            lk.speed_kmh,
            lk.lanes,
            lk.road_class,
            round(lk.capacity_vph, 1),
            wgs(lk.coords, snap.crs),
        ]
        for lk in snap.links
    ]
    return {
        "crs": {"model": snap.crs, "export": "EPSG:4326"},
        "zones": [
            {
                "id": z.id,
                "cell": z.cell,
                "lon": round(z.lon, COORD_DECIMALS),
                "lat": round(z.lat, COORD_DECIMALS),
                "population": round(z.population, 3),
                "attraction": round(z.attraction, 6),
            }
            for z in snap.zones
        ],
        "candidates": [
            {
                "id": c.id,
                "cell": c.cell,
                "lon": round(c.lon, COORD_DECIMALS),
                "lat": round(c.lat, COORD_DECIMALS),
                "water_share": round(c.water_share, 4),
            }
            for c in snap.candidates
        ],
        "candidate_edges": [[a, b] for a, b in snap.candidate_edges],
        "network": {
            "n_road_nodes": snap.n_road_nodes,
            "nodes": [
                [round(lo, COORD_DECIMALS), round(la, COORD_DECIMALS)]
                for lo, la in snap.node_lonlat
            ],
            "links": links,
        },
    }


def rail_document(
    rail: RailNetwork, snap: Snapshot, snapping: Mapping[int, tuple[int, float]]
) -> dict[str, Any]:
    stations = []
    for sid in sorted(rail.stations):
        st = rail.stations[sid]
        entry: dict[str, Any] = {
            "id": sid,
            "name": st.name,
            "lon": round(st.lon, COORD_DECIMALS),
            "lat": round(st.lat, COORD_DECIMALS),
            "lines": sorted(st.lines),
        }
        if sid in snapping:
            cand, shift = snapping[sid]
            entry["candidate_id"] = snap.candidates[cand].id
            entry["shift_m"] = round(shift, 1)
        stations.append(entry)
    lines = []
    for line in rail.lines:
        lines.append(
            {
                "ref": line.ref,
                "system": line.system,
                "stations": line.stations,
                "edges": [
                    {
                        "a": e.a,
                        "b": e.b,
                        "track_m": round(e.track_m, 1),
                        "fallback": e.fallback,
                        "path": [
                            [round(lo, COORD_DECIMALS), round(la, COORD_DECIMALS)]
                            for lo, la in e.path
                        ],
                    }
                    for e in line.edges
                ],
            }
        )
    return {"stations": stations, "lines": lines}


def layers_document(snap: Snapshot, rail: RailNetwork) -> dict[str, Any]:
    """Display layers as one GeoJSON FeatureCollection. Coordinates are rounded to 5 decimals."""
    features: list[dict[str, Any]] = []
    for poly in snap.water:
        simple = poly.simplify(SIMPLIFY_M)
        for geometry in _polygon_geojson(simple, snap.crs):
            features.append(
                {"type": "Feature", "properties": {"layer": "water"}, "geometry": geometry}
            )
    for lk in snap.links:
        if lk.road_class in DISPLAY_MAJOR and len(lk.coords) >= 2:
            features.append(
                {
                    "type": "Feature",
                    "properties": {"layer": "major_road", "road_class": lk.road_class},
                    "geometry": {"type": "LineString", "coordinates": wgs(lk.coords, snap.crs)},
                }
            )
    for z in snap.zones:
        ring = [
            [round(lo, COORD_DECIMALS), round(la, COORD_DECIMALS)]
            for la, lo in h3.cell_to_boundary(z.cell)
        ]
        ring.append(ring[0])
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "layer": "zone",
                    "id": z.id,
                    "population": round(z.population, 1),
                    "attraction": round(z.attraction, 3),
                },
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
        )
    for line in rail.lines:
        prefix = "ubahn" if line.system == "U" else "sbahn"
        for e in line.edges:
            features.append(
                {
                    "type": "Feature",
                    "properties": {"layer": f"{prefix}_line", "line": line.ref},
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [
                            [round(lo, COORD_DECIMALS), round(la, COORD_DECIMALS)]
                            for lo, la in e.path
                        ],
                    },
                }
            )
        for sid in line.stations:
            st = rail.stations[sid]
            features.append(
                {
                    "type": "Feature",
                    "properties": {"layer": f"{prefix}_station", "name": st.name, "line": line.ref},
                    "geometry": {
                        "type": "Point",
                        "coordinates": [
                            round(st.lon, COORD_DECIMALS),
                            round(st.lat, COORD_DECIMALS),
                        ],
                    },
                }
            )
    return {"type": "FeatureCollection", "features": features}


MAX_OUTPUT_BYTES = 20 * 1024 * 1024


def write_outputs(
    out_dir: Path, snap: Snapshot, rail: RailNetwork, snapping: Mapping[int, tuple[int, float]]
) -> dict[str, int]:
    """Write the three files with stable key order. Returns the byte size of each."""
    documents = {
        "snapshot.json": snapshot_document(snap),
        "rail.json": rail_document(rail, snap, snapping),
        "layers.geojson": layers_document(snap, rail),
    }
    sizes: dict[str, int] = {}
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, doc in documents.items():
        text = json.dumps(doc, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"
        (out_dir / name).write_text(text, encoding="utf-8", newline="\n")
        sizes[name] = len(text.encode("utf-8"))
    if sum(sizes.values()) > MAX_OUTPUT_BYTES:
        raise SnapshotError(f"outputs total {sum(sizes.values())} bytes, over 20 MB")
    return sizes


def run_default(city: City) -> int:
    """`metro build`: read data/raw/<city> and write data/<city>. Returns an exit code."""
    try:
        config = load_config(city.config_path)
        snap, rail, snapping, stats = build_snapshot(city, config)
        sizes = write_outputs(city.data_dir, snap, rail, snapping)
    except SnapshotError as exc:
        print(f"metro build: {exc}", file=sys.stderr)
        return 1
    for key, value in stats.items():
        print(f"{key}: {value}")
    for name, size in sizes.items():
        print(f"wrote {name}: {size} bytes")
    return 0
