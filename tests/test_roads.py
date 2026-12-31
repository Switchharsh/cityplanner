"""Ordinary tests for the road assignment: parallel links, zero times, unreachable demand."""

from __future__ import annotations

import numpy as np
import pytest

from metro.roads import Network, all_or_nothing, assign, beckmann, link_times


def test_identical_parallel_links_split_demand_evenly() -> None:
    network = Network(
        n_nodes=2,
        tail=[0, 0],
        head=[1, 1],
        capacity=[100.0, 100.0],
        free_flow_time=[10.0, 10.0],
        b=[0.15, 0.15],
        power=[4.0, 4.0],
    )
    result = assign(network, {(0, 1): 100.0}, gap_target=1e-6)
    assert result.flows == pytest.approx([50.0, 50.0], abs=1e-3)
    assert result.gap <= 1e-6


def test_parallel_links_route_all_flow_on_the_cheaper_link() -> None:
    # The cheaper link is listed second, so the routing must not take the first one.
    network = Network(
        n_nodes=2,
        tail=[0, 0],
        head=[1, 1],
        capacity=[1e6, 1e6],
        free_flow_time=[20.0, 10.0],
        b=[0.15, 0.15],
        power=[4.0, 4.0],
    )
    result = assign(network, {(0, 1): 5.0})
    assert result.flows == pytest.approx([0.0, 5.0], abs=1e-9)
    assert result.gap == pytest.approx(0.0, abs=1e-9)


def test_zero_time_link_carries_the_demand() -> None:
    network = Network(
        n_nodes=3,
        tail=[0, 0, 2],
        head=[1, 2, 1],
        capacity=[100.0, 100.0, 100.0],
        free_flow_time=[0.0, 5.0, 5.0],
        b=[0.15, 0.15, 0.15],
        power=[4.0, 4.0, 4.0],
    )
    result = assign(network, {(0, 1): 10.0})
    assert result.flows == pytest.approx([10.0, 0.0, 0.0], abs=1e-9)
    assert list(result.times) == pytest.approx([0.0, 5.0, 5.0])
    assert result.objective == pytest.approx(0.0, abs=1e-9)


def test_unreachable_demand_raises() -> None:
    network = Network(
        n_nodes=3,
        tail=[0],
        head=[1],
        capacity=[100.0],
        free_flow_time=[10.0],
        b=[0.15],
        power=[4.0],
    )
    with pytest.raises(ValueError):
        assign(network, {(1, 0): 5.0})


def test_empty_demand_gives_zero_flows_and_gap() -> None:
    network = Network(
        n_nodes=2,
        tail=[0],
        head=[1],
        capacity=[100.0],
        free_flow_time=[10.0],
        b=[0.15],
        power=[4.0],
    )
    result = assign(network, {})
    assert np.all(result.flows == 0.0)
    assert result.gap == 0.0


def _zone_shortcut(no_through: tuple[int, ...] = ()) -> Network:
    # Road nodes 0 and 2 are joined by a slow direct link. Zone node 3 is joined to both by
    # fast, high-capacity links, so 0 -> 3 -> 2 is the quickest route between them.
    return Network(
        n_nodes=4,
        tail=[0, 0, 3, 3, 2],
        head=[2, 3, 2, 0, 3],
        capacity=[100.0, 1e6, 1e6, 1e6, 1e6],
        free_flow_time=[10.0, 0.1, 0.1, 0.1, 0.1],
        b=[0.15] * 5,
        power=[4.0] * 5,
        no_through=no_through,
    )


def test_shortcut_through_zone_node_carries_no_flow() -> None:
    result = assign(_zone_shortcut(no_through=(3,)), {(0, 2): 100.0}, gap_target=1e-6)
    assert result.flows == pytest.approx([100.0, 0.0, 0.0, 0.0, 0.0], abs=1e-6)


def test_shortcut_is_used_without_no_through() -> None:
    # Control: the same network without the rule routes the trip through the zone node.
    result = assign(_zone_shortcut(), {(0, 2): 100.0}, gap_target=1e-6)
    assert result.flows[1:3] == pytest.approx([100.0, 100.0], abs=1e-3)


def test_trips_to_and_from_zone_node_still_route() -> None:
    demand = {(0, 2): 100.0, (0, 3): 10.0, (3, 2): 10.0}
    result = assign(_zone_shortcut(no_through=(3,)), demand, gap_target=1e-6)
    assert result.flows == pytest.approx([100.0, 10.0, 10.0, 0.0, 0.0], abs=1e-6)


def test_no_through_rejects_out_of_range_node() -> None:
    with pytest.raises(ValueError):
        _zone_shortcut(no_through=(4,))


def test_network_from_snapshot_sets_zone_nodes_and_free_flow_time() -> None:
    doc = {
        "n_road_nodes": 2,
        "nodes": [[11.5, 48.1], [11.6, 48.1], [11.55, 48.12], [11.56, 48.13]],
        "links": [
            [0, 1, 1000.0, 60.0, 1, "primary", 900.0, []],
            [1, 2, 600.0, 36.0, 1, "primary", 900.0, []],
            [2, 0, 500.0, 30.0, 1, "connector", 100000.0, []],
            [3, 0, 100.0, 30.0, 1, "connector", 100000.0, []],
        ],
    }
    from metro.roads import network_from_snapshot

    network = network_from_snapshot(doc)
    assert network.n_nodes == 4
    assert list(network.no_through) == [2, 3]
    assert network.free_flow_time == pytest.approx([1.0, 1.0, 1.0, 0.2])
    assert network.b == pytest.approx([0.15] * 4)
    assert network.power == pytest.approx([4.0] * 4)


def test_peak_time_factor_scales_road_links_but_not_connectors() -> None:
    doc = {
        "n_road_nodes": 2,
        "nodes": [[11.5, 48.1], [11.6, 48.1], [11.55, 48.12], [11.56, 48.13]],
        "links": [
            [0, 1, 1000.0, 60.0, 1, "primary", 900.0, []],
            [1, 0, 600.0, 36.0, 1, "tertiary", 900.0, []],
            [2, 0, 500.0, 30.0, 1, "connector", 100000.0, []],
            [3, 1, 100.0, 30.0, 1, "connector", 100000.0, []],
        ],
    }
    from metro.roads import network_from_snapshot

    network = network_from_snapshot(doc, peak_time_factor=1.47)
    assert network.free_flow_time == pytest.approx([1.47, 1.47, 1.0, 0.2])
    # BPR congestion applies on top of the scaled free-flow time.
    flows = [900.0, 0.0, 0.0, 0.0]
    assert link_times(network, flows)[0] == pytest.approx(1.47 * 1.15)
    with pytest.raises(ValueError):
        network_from_snapshot(doc, peak_time_factor=0.0)


def test_warm_start_reaches_same_objective_as_cold_start() -> None:
    network = Network(
        n_nodes=2,
        tail=[0, 0, 0],
        head=[1, 1, 1],
        capacity=[100.0, 50.0, 80.0],
        free_flow_time=[10.0, 12.0, 9.0],
        b=[0.15] * 3,
        power=[4.0] * 3,
    )
    demand = {(0, 1): 150.0}
    cold = assign(network, demand, gap_target=1e-6)
    # Feasible for the demand, but far from equilibrium: all trips on the first link.
    start = all_or_nothing(network, demand, [10.0, 100.0, 100.0])
    warm = assign(network, demand, gap_target=1e-6, initial_flows=start)
    assert cold.gap <= 1e-6
    assert warm.gap <= 1e-6
    assert warm.flows.sum() == pytest.approx(150.0)
    assert beckmann(network, warm.flows) == pytest.approx(cold.objective, rel=1e-5)
    assert warm.objective == pytest.approx(cold.objective, rel=1e-5)
