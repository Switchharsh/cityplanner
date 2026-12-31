"""Download the raw source data for a city.

Every file is fetched with retries and cached by SHA-256 against a manifest.
Downloads go to a temporary file that is renamed only after validation, so a
partial or empty download is never cached. A source that fails or comes back
empty stops the run with an error. No substitute data is used.
"""

from __future__ import annotations

import gzip
import hashlib
import http.client
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:
    from metro.city import City

USER_AGENT = "MetroEvolver/0.1 (research prototype; open transit data, OSM and Kontur)"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OSM_LICENCE = "ODbL 1.0 (contains OpenStreetMap data, © OpenStreetMap contributors)"
KONTUR_LICENCE = "CC BY 4.0 (Kontur Population, via HDX)"

ATTEMPTS = 4
BACKOFF_BASE_S = 10.0
REQUEST_TIMEOUT_S = 900.0
CHUNK_BYTES = 1 << 20
STATION_SEARCH_MARGIN_DEG = 0.2
STATION_MARGIN_KM = 2.0
KM_PER_DEG_LAT = 111.32
GPKG_HEADER = b"SQLite format 3\x00"

Opener = Callable[[urllib.request.Request, float], IO[bytes]]
Sleeper = Callable[[float], None]


class FetchError(Exception):
    """A source could not be downloaded or returned no usable data."""

    def __init__(self, source: str, detail: str) -> None:
        super().__init__(f"{source}: {detail}")
        self.source = source
        self.detail = detail


def _urlopen(request: urllib.request.Request, timeout: float) -> IO[bytes]:
    response: IO[bytes] = urllib.request.urlopen(request, timeout=timeout)
    return response


@dataclass(frozen=True)
class Bbox:
    """A lat/lon box. Overpass expects the order south, west, north, east."""

    south: float
    west: float
    north: float
    east: float

    def as_overpass(self) -> str:
        return f"{self.south},{self.west},{self.north},{self.east}"

    def expanded(self, degrees: float) -> Bbox:
        return Bbox(
            south=self.south - degrees,
            west=self.west - degrees,
            north=self.north + degrees,
            east=self.east + degrees,
        )


@dataclass(frozen=True)
class Source:
    """One raw file. A query means an Overpass POST, otherwise a plain GET."""

    key: str
    filename: str
    url: str
    licence: str
    query: str | None = None


@dataclass(frozen=True)
class FileRecord:
    """One manifest entry for a raw file."""

    name: str
    source_url: str
    query: str | None
    download_date: str
    licence: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class OsmFilters:
    """City-specific parts of the Overpass queries (config/cities/<city>.yaml, key `osm`)."""

    subway_relations: str  # selector for U-Bahn route relations, without the box
    sbahn_relations: str  # selector for S-Bahn route relations, without the box
    stop_networks: str  # regex on the `network` tag of station nodes
    # Regex on the `network` tag of the station=subway nodes that the study-area check needs;
    # None checks every station=subway node. Set where other systems tagged station=subway
    # (fixed rail, other cities' metros) lie in the wider station box.
    subway_station_networks: str | None = None


def load_study_area(config_path: Path) -> Bbox:
    """Read the study area box from the `study_area` key of the city config."""
    config: Any = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    area = config["study_area"]
    return Bbox(
        south=float(area["south"]),
        west=float(area["west"]),
        north=float(area["north"]),
        east=float(area["east"]),
    )


def overpass_sources(study: Bbox, search: Bbox, filters: OsmFilters) -> list[Source]:
    """Return the Overpass queries. Stations use the wider search box."""
    b = study.as_overpass()
    s = search.as_overpass()
    roads = f"""(
  way["highway"~"^(motorway|trunk|primary|secondary|tertiary)(_link)?$"]({b});
);
(._;>;);
out body;"""
    subway = f"""{filters.subway_relations}({b});
(._;>;);
out body;"""
    sbahn = f"""{filters.sbahn_relations}({b});
(._;>;);
out body;"""
    stops = f"""(
  node["railway"~"^(station|halt|stop)$"]["station"~"^(subway|light_rail)$"]({s});
  node["railway"~"^(station|halt|stop)$"]["network"~"{filters.stop_networks}"]({s});
);
out body;"""
    landuse = f"""(
  way["landuse"~"^(commercial|retail|industrial)$"]({b});
  relation["landuse"~"^(commercial|retail|industrial)$"]({b});
  way["natural"="water"]({b});
  relation["natural"="water"]({b});
  way["waterway"="riverbank"]({b});
  relation["waterway"="riverbank"]({b});
);
(._;>;);
out body;"""
    poi = f"""(
  node["office"]({b});
  way["office"]({b});
  node["shop"]({b});
  way["shop"]({b});
  node["amenity"~"^(school|university|hospital)$"]({b});
  way["amenity"~"^(school|university|hospital)$"]({b});
);
out body center;"""
    bodies = [
        ("OSM stations", "osm_stops.json", stops),
        ("OSM roads", "osm_roads.json", roads),
        ("OSM subway lines", "osm_rail_subway.json", subway),
        ("OSM S-Bahn lines", "osm_rail_sbahn.json", sbahn),
        ("OSM land use and water", "osm_landuse.json", landuse),
        ("OSM points of interest", "osm_poi.json", poi),
    ]
    return [
        Source(key=key, filename=name, url=OVERPASS_URL, licence=OSM_LICENCE, query=_wrap(body))
        for key, name, body in bodies
    ]


def _wrap(body: str) -> str:
    return f"[out:json][timeout:900];\n{body}\n"


def required_bbox(points: Sequence[tuple[float, float]]) -> tuple[float, float, float, float]:
    """Return (south, west, north, east) of the points plus the station margin."""
    lats = [lat for lat, _ in points]
    lons = [lon for _, lon in points]
    centre_lat = (min(lats) + max(lats)) / 2
    dlat = STATION_MARGIN_KM / KM_PER_DEG_LAT
    dlon = STATION_MARGIN_KM / (KM_PER_DEG_LAT * math.cos(math.radians(centre_lat)))
    return (min(lats) - dlat, min(lons) - dlon, max(lats) + dlat, max(lons) + dlon)


def check_study_area(study: Bbox, points: Sequence[tuple[float, float]]) -> None:
    """Stop unless the study box holds every U-Bahn station with the margin."""
    source = "OSM subway stations"
    if not points:
        raise FetchError(source, "no U-Bahn stations returned, cannot check the study area")
    south, west, north, east = required_bbox(points)
    if study.south > south or study.west > west or study.north < north or study.east < east:
        raise FetchError(
            source,
            f"study area does not hold every U-Bahn station with a {STATION_MARGIN_KM:g} km "
            f"margin. Needed south={south:.4f} west={west:.4f} north={north:.4f} "
            f"east={east:.4f}; enlarge study_area in config/cities/<city>.yaml and record it "
            "in DECISIONS.md",
        )


def subway_station_points(
    data: dict[str, Any], networks: str | None = None
) -> list[tuple[float, float]]:
    """Return (lat, lon) of every node tagged station=subway.

    With `networks`, only nodes whose `network` tag fully matches that regex are returned.
    """
    pattern = None if networks is None else re.compile(networks)
    points: list[tuple[float, float]] = []
    for element in data.get("elements", []):
        tags = element.get("tags", {})
        if element.get("type") != "node" or tags.get("station") != "subway":
            continue
        if pattern is not None and not pattern.fullmatch(str(tags.get("network", ""))):
            continue
        points.append((float(element["lat"]), float(element["lon"])))
    return points


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _retryable(code: int) -> bool:
    return code == 429 or 500 <= code < 600


def _download(
    opener: Opener, request: urllib.request.Request, dest: Path, source: str, sleep: Sleeper
) -> None:
    """Write the response to dest. Retry network errors, 429 and 5xx with backoff."""
    last_error = ""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with opener(request, REQUEST_TIMEOUT_S) as response, dest.open("wb") as out:
                shutil.copyfileobj(response, out, CHUNK_BYTES)
            return
        except urllib.error.HTTPError as err:
            if not _retryable(err.code):
                raise FetchError(source, f"HTTP {err.code} {err.reason}") from err
            last_error = f"HTTP {err.code} {err.reason}"
        except urllib.error.URLError as err:
            last_error = f"network error: {err.reason}"
        except (TimeoutError, ConnectionError, http.client.HTTPException) as err:
            last_error = f"network error: {err!r}"
        if attempt < ATTEMPTS:
            sleep(BACKOFF_BASE_S * 2 ** (attempt - 1))
    raise FetchError(source, f"failed after {ATTEMPTS} attempts, last error: {last_error}")


def _check_overpass(source: str, path: Path) -> None:
    try:
        with path.open("rb") as handle:
            data: Any = json.load(handle)
    except ValueError as err:
        raise FetchError(source, f"response is not JSON: {err}") from err
    if not isinstance(data, dict):
        raise FetchError(source, "response is not a JSON object")
    remark = data.get("remark")
    if isinstance(remark, str) and any(
        word in remark.lower() for word in ("error", "timeout", "timed out")
    ):
        raise FetchError(source, f"Overpass reported a failure: {remark}")
    elements = data.get("elements")
    if not isinstance(elements, list) or not elements:
        raise FetchError(source, "Overpass returned no elements")


def _check_gpkg_gz(source: str, path: Path) -> None:
    try:
        with gzip.open(path, "rb") as handle:
            head = handle.read(len(GPKG_HEADER))
    except (OSError, EOFError) as err:
        raise FetchError(source, f"not a readable gzip file: {err}") from err
    if head != GPKG_HEADER:
        raise FetchError(source, "file is empty or not a GeoPackage (SQLite) file")


def _validate(source: Source, path: Path) -> None:
    if source.query is None:
        _check_gpkg_gz(source.key, path)
    else:
        _check_overpass(source.key, path)


def resolve_kontur(opener: Opener, sleep: Sleeper, package_url: str) -> Source:
    """Ask the HDX API for the newest .gpkg.gz download URL of a Kontur package."""
    source = "Kontur population (HDX)"
    request = urllib.request.Request(package_url, headers={"User-Agent": USER_AGENT})
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "package.json"
        _download(opener, request, path, source, sleep)
        try:
            package: Any = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as err:
            raise FetchError(source, f"HDX response is not JSON: {err}") from err
    if not isinstance(package, dict) or package.get("success") is not True:
        raise FetchError(source, "HDX package_show did not succeed")
    resources: list[dict[str, Any]] = package["result"]["resources"]
    candidates = [r for r in resources if str(r.get("url", "")).endswith(".gpkg.gz")]
    if not candidates:
        raise FetchError(source, "no .gpkg.gz resource in the HDX package")
    newest = max(candidates, key=lambda r: str(r.get("last_modified") or ""))
    url = str(newest["url"])
    filename = Path(urllib.parse.urlparse(url).path).name
    return Source(key=source, filename=filename, url=url, licence=KONTUR_LICENCE)


def _request(source: Source) -> urllib.request.Request:
    headers = {"User-Agent": USER_AGENT}
    if source.query is None:
        return urllib.request.Request(source.url, headers=headers)
    body = urllib.parse.urlencode({"data": source.query}).encode("utf-8")
    headers["Content-Type"] = "application/x-www-form-urlencoded"
    return urllib.request.Request(source.url, data=body, headers=headers, method="POST")


def load_manifest(path: Path) -> dict[str, FileRecord]:
    """Return manifest entries keyed by file name. A missing file gives no entries."""
    if not path.is_file():
        return {}
    data: Any = json.loads(path.read_text(encoding="utf-8"))
    return {entry["name"]: FileRecord(**entry) for entry in data["files"]}


def write_manifest(path: Path, records: Sequence[FileRecord], city: str) -> None:
    """Write the manifest through a temporary file so a crash never leaves it half written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "city": city,
        "files": [asdict(r) for r in sorted(records, key=lambda r: r.name)],
    }
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def obtain(
    source: Source,
    raw_dir: Path,
    previous: dict[str, FileRecord],
    *,
    opener: Opener,
    sleep: Sleeper,
    now: Callable[[], datetime],
) -> tuple[FileRecord, bool]:
    """Return (record, cached). A cache hit needs a matching SHA-256, URL and query."""
    path = raw_dir / source.filename
    old = previous.get(source.filename)
    if (
        old is not None
        and old.source_url == source.url
        and old.query == source.query
        and path.is_file()
        and sha256_file(path) == old.sha256
    ):
        return old, True
    tmp = path.with_name(path.name + ".part")
    try:
        _download(opener, _request(source), tmp, source.key, sleep)
        _validate(source, tmp)
        digest = sha256_file(tmp)
        size = tmp.stat().st_size
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    record = FileRecord(
        name=source.filename,
        source_url=source.url,
        query=source.query,
        download_date=now().isoformat(timespec="seconds"),
        licence=source.licence,
        sha256=digest,
        size_bytes=size,
    )
    return record, False


def fetch_city(
    study: Bbox,
    raw_dir: Path,
    manifest_path: Path,
    *,
    city: str,
    filters: OsmFilters,
    kontur_package_url: str,
    population_dir: Path | None = None,
    shared_manifests: Sequence[Path] = (),
    opener: Opener = _urlopen,
    sleep: Sleeper = time.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> list[tuple[FileRecord, bool]]:
    """Download every raw file. Stations come first so the study box is checked early.

    The Kontur file goes to `population_dir` (default `raw_dir`). It is a cache hit also when
    one of `shared_manifests` (other cities sharing that folder) lists it with a matching
    SHA-256, URL and query; its record is then copied with the original download date.
    """
    raw_dir.mkdir(parents=True, exist_ok=True)
    pop_dir = population_dir or raw_dir
    pop_dir.mkdir(parents=True, exist_ok=True)
    previous = load_manifest(manifest_path)
    search = study.expanded(STATION_SEARCH_MARGIN_DEG)
    overpass = overpass_sources(study, search, filters)
    results: dict[str, tuple[FileRecord, bool]] = {}

    def run(source: Source, folder: Path, known: dict[str, FileRecord]) -> FileRecord:
        record, cached = obtain(source, folder, known, opener=opener, sleep=sleep, now=now)
        results[source.filename] = (record, cached)
        write_manifest(manifest_path, [r for r, _ in results.values()], city)
        print(f"{'cached    ' if cached else 'downloaded'} {record.name} {record.size_bytes} B")
        return record

    stops = run(overpass[0], raw_dir, previous)
    stops_path = raw_dir / stops.name
    stops_data: Any = json.loads(stops_path.read_text(encoding="utf-8"))
    check_study_area(study, subway_station_points(stops_data, filters.subway_station_networks))

    for source in overpass[1:]:
        run(source, raw_dir, previous)
    kontur = resolve_kontur(opener, sleep, kontur_package_url)
    known = dict(previous)
    if kontur.filename not in known:
        for other in shared_manifests:
            record = load_manifest(other).get(kontur.filename)
            if record is not None and record.source_url == kontur.url:
                known[kontur.filename] = record
                break
    run(kontur, pop_dir, known)
    return [results[name] for name in sorted(results)]


def run_default(city: City) -> int:
    """`metro fetch`: download into data/raw/<city>, manifest in data/<city>. Returns exit code."""
    from metro.city import available_cities

    others = [
        city.root / "data" / name / "manifest.json"
        for name in available_cities(city.root)
        if name != city.name
    ]
    try:
        fetch_city(
            city.study_area,
            city.raw_dir,
            city.manifest_path,
            city=city.name,
            filters=city.osm_filters,
            kontur_package_url=city.hdx_package_url,
            population_dir=city.population_dir,
            shared_manifests=others,
        )
    except FetchError as err:
        print(f"metro fetch failed: {err}", file=sys.stderr)
        return 1
    return 0
