"""Spread over the seeds of one city, and the published champion (requirement 11.5).

`python -m metro.seeds --city NAME --out runs/<city>/seeds.json RUN_DIR...` reads each run's
`comparison.json` and writes the spread of the champions' CPU full evaluation (perceived
travel time, `full.champion.fitness_min`, lower is better) with the overlap per seed. The
published champion is the seed with the lowest full fitness; ties go to the lower seed. The
command prints that run folder on stdout, so a script can export it.

Each comparison.json must belong to the run's current champion and to the current config
and snapshot; otherwise the command stops, because the spread would mix old and new results.
`metro export --seeds runs/<city>/seeds.json` copies the spread into summary.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from metro.city import CityError, add_city_argument, load_city
from metro.compare import OUTPUT_JSON as COMPARISON
from metro.compare import latest_champion
from metro.evolve import STATE_FILE

SCHEMA_VERSION = 1
OVERLAP_KEYS = ("real_stations_matched", "evolved_stations_matched", "evolved_track_near_real")
METRIC = "CPU full evaluation of each seed's champion: perceived travel time in minutes"


class SeedsError(ValueError):
    """A run cannot be part of the spread."""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _run_id(run_dir: Path) -> str:
    return "/".join(run_dir.resolve().parts[-2:])


def seed_entry(run_dir: Path, hashes: Mapping[str, str]) -> dict[str, Any]:
    """One seed: its champion's full fitness and overlap. Raises SeedsError if stale."""
    state_path, comp_path = run_dir / STATE_FILE, run_dir / COMPARISON
    for p in (state_path, comp_path):
        if not p.exists():
            raise SeedsError(f"{p}: missing")
    state, comp = _read(state_path), _read(comp_path)
    for key, value in hashes.items():
        if state.get(key) != value or comp.get(key) != value:
            raise SeedsError(f"{run_dir}: {key} differs from the current files")
    champ = latest_champion(run_dir)
    if comp["champion"]["hash"] != champ["hash"]:
        raise SeedsError(
            f"{comp_path} is for the champion of generation {comp['champion']['generation']}, "
            f"not the current one of generation {champ['generation']} (run metro compare)"
        )
    return {
        "seed": int(state["seed"]),
        "run": _run_id(run_dir),
        "generation": int(state["generation"]),
        "champion_generation": int(champ["generation"]),
        "champion_hash": str(champ["hash"]),
        "fitness_min": float(comp["full"]["champion"]["fitness_min"]),
        "champion_wins_full": bool(comp["champion_wins_full"]),
        "overlap": {k: float(comp["overlap"][k]) for k in OVERLAP_KEYS},
    }


def spread(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The seeds.json body (without city and schema_version) for these seeds."""
    if not entries:
        raise SeedsError("no seeds")
    seeds = sorted((dict(e) for e in entries), key=lambda e: e["seed"])
    if len({e["seed"] for e in seeds}) != len(seeds):
        raise SeedsError("the same seed appears twice")
    best = min(seeds, key=lambda e: (e["fitness_min"], e["seed"]))
    fits = [e["fitness_min"] for e in seeds]
    return {
        "metric": METRIC,
        "published_seed": best["seed"],
        "published_run": best["run"],
        "fitness_min": {
            "min": min(fits),
            "median": statistics.median(fits),
            "max": max(fits),
        },
        "seeds": seeds,
    }


def run_default(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m metro.seeds", description=__doc__.split("\n")[0])
    add_city_argument(p)
    p.add_argument("--out", type=Path, default=None, help="default runs/<city>/seeds.json")
    p.add_argument("run_dirs", type=Path, nargs="+", help="run folders, one per seed")
    args = p.parse_args(list(argv) if argv is not None else None)
    try:
        city = load_city(args.city)
    except CityError as exc:
        p.error(str(exc))
    hashes = {
        "config_hash": _sha256(city.config_path),
        "snapshot_hash": _sha256(city.snapshot_path),
    }
    try:
        body = spread([seed_entry(d, hashes) for d in args.run_dirs])
    except SeedsError as exc:
        print(f"metro.seeds: {exc}", file=sys.stderr)
        return 1
    out: Path = args.out or city.runs_dir / "seeds.json"
    doc = {"schema_version": SCHEMA_VERSION, "city": city.name, **hashes, **body}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    best = next(d for d in args.run_dirs if _run_id(d) == body["published_run"])
    f = body["fitness_min"]
    print(
        f"metro.seeds: {len(body['seeds'])} seeds, full fitness min {f['min']:.4f} median "
        f"{f['median']:.4f} max {f['max']:.4f}; published seed {body['published_seed']}",
        file=sys.stderr,
    )
    print(best)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_default())
