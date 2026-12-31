"""Per-city settings (requirement 11). No city is named in the code except the default.

Each city has two files:

- `config/cities/<city>.yaml`: study area, map projection, population bounds for
  `metro validate`, the Kontur population source and the OSM rail route filters.
- `config/<city>.yaml`: model parameters, station aliases, road classes and attraction
  weights. Its SHA-256 is the config hash of an evolution run (requirement 8.7).

Paths follow the city name: `data/<city>/` holds the committed snapshot and manifest,
`data/raw/<city>/` the OSM downloads and `runs/<city>/` the evolution runs. The Kontur
file covers a whole country, so it is downloaded once into `data/raw/kontur/` and shared.
Optional `paths` in the city file (relative to the repository) set the evaluation report
(default runs/<city>/evaluation.json), the export folder (default web/public/data/<city>)
and the run config of `metro evolve` (default none: runs/<city>/seed-<seed>).
Optional `build` keys (default: off): `road_simplify_m` thins the stored road link geometry
(display only; link lengths are measured before) so that a large city's data stays under the
20 MB limit; `line_station_merge_m` joins stops of one name on one line within that distance.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pyproj import CRS
from pyproj.exceptions import CRSError

from metro.fetch import Bbox, OsmFilters, load_study_area

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CITY = "munich"
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
HDX_PACKAGE_API = "https://data.humdata.org/api/3/action/package_show?id="
KONTUR_RAW_DIR = Path("data") / "raw" / "kontur"
PATH_KEYS = ("evaluation_report", "web_data", "run_config")
BUILD_KEYS = ("road_simplify_m", "line_station_merge_m")


class CityError(ValueError):
    """A city config is missing or malformed."""


@dataclass(frozen=True)
class RailFilter:
    """Route relations of one rail system: an Overpass selector and the line refs kept.

    `station_networks` (optional, U-Bahn only) is a regex on the `network` tag of the
    station=subway nodes that the fetch step's study-area check uses (default: all of them).
    """

    relations: str
    refs: tuple[str, ...]
    station_networks: str | None = None


@dataclass(frozen=True)
class City:
    name: str
    display_name: str
    study_area: Bbox
    projection: str
    population_min: int
    population_max: int
    kontur_package: str
    kontur_prefix: str
    stop_networks: str
    subway: RailFilter
    sbahn: RailFilter
    evaluation_report: Path  # written by `metro evaluate`, read by `metro export`
    web_data: Path  # default output folder of `metro export`
    run_config: Path | None  # active run, seed and time limit of `metro evolve`, if any
    root: Path = ROOT
    # Douglas-Peucker tolerance in metres for stored road link geometry; None keeps every node.
    road_simplify_m: float | None = None
    # Stops of one name on one line within this many metres are one station; None: off.
    line_station_merge_m: float | None = None

    @property
    def city_path(self) -> Path:
        return self.root / "config" / "cities" / f"{self.name}.yaml"

    @property
    def config_path(self) -> Path:
        """Model parameters; its SHA-256 is the run's config hash."""
        return self.root / "config" / f"{self.name}.yaml"

    @property
    def data_dir(self) -> Path:
        return self.root / "data" / self.name

    @property
    def raw_dir(self) -> Path:
        return self.root / "data" / "raw" / self.name

    @property
    def population_dir(self) -> Path:
        return self.root / KONTUR_RAW_DIR

    @property
    def manifest_path(self) -> Path:
        return self.data_dir / "manifest.json"

    @property
    def snapshot_path(self) -> Path:
        return self.data_dir / "snapshot.json"

    @property
    def rail_path(self) -> Path:
        return self.data_dir / "rail.json"

    @property
    def layers_path(self) -> Path:
        return self.data_dir / "layers.geojson"

    @property
    def runs_dir(self) -> Path:
        return self.root / "runs" / self.name

    @property
    def hdx_package_url(self) -> str:
        return HDX_PACKAGE_API + self.kontur_package

    @property
    def osm_filters(self) -> OsmFilters:
        return OsmFilters(
            subway_relations=self.subway.relations,
            sbahn_relations=self.sbahn.relations,
            stop_networks=self.stop_networks,
            subway_station_networks=self.subway.station_networks,
        )

    def rail_sources(self) -> tuple[tuple[str, tuple[str, ...]], tuple[str, tuple[str, ...]]]:
        """(system, refs) for the U-Bahn and the S-Bahn, in the order build_rail reads them."""
        return (("U", self.subway.refs), ("S", self.sbahn.refs))


def available_cities(root: Path = ROOT) -> list[str]:
    """Names of the cities with a file in config/cities/."""
    return sorted(p.stem for p in (root / "config" / "cities").glob("*.yaml"))


def _mapping(value: Any, key: str, path: Path) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CityError(f"{path}: {key} must be a mapping")
    return value


def _text(value: Any, key: str, path: Path) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CityError(f"{path}: {key} must be a non-empty string")
    return value


def _positive(value: Any, key: str, path: Path) -> float | None:
    """An optional positive number; None when missing."""
    if value is None:
        return None
    if not isinstance(value, int | float) or isinstance(value, bool) or not value > 0:
        raise CityError(f"{path}: {key} must be a positive number")
    return float(value)


def _rail(value: Any, key: str, path: Path) -> RailFilter:
    doc = _mapping(value, key, path)
    refs = doc.get("refs")
    if not isinstance(refs, list) or not refs or not all(isinstance(r, str) for r in refs):
        raise CityError(f"{path}: {key}.refs must be a non-empty list of strings")
    if len(set(refs)) != len(refs):
        raise CityError(f"{path}: {key}.refs has duplicates")
    networks = doc.get("station_networks")
    if networks is not None:
        networks = _text(networks, f"{key}.station_networks", path)
        try:
            re.compile(networks)
        except re.error as exc:
            raise CityError(f"{path}: {key}.station_networks: {exc}") from exc
    return RailFilter(_text(doc.get("relations"), f"{key}.relations", path), tuple(refs), networks)


def load_city(name: str, root: Path = ROOT) -> City:
    """Read config/cities/<name>.yaml. Raises CityError when it is missing or malformed."""
    if not NAME_RE.match(name):
        raise CityError(f"invalid city name {name!r}")
    path = root / "config" / "cities" / f"{name}.yaml"
    if not path.is_file():
        known = ", ".join(available_cities(root)) or "none"
        raise CityError(f"{path}: not found (cities: {known})")
    try:
        doc = _mapping(yaml.safe_load(path.read_text(encoding="utf-8")), "top level", path)
        study = load_study_area(path)
    except (KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
        raise CityError(f"{path}: {exc!r}") from exc
    if not (study.south < study.north and study.west < study.east):
        raise CityError(f"{path}: study_area must have south < north and west < east")
    projection = _text(doc.get("projection"), "projection", path)
    try:
        crs = CRS.from_user_input(projection)
    except CRSError as exc:
        raise CityError(f"{path}: projection {projection!r}: {exc}") from exc
    if not crs.is_projected or crs.axis_info[0].unit_name != "metre":
        raise CityError(f"{path}: projection {projection!r} must be projected in metres")
    pop = _mapping(doc.get("population"), "population", path)
    pmin, pmax = pop.get("min"), pop.get("max")
    if not (isinstance(pmin, int) and isinstance(pmax, int) and 0 < pmin <= pmax):
        raise CityError(f"{path}: population needs integers 0 < min <= max")
    kontur = _mapping(doc.get("kontur"), "kontur", path)
    osm = _mapping(doc.get("osm"), "osm", path)
    paths = _mapping(doc.get("paths", {}), "paths", path)
    for key in paths:
        if key not in PATH_KEYS:
            raise CityError(f"{path}: unknown key paths.{key}")
    run_config = paths.get("run_config")
    build = _mapping(doc.get("build", {}), "build", path)
    for key in build:
        if key not in BUILD_KEYS:
            raise CityError(f"{path}: unknown key build.{key}")
    simplify = _positive(build.get("road_simplify_m"), "build.road_simplify_m", path)
    line_merge = _positive(build.get("line_station_merge_m"), "build.line_station_merge_m", path)
    city = City(
        name=name,
        display_name=_text(doc.get("display_name"), "display_name", path),
        study_area=study,
        projection=projection,
        population_min=pmin,
        population_max=pmax,
        kontur_package=_text(kontur.get("hdx_package"), "kontur.hdx_package", path),
        kontur_prefix=_text(kontur.get("file_prefix"), "kontur.file_prefix", path),
        stop_networks=_text(osm.get("stop_networks"), "osm.stop_networks", path),
        subway=_rail(osm.get("subway"), "osm.subway", path),
        sbahn=_rail(osm.get("sbahn"), "osm.sbahn", path),
        evaluation_report=root
        / _text(
            paths.get("evaluation_report", f"runs/{name}/evaluation.json"),
            "paths.evaluation_report",
            path,
        ),
        web_data=root
        / _text(paths.get("web_data", f"web/public/data/{name}"), "paths.web_data", path),
        run_config=None
        if run_config is None
        else root / _text(run_config, "paths.run_config", path),
        root=root,
        road_simplify_m=simplify,
        line_station_merge_m=line_merge,
    )
    _check_parameter_file(city)
    return city


def _check_parameter_file(city: City) -> None:
    """The parameter file must exist, and a study_area in it must equal the city file's."""
    path = city.config_path
    if not path.is_file():
        raise CityError(f"{path}: not found (model parameters of {city.name})")
    doc: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if isinstance(doc, dict) and "study_area" in doc:
        if load_study_area(path) != city.study_area:
            raise CityError(f"{path}: study_area differs from {city.city_path}")


def add_city_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--city",
        default=DEFAULT_CITY,
        choices=available_cities(),
        help=f"city in config/cities/ (default {DEFAULT_CITY})",
    )


def parse_city(prog: str, argv: Sequence[str]) -> City:
    """`--city NAME` and nothing else, for the commands without other options."""
    parser = argparse.ArgumentParser(prog=prog)
    add_city_argument(parser)
    args = parser.parse_args(list(argv))
    try:
        return load_city(args.city)
    except CityError as exc:
        parser.error(str(exc))
