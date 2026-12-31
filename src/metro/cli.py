"""Command-line entry point for the metro evolver.

`fetch` is implemented. Every other subcommand is a placeholder until its stage is built.
"""

from __future__ import annotations

import argparse
import sys

from metro import fetch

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
        subparsers.add_parser(name, help=f"{name} (not implemented yet)")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run a subcommand. Returns 2 for placeholder subcommands."""
    args = build_parser().parse_args(argv)
    if args.command == "fetch":
        return fetch.run_default()
    print(f"metro {args.command}: not implemented", file=sys.stderr)
    return 2
