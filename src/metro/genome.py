"""Encoding of a candidate metro network as a genome (design section 7).

A genome is a list of lines; each line is an ordered list of distinct candidate ids.
This module only sees a `CityInputs` object, the budget, the line limit and a cost
callable. It never reads files and never sees the real U-Bahn network.

Repair choice for gaps over `MAX_SPACING_M`: the line is cut at every such gap and the
longest piece (most stops; the first one on ties) is kept.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

MIN_STOPS = 3
MIN_SPACING_M = 500.0
MAX_SPACING_M = 3000.0

# Typical spacing used when placing new stops along a path.
_NEW_SPACING_RANGE_M = (700.0, 1500.0)
# Radius searched when moving a stop or forming a transfer.
_NEARBY_M = 1000.0
_LINE_TRIES = 20
_GREEDY_SHARE = 0.1

Network = list[list[int]]
CostFn = Callable[[Network], float]
Mutation = Callable[[Network, "CityInputs", np.random.Generator], Network]


@dataclass(frozen=True, eq=False)
class CityInputs:
    """Everything the evolver may know about the city. There is no U-Bahn field.

    candidate_xy: (m, 2) station candidate positions in metres.
    zone_xy: (n, 2) zone centroids in metres.
    zone_weight: (n,) production plus attraction per zone.
    trips: (n, n) trip matrix.
    cover_radius_m: a zone counts as covered if a stop is within this distance.
    """

    candidate_xy: NDArray[np.float64]
    zone_xy: NDArray[np.float64]
    zone_weight: NDArray[np.float64]
    trips: NDArray[np.float64]
    cover_radius_m: float


# ---------------------------------------------------------------------------
# helpers


def _copy(net: Sequence[Sequence[int]]) -> Network:
    return [[int(c) for c in line] for line in net]


def _dist(city: CityInputs, a: int, b: int) -> float:
    d = city.candidate_xy[a] - city.candidate_xy[b]
    return float(np.hypot(d[0], d[1]))


def _gaps(city: CityInputs, line: Sequence[int]) -> NDArray[np.float64]:
    xy = city.candidate_xy[list(line)]
    gaps: NDArray[np.float64] = np.hypot(*np.diff(xy, axis=0).T)
    return gaps


def _covered_weight(city: CityInputs, stops: Sequence[int]) -> float:
    ids = sorted({int(s) for s in stops})
    if not ids or city.zone_xy.shape[0] == 0:
        return 0.0
    diff = city.zone_xy[:, None, :] - city.candidate_xy[ids][None, :, :]
    d2 = np.einsum("ijk,ijk->ij", diff, diff)
    mask = np.any(d2 <= city.cover_radius_m**2, axis=1)
    return float(city.zone_weight[mask].sum())


def _net_stops(net: Sequence[Sequence[int]]) -> list[int]:
    return [c for line in net for c in line]


def _nearest(city: CityInputs, xy: NDArray[np.float64], exclude: Sequence[int] = ()) -> int | None:
    d2 = np.sum((city.candidate_xy - xy) ** 2, axis=1)
    if exclude:
        d2 = d2.copy()
        d2[list(exclude)] = np.inf
    i = int(np.argmin(d2))
    return None if not np.isfinite(d2[i]) else i


def _within(
    city: CityInputs, xy: NDArray[np.float64], lo: float, hi: float, exclude: Sequence[int]
) -> NDArray[np.int64]:
    d = np.hypot(*(city.candidate_xy - xy).T)
    ok = (d >= lo) & (d <= hi)
    if exclude:
        ok[list(exclude)] = False
    idx: NDArray[np.int64] = np.flatnonzero(ok).astype(np.int64)
    return idx


def _clean_line(line: Sequence[int], city: CityInputs) -> list[int]:
    """Dedupe, enforce spacing, cut at long gaps. Result may be shorter than MIN_STOPS."""
    m = city.candidate_xy.shape[0]
    seen: set[int] = set()
    kept: list[int] = []
    for c in line:
        c = int(c)
        if c < 0 or c >= m or c in seen:
            continue
        seen.add(c)
        if kept and _dist(city, kept[-1], c) < MIN_SPACING_M:
            continue
        kept.append(c)
    if len(kept) < 2:
        return kept
    pieces: list[list[int]] = [[kept[0]]]
    for prev, c in zip(kept, kept[1:], strict=False):
        if _dist(city, prev, c) > MAX_SPACING_M:
            pieces.append([c])
        else:
            pieces[-1].append(c)
    best = pieces[0]
    for p in pieces[1:]:
        if len(p) > len(best):
            best = p
    return best


def _line_valid(line: Sequence[int], city: CityInputs) -> bool:
    m = city.candidate_xy.shape[0]
    if len(line) < MIN_STOPS or len(set(line)) != len(line):
        return False
    if not all(type(c) is int and 0 <= c < m for c in line):
        return False
    gaps = _gaps(city, line)
    return bool(np.all(gaps >= MIN_SPACING_M) and np.all(gaps <= MAX_SPACING_M))


def _path_line(
    city: CityInputs, waypoints: Sequence[NDArray[np.float64]], rng: np.random.Generator
) -> list[int]:
    """Stops along a polyline, snapped to the nearest candidates and cleaned."""
    spacing = float(rng.uniform(*_NEW_SPACING_RANGE_M))
    raw: list[int] = []
    for a, b in zip(waypoints, waypoints[1:], strict=False):
        length = float(np.hypot(*(b - a)))
        n = max(1, int(round(length / spacing)))
        for t in np.linspace(0.0, 1.0, n + 1):
            c = _nearest(city, a + t * (b - a))
            if c is not None and (not raw or raw[-1] != c):
                raw.append(c)
    return _clean_line(raw, city)


def _zone_probs(city: CityInputs) -> NDArray[np.float64]:
    w = np.clip(np.asarray(city.zone_weight, dtype=np.float64), 0.0, None)
    total = float(w.sum())
    if total <= 0:
        return np.full(w.shape[0], 1.0 / w.shape[0])
    probs: NDArray[np.float64] = w / total
    return probs


def _random_line(city: CityInputs, rng: np.random.Generator) -> list[int] | None:
    n = city.zone_xy.shape[0]
    if n < 2 or city.candidate_xy.shape[0] < MIN_STOPS:
        return None
    probs = _zone_probs(city)
    if np.count_nonzero(probs) < 2:
        probs = np.full(n, 1.0 / n)
    for _ in range(_LINE_TRIES):
        i, j = (int(v) for v in rng.choice(n, size=2, replace=False, p=probs))
        line = _path_line(city, [city.zone_xy[i], city.zone_xy[j]], rng)
        if len(line) >= MIN_STOPS:
            return line
    return None


def _top_pairs(city: CityInputs, k: int) -> list[tuple[int, int]]:
    t = np.asarray(city.trips, dtype=np.float64)
    sym = t + t.T
    iu, ju = np.triu_indices(sym.shape[0], k=1)
    vals = sym[iu, ju]
    order = np.argsort(-vals, kind="stable")[:k]
    return [(int(iu[o]), int(ju[o])) for o in order]


def _greedy_network(
    city: CityInputs, rng: np.random.Generator, budget: float, max_lines: int, cost: CostFn
) -> Network:
    net: Network = []
    for i, j in _top_pairs(city, 4 * max_lines + 4):
        if len(net) >= max_lines:
            break
        line = _path_line(city, [city.zone_xy[i], city.zone_xy[j]], rng)
        if len(line) >= MIN_STOPS:
            net.append(line)
    return repair(net, city, budget, max_lines, cost)


# ---------------------------------------------------------------------------
# public API


def random_network(
    city: CityInputs, rng: np.random.Generator, budget: float, max_lines: int, cost: CostFn
) -> Network:
    """One random network of lines between demand-weighted zones, repaired."""
    if max_lines <= 0:
        return []
    k = int(rng.integers(1, max_lines + 1))
    net: Network = []
    for _ in range(k):
        line = _random_line(city, rng)
        if line is not None:
            net.append(line)
    return repair(net, city, budget, max_lines, cost)


def initial_population(
    city: CityInputs,
    rng: np.random.Generator,
    size: int,
    budget: float,
    max_lines: int,
    cost: CostFn,
) -> list[Network]:
    """`size` repaired networks; about 10% are greedy networks on the top demand pairs."""
    n_greedy = int(round(size * _GREEDY_SHARE))
    pop = [_greedy_network(city, rng, budget, max_lines, cost) for _ in range(n_greedy)]
    pop += [random_network(city, rng, budget, max_lines, cost) for _ in range(size - n_greedy)]
    return pop


def is_valid(
    net: Sequence[Sequence[int]], city: CityInputs, budget: float, max_lines: int, cost: CostFn
) -> bool:
    if len(net) > max_lines:
        return False
    if not all(_line_valid(line, city) for line in net):
        return False
    return cost([list(line) for line in net]) <= budget


def repair(
    net: Sequence[Sequence[int]], city: CityInputs, budget: float, max_lines: int, cost: CostFn
) -> Network:
    """Turn any network into a valid one. Deterministic, idempotent, no-op on valid input."""
    lines = [_clean_line(line, city) for line in net]
    lines = [line for line in lines if len(line) >= MIN_STOPS]

    if len(lines) > max(max_lines, 0):
        cover = [_covered_weight(city, line) for line in lines]
        order = sorted(range(len(lines)), key=lambda i: (cover[i], i))
        drop = set(order[: len(lines) - max(max_lines, 0)])
        lines = [line for i, line in enumerate(lines) if i not in drop]

    current = cost(lines)
    while lines and current > budget:
        covered = _covered_weight(city, _net_stops(lines))
        best: tuple[float, int, int] | None = None
        best_net: Network = []
        best_cost = current
        for li, line in enumerate(lines):
            for end in (0, 1):
                short = line[1:] if end == 0 else line[:-1]
                trial = [list(x) for x in lines]
                if len(short) >= MIN_STOPS:
                    trial[li] = short
                else:
                    del trial[li]
                trial_cost = cost(trial)
                saved = current - trial_cost
                loss = covered - _covered_weight(city, _net_stops(trial))
                ratio = loss / saved if saved > 0 else float("inf")
                key = (ratio, li, end)
                if best is None or key < best:
                    best, best_net, best_cost = key, trial, trial_cost
        lines, current = best_net, best_cost
    return lines


def genome_hash(net: Sequence[Sequence[int]]) -> str:
    """sha256 of the network, independent of line order and line direction."""
    canon = sorted(min([int(c) for c in line], [int(c) for c in reversed(line)]) for line in net)
    return hashlib.sha256(json.dumps(canon, separators=(",", ":")).encode()).hexdigest()


# ---------------------------------------------------------------------------
# mutations: never modify the input; output may be invalid until repaired


def _pick_line(net: Network, rng: np.random.Generator) -> int | None:
    return int(rng.integers(len(net))) if net else None


def extend_end(net: Network, city: CityInputs, rng: np.random.Generator) -> Network:
    out = _copy(net)
    li = _pick_line(out, rng)
    if li is None or len(out[li]) < 2:
        return out
    line = out[li]
    at_start = bool(rng.integers(2))
    if at_start:
        line.reverse()
    end_xy, prev_xy = city.candidate_xy[line[-1]], city.candidate_xy[line[-2]]
    cand = _within(city, end_xy, MIN_SPACING_M, _NEW_SPACING_RANGE_M[1] * 1.5, line)
    if cand.size:
        forward = cand[(city.candidate_xy[cand] - end_xy) @ (end_xy - prev_xy) > 0]
        pool = forward if forward.size else cand
        line.append(int(pool[int(rng.integers(pool.size))]))
    if at_start:
        line.reverse()
    return out


def shorten_end(net: Network, city: CityInputs, rng: np.random.Generator) -> Network:
    out = _copy(net)
    li = _pick_line(out, rng)
    if li is None or not out[li]:
        return out
    if rng.integers(2):
        out[li] = out[li][1:]
    else:
        out[li] = out[li][:-1]
    return out


def insert_stop(net: Network, city: CityInputs, rng: np.random.Generator) -> Network:
    out = _copy(net)
    li = _pick_line(out, rng)
    if li is None or len(out[li]) < 2:
        return out
    line = out[li]
    i = int(rng.integers(len(line) - 1))
    a, b = city.candidate_xy[line[i]], city.candidate_xy[line[i + 1]]
    t = float(rng.uniform(0.3, 0.7))
    c = _nearest(city, a + t * (b - a), exclude=line)
    if c is not None:
        line.insert(i + 1, c)
    return out


def remove_stop(net: Network, city: CityInputs, rng: np.random.Generator) -> Network:
    out = _copy(net)
    li = _pick_line(out, rng)
    if li is None or not out[li]:
        return out
    del out[li][int(rng.integers(len(out[li])))]
    return out


def move_stop(net: Network, city: CityInputs, rng: np.random.Generator) -> Network:
    out = _copy(net)
    li = _pick_line(out, rng)
    if li is None or not out[li]:
        return out
    line = out[li]
    i = int(rng.integers(len(line)))
    cand = _within(city, city.candidate_xy[line[i]], 1.0, _NEARBY_M, line)
    if cand.size:
        line[i] = int(cand[int(rng.integers(cand.size))])
    return out


def reroute_section(net: Network, city: CityInputs, rng: np.random.Generator) -> Network:
    """Replace the stops between two stops by a new path through a random waypoint."""
    out = _copy(net)
    li = _pick_line(out, rng)
    if li is None or len(out[li]) < 2:
        return out
    line = out[li]
    i = int(rng.integers(len(line) - 1))
    j = int(rng.integers(i + 1, len(line)))
    a, b = city.candidate_xy[line[i]], city.candidate_xy[line[j]]
    d = b - a
    length = float(np.hypot(d[0], d[1]))
    if length == 0:
        return out
    normal = np.array([-d[1], d[0]]) / length
    waypoint = a + 0.5 * d + normal * float(rng.uniform(-0.5, 0.5)) * length
    section = _path_line(city, [a, waypoint, b], rng)
    inner = [c for c in section if c not in (line[i], line[j])]
    out[li] = line[: i + 1] + inner + line[j:]
    return out


def add_line(net: Network, city: CityInputs, rng: np.random.Generator) -> Network:
    out = _copy(net)
    line = _random_line(city, rng)
    if line is not None:
        out.append(line)
    return out


def delete_line(net: Network, city: CityInputs, rng: np.random.Generator) -> Network:
    out = _copy(net)
    li = _pick_line(out, rng)
    if li is not None:
        del out[li]
    return out


def split_line(net: Network, city: CityInputs, rng: np.random.Generator) -> Network:
    """Split a line in two; both halves keep the split station, which becomes a transfer."""
    out = _copy(net)
    li = _pick_line(out, rng)
    if li is None or len(out[li]) < 3:
        return out
    line = out[li]
    k = int(rng.integers(1, len(line) - 1))
    out[li] = line[: k + 1]
    out.append(line[k:])
    return out


def join_lines(net: Network, city: CityInputs, rng: np.random.Generator) -> Network:
    """Join two lines that share an end station, else the two with the closest ends."""
    out = _copy(net)
    if len(out) < 2:
        return out
    shared: list[tuple[int, int, bool, bool]] = []
    closest: tuple[float, int, int, bool, bool] | None = None
    for a in range(len(out)):
        for b in range(a + 1, len(out)):
            la, lb = out[a], out[b]
            if not la or not lb:
                continue
            for rev_a in (False, True):
                for rev_b in (False, True):
                    end_a = la[0] if rev_a else la[-1]
                    start_b = lb[-1] if rev_b else lb[0]
                    if end_a == start_b:
                        shared.append((a, b, rev_a, rev_b))
                    d = _dist(city, end_a, start_b)
                    key = (d, a, b, rev_a, rev_b)
                    if closest is None or key < closest:
                        closest = key
    if shared:
        a, b, rev_a, rev_b = shared[int(rng.integers(len(shared)))]
    elif closest is not None:
        _, a, b, rev_a, rev_b = closest
    else:
        return out
    la = out[a][::-1] if rev_a else out[a]
    lb = out[b][::-1] if rev_b else out[b]
    joined = la + (lb[1:] if la[-1] == lb[0] else lb)
    out = [line for i, line in enumerate(out) if i not in (a, b)]
    out.append(joined)
    return out


def transfer_stop(net: Network, city: CityInputs, rng: np.random.Generator) -> Network:
    """Move one stop onto the nearest stop of another line, forming a transfer station."""
    out = _copy(net)
    li = _pick_line(out, rng)
    if li is None or not out[li]:
        return out
    line = out[li]
    others = sorted({c for k, other in enumerate(out) if k != li for c in other} - set(line))
    if not others:
        return out
    oxy = city.candidate_xy[others]
    best: tuple[float, int, int] | None = None
    for i, c in enumerate(line):
        d = np.hypot(*(oxy - city.candidate_xy[c]).T)
        j = int(np.argmin(d))
        key = (float(d[j]), i, others[j])
        if best is None or key < best:
            best = key
    # Pick a random stop; use it if it has another line nearby, else the closest pair.
    i = int(rng.integers(len(line)))
    d = np.hypot(*(oxy - city.candidate_xy[line[i]]).T)
    j = int(np.argmin(d))
    if float(d[j]) <= _NEARBY_M:
        line[i] = others[j]
    elif best is not None:
        line[best[1]] = best[2]
    return out


MUTATIONS: dict[str, Mutation] = {
    "add_line": add_line,
    "delete_line": delete_line,
    "extend_end": extend_end,
    "insert_stop": insert_stop,
    "join_lines": join_lines,
    "move_stop": move_stop,
    "remove_stop": remove_stop,
    "reroute_section": reroute_section,
    "shorten_end": shorten_end,
    "split_line": split_line,
    "transfer_stop": transfer_stop,
}


def mutate(net: Network, city: CityInputs, rng: np.random.Generator) -> Network:
    """Apply one randomly chosen mutation. The result may need `repair`."""
    names = sorted(MUTATIONS)
    return MUTATIONS[names[int(rng.integers(len(names)))]](net, city, rng)


def crossover(p1: Network, p2: Network, rng: np.random.Generator) -> Network:
    """Swap tails of two lines that share a station, else take a random subset of lines."""
    a, b = _copy(p1), _copy(p2)
    shared: list[tuple[int, int, int, int]] = []
    pos_b = [{c: k for k, c in enumerate(lb)} for lb in b]
    for i, la in enumerate(a):
        for ia, c in enumerate(la):
            for j in range(len(b)):
                if c in pos_b[j]:
                    shared.append((i, j, ia, pos_b[j][c]))
    if shared and rng.random() < 0.5:
        i, j, ia, ib = shared[int(rng.integers(len(shared)))]
        child = [list(x) for x in a]
        child[i] = a[i][:ia] + b[j][ib:]
        return child
    child = [line for line in a if rng.random() < 0.5]
    child += [line for line in b if rng.random() < 0.5]
    if not child and (a or b):
        pool = a + b
        child = [pool[int(rng.integers(len(pool)))]]
    return child
