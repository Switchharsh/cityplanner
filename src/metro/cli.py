"""Command-line entry point for the metro evolver.

`fetch`, `build`, `validate`, `evaluate`, `evolve`, `compare` and
`export` are implemented. Each takes `--city NAME` (a file in config/cities/, default munich).
"""

from __future__ import annotations

import argparse
import sys

from metro import compare, evaluate, export, fetch, pipeline, snapshot, validate
from metro.city import parse_city

COMMANDS: tuple[str, ...] = (
    "fetch",
    "build",
    "validate",
    "evaluate",
    "evolve",
    "compare",
    "export",
)


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser with one subcommand per pipeline step."""
    parser = argparse.ArgumentParser(prog="metro", description="Metro Evolver")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in COMMANDS:
        subparsers.add_parser(name, help=name, add_help=name not in ("evolve", "compare", "export"))
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run a subcommand. Returns 2 for placeholder subcommands."""
    parser = build_parser()
    args, rest = parser.parse_known_args(argv)
    if args.command == "evolve":
        return pipeline.run_default(rest)  # evolve parses its own options
    if args.command == "compare":
        return compare.run_default(rest)
    if args.command == "export":
        return export.run_default(rest)
    city = parse_city(f"metro {args.command}", rest)  # --city only; anything else is an error
    if args.command == "fetch":
        return fetch.run_default(city)
    if args.command == "build":
        return snapshot.run_default(city)
    if args.command == "validate":
        return validate.run_default(city)
    if args.command == "evaluate":
        return evaluate.run_default(city)
    print(f"metro {args.command}: not implemented", file=sys.stderr)
    return 2
