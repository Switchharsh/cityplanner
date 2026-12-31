"""Extra unit tests for metro.genome, plus a test that it is isolated from the real network."""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np

import metro.genome
from metro.genome import CityInputs, genome_hash, join_lines, repair, transfer_stop


def _line_city() -> CityInputs:
    # Candidates on a 1 km grid, 6 x 6.
    g = np.arange(6, dtype=np.float64) * 1000.0
    xx, yy = np.meshgrid(g, g)
    cand = np.column_stack([xx.ravel(), yy.ravel()])
    zones = cand[::7].copy()
    n = zones.shape[0]
    trips = np.ones((n, n)) - np.eye(n)
    return CityInputs(
        candidate_xy=cand,
        zone_xy=zones,
        zone_weight=trips.sum(axis=0) + trips.sum(axis=1),
        trips=trips,
        cover_radius_m=600.0,
    )


CITY = _line_city()


def test_join_lines_joins_two_lines_sharing_an_end() -> None:
    net = [[0, 1, 2], [4, 3, 2]]
    out = join_lines(net, CITY, np.random.default_rng(0))
    assert net == [[0, 1, 2], [4, 3, 2]]
    assert len(out) == 1
    assert out[0] in ([0, 1, 2, 3, 4], [4, 3, 2, 1, 0])


def test_transfer_stop_creates_a_shared_station() -> None:
    # Row 0 and row 1 are 1 km apart, so every stop has another line's stop nearby.
    net = [[0, 1, 2, 3], [6, 7, 8, 9]]
    out = transfer_stop(net, CITY, np.random.default_rng(1))
    assert set(out[0]) & set(out[1])


def test_repair_cuts_long_gaps_and_keeps_the_longer_part() -> None:
    # 2 -> 30 is about 5.4 km, so the line is cut there; [30, 31, 32, 33] is longer.
    out = repair([[0, 1, 2, 30, 31, 32, 33]], CITY, 1e9, 4, lambda net: 0.0)
    assert out == [[30, 31, 32, 33]]
    assert genome_hash(out) == genome_hash([[33, 32, 31, 30]])


def test_genome_module_never_touches_the_real_network() -> None:
    source = Path(metro.genome.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    forbidden = {"metro.evaluate", "metro.snapshot", "metro.fetch"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name not in forbidden, alias.name
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert mod not in forbidden, mod
            if mod == "metro":
                names = {f"metro.{a.name}" for a in node.names}
                assert not names & forbidden, names
        elif isinstance(node, ast.Call):
            f = node.func
            name = (
                f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            )
            assert name not in {"open", "read_text", "Path"}, name
    assert "open(" not in source
    assert "read_text" not in source
    assert "Path(" not in source
