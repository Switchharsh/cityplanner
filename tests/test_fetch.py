"""Tests for the download step. No test touches the network: every request goes to a fake opener."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import math
import urllib.error
import urllib.request
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from typing import IO, Any

import pytest

from metro import fetch
from metro.fetch import Bbox, FetchError, FileRecord, OsmFilters, Source

FIXED_NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
STUDY = Bbox(south=48.06, west=11.36, north=48.25, east=11.73)
FILTERS = OsmFilters(
    subway_relations='relation["route"="subway"]',
    sbahn_relations='relation["route"~"^(train|light_rail)$"]["ref"~"^S[0-9]+$"]',
    stop_networks="MVV|S-Bahn|U-Bahn",
)
HDX_PACKAGE_URL = "https://example.test/api/package_show?id=kontur-population-test"
CITY_ARGS: dict[str, Any] = {
    "city": "testcity",
    "filters": FILTERS,
    "kontur_package_url": HDX_PACKAGE_URL,
}
OVERPASS_OK = (
    b'{"elements":[{"type":"node","id":1,"lat":48.13,"lon":11.50,"tags":{"station":"subway"}}]}'
)
OVERPASS_EMPTY = b'{"version":0.6,"elements":[]}'
OVERPASS_REMARK = (
    b'{"elements":[{"type":"node","id":1,"lat":48.13,"lon":11.50}],'
    b'"remark":"runtime error: Query timed out in \\"query\\" after 900 seconds"}'
)
KONTUR_URL = "https://example.test/kontur_population_DE_20261201.gpkg.gz"
KONTUR_GZ = gzip.compress(b"SQLite format 3\x00" + b"\x00" * 200)
HDX_JSON = json.dumps(
    {
        "success": True,
        "result": {
            "resources": [
                {"url": "https://example.test/kontur_old.gpkg.gz", "last_modified": "2022-06-30"},
                {"url": KONTUR_URL, "last_modified": "2026-12-06"},
                {"url": "https://example.test/readme.txt", "last_modified": "2027-01-01"},
            ]
        },
    }
).encode("utf-8")

Reply = bytes | BaseException


class FakeOpener:
    """Returns queued replies in order. Raises if a request is not expected."""

    def __init__(self, replies: list[Reply]) -> None:
        self.replies = list(replies)
        self.requests: list[urllib.request.Request] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> IO[bytes]:
        self.requests.append(request)
        if not self.replies:
            raise AssertionError(f"unexpected request to {request.full_url}")
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return io.BytesIO(reply)


class RoutingOpener:
    """Answers each known URL with fixed content, for the whole-city run."""

    def __init__(self) -> None:
        self.urls: list[str] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> IO[bytes]:
        url = request.full_url
        self.urls.append(url)
        if url == HDX_PACKAGE_URL:
            return io.BytesIO(HDX_JSON)
        if url == KONTUR_URL:
            return io.BytesIO(KONTUR_GZ)
        if url == fetch.OVERPASS_URL:
            return io.BytesIO(OVERPASS_OK)
        raise AssertionError(f"unexpected url {url}")


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://example.test", code, "reason", Message(), None)


def overpass_source(name: str = "osm_test.json") -> Source:
    return Source(
        key="OSM test",
        filename=name,
        url=fetch.OVERPASS_URL,
        licence=fetch.OSM_LICENCE,
        query="[out:json];node(48.06,11.36,48.25,11.73);out;",
    )


def obtain(
    source: Source,
    raw_dir: Path,
    opener: FakeOpener,
    sleeps: list[float],
    previous: dict[str, FileRecord] | None = None,
) -> tuple[FileRecord, bool]:
    return fetch.obtain(
        source,
        raw_dir,
        previous or {},
        opener=opener,
        sleep=sleeps.append,
        now=lambda: FIXED_NOW,
    )


def test_network_errors_are_retried_then_succeed(tmp_path: Path) -> None:
    opener = FakeOpener([http_error(503), urllib.error.URLError("connection reset"), OVERPASS_OK])
    sleeps: list[float] = []

    record, cached = obtain(overpass_source(), tmp_path, opener, sleeps)

    assert cached is False
    assert len(opener.requests) == 3
    assert sleeps == [10.0, 20.0]
    assert (tmp_path / "osm_test.json").read_bytes() == OVERPASS_OK
    assert not list(tmp_path.glob("*.part"))
    assert record.size_bytes == len(OVERPASS_OK)


def test_rate_limit_is_retried(tmp_path: Path) -> None:
    opener = FakeOpener([http_error(429), OVERPASS_OK])
    sleeps: list[float] = []

    obtain(overpass_source(), tmp_path, opener, sleeps)

    assert len(opener.requests) == 2
    assert sleeps == [10.0]


def test_exhausted_retries_name_the_source_and_cache_nothing(tmp_path: Path) -> None:
    opener = FakeOpener([urllib.error.URLError("refused")] * fetch.ATTEMPTS)
    sleeps: list[float] = []

    with pytest.raises(FetchError, match="OSM test") as info:
        obtain(overpass_source(), tmp_path, opener, sleeps)

    assert "refused" in str(info.value)
    assert len(opener.requests) == fetch.ATTEMPTS
    assert sleeps == [10.0, 20.0, 40.0]
    assert list(tmp_path.iterdir()) == []


def test_client_error_is_not_retried(tmp_path: Path) -> None:
    opener = FakeOpener([http_error(404)])
    sleeps: list[float] = []

    with pytest.raises(FetchError, match="HTTP 404"):
        obtain(overpass_source(), tmp_path, opener, sleeps)

    assert len(opener.requests) == 1
    assert sleeps == []


@pytest.mark.parametrize("reply", [OVERPASS_EMPTY, OVERPASS_REMARK])
def test_empty_or_failed_overpass_result_raises_and_caches_nothing(
    tmp_path: Path, reply: bytes
) -> None:
    opener = FakeOpener([reply])

    with pytest.raises(FetchError, match="OSM test"):
        obtain(overpass_source(), tmp_path, opener, [])

    assert list(tmp_path.iterdir()) == []


def test_overpass_remark_names_the_timeout(tmp_path: Path) -> None:
    with pytest.raises(FetchError, match="timed out"):
        obtain(overpass_source(), tmp_path, FakeOpener([OVERPASS_REMARK]), [])


def test_cache_hit_does_not_request_again(tmp_path: Path) -> None:
    opener = FakeOpener([OVERPASS_OK])
    first, _ = obtain(overpass_source(), tmp_path, opener, [])

    second_opener = FakeOpener([])
    second, cached = obtain(
        overpass_source(), tmp_path, second_opener, [], previous={first.name: first}
    )

    assert cached is True
    assert second_opener.requests == []
    assert second == first
    assert second.download_date == first.download_date


def test_checksum_mismatch_triggers_redownload(tmp_path: Path) -> None:
    (tmp_path / "osm_test.json").write_bytes(b"corrupted")
    stale = FileRecord(
        name="osm_test.json",
        source_url=fetch.OVERPASS_URL,
        query=overpass_source().query,
        download_date="2025-01-01T00:00:00+00:00",
        licence=fetch.OSM_LICENCE,
        sha256=hashlib.sha256(OVERPASS_OK).hexdigest(),
        size_bytes=len(OVERPASS_OK),
    )
    opener = FakeOpener([OVERPASS_OK])

    record, cached = obtain(overpass_source(), tmp_path, opener, [], previous={stale.name: stale})

    assert cached is False
    assert len(opener.requests) == 1
    assert (tmp_path / "osm_test.json").read_bytes() == OVERPASS_OK
    assert record.download_date == FIXED_NOW.isoformat(timespec="seconds")


def test_manifest_entry_has_required_fields(tmp_path: Path) -> None:
    record, _ = obtain(overpass_source(), tmp_path, FakeOpener([OVERPASS_OK]), [])
    manifest = tmp_path / "manifest.json"

    fetch.write_manifest(manifest, [record], "testcity")
    entry = json.loads(manifest.read_text(encoding="utf-8"))["files"][0]

    assert set(entry) == {
        "name",
        "source_url",
        "query",
        "download_date",
        "licence",
        "sha256",
        "size_bytes",
    }
    assert entry["name"] == "osm_test.json"
    assert entry["source_url"] == fetch.OVERPASS_URL
    assert "out:json" in entry["query"]
    assert entry["download_date"] == "2026-01-02T03:04:05+00:00"
    assert "ODbL" in entry["licence"]
    assert entry["sha256"] == hashlib.sha256(OVERPASS_OK).hexdigest()
    assert entry["size_bytes"] == len(OVERPASS_OK)
    assert fetch.load_manifest(manifest) == {"osm_test.json": record}


def test_empty_kontur_file_is_rejected(tmp_path: Path) -> None:
    source = Source(
        key="Kontur test",
        filename="kontur.gpkg.gz",
        url=KONTUR_URL,
        licence=fetch.KONTUR_LICENCE,
    )

    with pytest.raises(FetchError, match="Kontur test"):
        obtain(source, tmp_path, FakeOpener([gzip.compress(b"")]), [])

    assert list(tmp_path.iterdir()) == []


def test_resolve_kontur_picks_newest_gpkg_gz(tmp_path: Path) -> None:
    source = fetch.resolve_kontur(FakeOpener([HDX_JSON]), lambda _: None, HDX_PACKAGE_URL)

    assert source.url == KONTUR_URL
    assert source.filename == "kontur_population_DE_20261201.gpkg.gz"


def test_resolve_kontur_fails_without_a_gpkg_resource() -> None:
    package = json.dumps({"success": True, "result": {"resources": []}}).encode()

    with pytest.raises(FetchError, match="no .gpkg.gz"):
        fetch.resolve_kontur(FakeOpener([package]), lambda _: None, HDX_PACKAGE_URL)


def test_check_study_area_accepts_stations_inside_margin() -> None:
    fetch.check_study_area(STUDY, [(48.13, 11.50), (48.20, 11.60)])


def test_check_study_area_rejects_station_near_the_edge() -> None:
    with pytest.raises(FetchError, match="study area"):
        fetch.check_study_area(STUDY, [(48.13, 11.50), (48.13, 11.30)])


def test_check_study_area_rejects_missing_stations() -> None:
    with pytest.raises(FetchError, match="no U-Bahn stations"):
        fetch.check_study_area(STUDY, [])


def test_subway_station_points_keeps_only_subway_nodes() -> None:
    data: dict[str, Any] = {
        "elements": [
            {"type": "node", "lat": 48.1, "lon": 11.5, "tags": {"station": "subway"}},
            {"type": "node", "lat": 48.2, "lon": 11.6, "tags": {"network": "MVV"}},
        ]
    }

    assert fetch.subway_station_points(data) == [(48.1, 11.5)]


def test_fetch_city_writes_manifest_and_skips_cached_files_next_time(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    manifest = tmp_path / "manifest.json"
    first = RoutingOpener()

    results = fetch.fetch_city(
        STUDY,
        raw,
        manifest,
        **CITY_ARGS,
        opener=first,
        sleep=lambda _: None,
        now=lambda: FIXED_NOW,
    )

    assert len(results) == 7
    assert all(not cached for _, cached in results)
    assert {r.name for r, _ in results} == {
        "osm_stops.json",
        "osm_roads.json",
        "osm_rail_subway.json",
        "osm_rail_sbahn.json",
        "osm_landuse.json",
        "osm_poi.json",
        "kontur_population_DE_20261201.gpkg.gz",
    }
    assert len(json.loads(manifest.read_text(encoding="utf-8"))["files"]) == 7

    second = RoutingOpener()
    results_again = fetch.fetch_city(
        STUDY,
        raw,
        manifest,
        **CITY_ARGS,
        opener=second,
        sleep=lambda _: None,
        now=lambda: datetime(2030, 1, 1, tzinfo=UTC),
    )

    assert all(cached for _, cached in results_again)
    assert second.urls == [HDX_PACKAGE_URL]


def test_fetch_city_stops_when_study_area_misses_a_station(tmp_path: Path) -> None:
    class FarStationOpener(RoutingOpener):
        def __call__(self, request: urllib.request.Request, timeout: float) -> IO[bytes]:
            if request.full_url == fetch.OVERPASS_URL:
                self.urls.append(request.full_url)
                far = b'{"elements":[{"type":"node","id":2,"lat":48.13,"lon":11.00,'
                return io.BytesIO(far + b'"tags":{"station":"subway"}}]}')
            return super().__call__(request, timeout)

    opener = FarStationOpener()
    with pytest.raises(FetchError, match="enlarge study_area"):
        fetch.fetch_city(
            STUDY,
            tmp_path / "raw",
            tmp_path / "manifest.json",
            **CITY_ARGS,
            opener=opener,
            sleep=lambda _: None,
        )
    assert opener.urls == [fetch.OVERPASS_URL]


def test_overpass_queries_use_study_box_and_wider_station_box() -> None:
    search = STUDY.expanded(fetch.STATION_SEARCH_MARGIN_DEG)
    sources = {s.filename: s for s in fetch.overpass_sources(STUDY, search, FILTERS)}

    assert set(sources) == {
        "osm_stops.json",
        "osm_roads.json",
        "osm_rail_subway.json",
        "osm_rail_sbahn.json",
        "osm_landuse.json",
        "osm_poi.json",
    }
    assert search.as_overpass() in (sources["osm_stops.json"].query or "")
    assert STUDY.as_overpass() in (sources["osm_roads.json"].query or "")
    assert "S[0-9]" in (sources["osm_rail_sbahn.json"].query or "")


def test_study_area_is_read_from_config(tmp_path: Path) -> None:
    config = tmp_path / "city.yaml"
    config.write_text(
        "study_area:\n  south: 1.0\n  west: 2.0\n  north: 3.0\n  east: 4.0\n", encoding="utf-8"
    )

    assert fetch.load_study_area(config) == Bbox(south=1.0, west=2.0, north=3.0, east=4.0)


def test_required_bbox_adds_margin_in_km() -> None:
    south, west, north, east = fetch.required_bbox([(48.0, 11.0), (49.0, 12.0)])
    centre = math.radians(48.5)

    assert south == pytest.approx(48.0 - 2.0 / 111.32)
    assert north == pytest.approx(49.0 + 2.0 / 111.32)
    assert west == pytest.approx(11.0 - 2.0 / (111.32 * math.cos(centre)))
    assert east == pytest.approx(12.0 + 2.0 / (111.32 * math.cos(centre)))
