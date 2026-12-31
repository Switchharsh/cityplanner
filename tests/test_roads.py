"""Ordinary tests for the road assignment: parallel links, zero times, unreachable demand."""

from __future__ import annotations

import numpy as np
import pytest

from metro.roads import Network, assign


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
