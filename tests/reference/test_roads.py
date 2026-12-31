"""Reference tests for the road simulator (Requirements 2.1 to 2.5).

Interface required of ``metro.roads``. Nodes are 0-based integers.

    Network(n_nodes, tail, head, capacity, free_flow_time, b, power)
        keyword arguments; all but n_nodes are sequences with one entry per link.
    link_times(network, flows) -> sequence of BPR times, one per link
    beckmann(network, flows) -> float
    assign(network, demand, *, gap_target=1e-4, max_iterations=...) -> result
        demand: mapping (origin node, destination node) -> trips
        result.flows, result.times: sequences, one entry per link
        result.gap: relative gap of result.flows
        result.objective: Beckmann objective of result.flows
"""

from __future__ import annotations

import heapq
from collections.abc import Mapping, Sequence

import pytest
import tntp

from metro.roads import Network, assign, beckmann, link_times

SIOUX = "SiouxFalls/SiouxFalls"
BRAESS = "Braess-Example/Braess"
Demand = Mapping[tuple[int, int], float]


def make_network(links: Sequence[tntp.Link]) -> Network:
    tail, head, capacity, t0, b, power = (list(column) for column in zip(*links, strict=True))
    return Network(
        n_nodes=1 + max(max(tail), max(head)),
        tail=tail,
        head=head,
        capacity=capacity,
        free_flow_time=t0,
        b=b,
        power=power,
    )


def shortest_times(links: Sequence[tntp.Link], times: Sequence[float], origin: int) -> list[float]:
    """Dijkstra written here so that the solver is not used to check itself."""
    out: dict[int, list[tuple[int, float]]] = {}
    for link, time in zip(links, times, strict=True):
        out.setdefault(link[0], []).append((link[1], time))
    best = [float("inf")] * (1 + max(max(link[0], link[1]) for link in links))
    best[origin] = 0.0
    queue = [(0.0, origin)]
    while queue:
        so_far, node = heapq.heappop(queue)
        if so_far > best[node]:
            continue
        for head, time in out.get(node, []):
            if so_far + time < best[head]:
                best[head] = so_far + time
                heapq.heappush(queue, (best[head], head))
    return best


def bpr(links: Sequence[tntp.Link], flows: Sequence[float]) -> list[float]:
    return [
        t0 * (1 + b * (v / cap) ** p) for (_, _, cap, t0, b, p), v in zip(links, flows, strict=True)
    ]


def assert_conserved(links: Sequence[tntp.Link], flows: Sequence[float], demand: Demand) -> None:
    balance: dict[int, float] = {}
    for (tail, head, *_), flow in zip(links, flows, strict=True):
        assert flow >= -1e-9
        balance[tail] = balance.get(tail, 0.0) + flow
        balance[head] = balance.get(head, 0.0) - flow
    for (origin, dest), value in demand.items():
        balance[origin] = balance.get(origin, 0.0) - value
        balance[dest] = balance.get(dest, 0.0) + value
    limit = 1e-6 * sum(demand.values())
    assert max(abs(value) for value in balance.values()) <= limit


def relative_gap(links: Sequence[tntp.Link], flows: Sequence[float], demand: Demand) -> float:
    times = bpr(links, flows)
    total = sum(v * t for v, t in zip(flows, times, strict=True))
    trees = {origin: shortest_times(links, times, origin) for origin, _ in demand}
    best = sum(value * trees[o][d] for (o, d), value in demand.items())
    return (total - best) / total


def test_link_times_and_objective_by_hand() -> None:
    network = make_network([(0, 1, 100.0, 10.0, 0.15, 4.0)])
    assert list(link_times(network, [200.0])) == pytest.approx([10 * (1 + 0.15 * 16)])
    # integral of the link time: t0 * (v + b * v**(p+1) / ((p+1) * c**p))
    assert beckmann(network, [200.0]) == pytest.approx(10 * (200 + 0.15 * 200 * 16 / 5))


@pytest.fixture(scope="module")
def sioux() -> tuple[list[tntp.Link], dict[tuple[int, int], float]]:
    return tntp.links(f"{SIOUX}_net.tntp"), tntp.trips(f"{SIOUX}_trips.tntp")


def test_sioux_falls(sioux: tuple[list[tntp.Link], dict[tuple[int, int], float]]) -> None:
    links, demand = sioux
    assert len(links) == 76
    assert sum(demand.values()) == pytest.approx(360600.0)
    network = make_network(links)

    published = tntp.flows(f"{SIOUX}_flow.tntp")
    reference = beckmann(network, [published[tail, head] for tail, head, *_ in links])
    assert reference == pytest.approx(4_231_335, rel=1e-5)

    result = assign(network, demand, gap_target=1e-4)
    flows = [float(v) for v in result.flows]
    assert result.gap <= 1e-4
    assert relative_gap(links, flows, demand) <= 1e-4 * (1 + 1e-6)
    assert result.gap == pytest.approx(relative_gap(links, flows, demand), abs=1e-7)
    assert list(result.times) == pytest.approx(bpr(links, flows))
    assert result.objective == pytest.approx(beckmann(network, flows))
    assert result.objective == pytest.approx(reference, rel=1e-3)
    assert_conserved(links, flows, demand)


@pytest.mark.parametrize(
    ("with_link", "expected_flows", "expected_time"),
    [
        # link order: 1-3, 1-4, 3-2, 3-4, 4-2 (TNTP numbering)
        (True, [4.0, 2.0, 2.0, 2.0, 4.0], 92.0),
        (False, [3.0, 3.0, 3.0, 3.0], 83.0),
    ],
)
def test_braess(with_link: bool, expected_flows: list[float], expected_time: float) -> None:
    links = tntp.links(f"{BRAESS}_net.tntp")
    demand = tntp.trips(f"{BRAESS}_trips.tntp")
    assert demand == {(0, 1): 6.0}
    if not with_link:
        links = [link for link in links if (link[0], link[1]) != (2, 3)]
    result = assign(make_network(links), demand, gap_target=1e-6, max_iterations=10_000)
    flows = [float(v) for v in result.flows]
    assert result.gap <= 1e-6
    assert flows == pytest.approx(expected_flows, abs=0.01)
    time = shortest_times(links, list(result.times), 0)[1]
    assert time == pytest.approx(expected_time, abs=0.05)
    assert_conserved(links, flows, demand)
