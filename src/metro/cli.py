"""Command-line entry point for the metro evolver.

`fetch`, `build`, `validate`, `evaluate`, `evolve`, `compare` and
`export` are implemented.
"""

from __future__ import annotations

import argparse
import sys

from metro import compare, evaluate, export, fetch, pipeline, snapshot, validate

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
    if rest:
        parser.error(f"unrecognized arguments: {' '.join(rest)}")
    if args.command == "fetch":
        return fetch.run_default()
    if args.command == "build":
        return snapshot.run_default()
    if args.command == "validate":
        return validate.run_default()
    if args.command == "evaluate":
        return evaluate.run_default()
    print(f"metro {args.command}: not implemented", file=sys.stderr)
    return 2
