"""Road network for travel times: BPR link times and user equilibrium assignment.

User equilibrium is found by a conjugate-type Frank-Wolfe method with an exact line search
(design 4.2). Every iterate is a convex combination of all-or-nothing loadings, so each
origin-destination pair keeps its own path flow.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

FloatArray = npt.NDArray[np.float64]
IntArray = npt.NDArray[np.int64]

DEFAULT_MAX_ITERATIONS = 1000
# Zero-time links get this floor in the routing graph so that no edge is read as absent.
_MIN_TIME = 1e-12
_MIN_RATIO = 1e-12
_BISECTION_STEPS = 50


class Network:
    """Directed road network. Link i runs from tail[i] to head[i] with BPR parameters."""

    def __init__(
        self,
        *,
        n_nodes: int,
        tail: Sequence[int],
        head: Sequence[int],
        capacity: Sequence[float],
        free_flow_time: Sequence[float],
        b: Sequence[float],
        power: Sequence[float],
        no_through: Sequence[int] = (),
    ) -> None:
        if n_nodes < 1:
            raise ValueError("n_nodes must be at least 1")
        self.n_nodes = n_nodes
        self.tail: IntArray = np.asarray(tail, dtype=np.int64)
        self.head: IntArray = np.asarray(head, dtype=np.int64)
        self.capacity: FloatArray = np.asarray(capacity, dtype=np.float64)
        self.free_flow_time: FloatArray = np.asarray(free_flow_time, dtype=np.float64)
        self.b: FloatArray = np.asarray(b, dtype=np.float64)
        self.power: FloatArray = np.asarray(power, dtype=np.float64)
        m = self.tail.shape[0]
        for array in (self.tail, self.head, self.capacity, self.free_flow_time, self.b, self.power):
            if array.shape != (m,):
                raise ValueError("all link sequences must have one entry per link")
        if np.any(self.capacity <= 0):
            raise ValueError("capacity must be positive")
        if np.any((self.tail < 0) | (self.tail >= n_nodes)) or np.any(
            (self.head < 0) | (self.head >= n_nodes)
        ):
            raise ValueError("node id out of range")
        # A trip may start or end at a no-through node but never pass through it. Its outgoing
        # links are routed from a copy of the node that has no incoming links.
        self.no_through: IntArray = np.unique(np.asarray(no_through, dtype=np.int64))
        if np.any((self.no_through < 0) | (self.no_through >= n_nodes)):
            raise ValueError("no_through node id out of range")

    @property
    def n_links(self) -> int:
        return int(self.tail.shape[0])


SNAPSHOT_B = 0.15
SNAPSHOT_POWER = 4.0


CONNECTOR_CLASS = "connector"


def network_from_snapshot(
    network_doc: Mapping[str, Any], *, peak_time_factor: float = 1.0
) -> Network:
    """Road network of snapshot.json. Nodes from `n_road_nodes` on are zone nodes, and no
    trip may pass through them.

    Each link is [tail, head, length_m, speed_kmh, lanes, road_class, capacity_vph, coords].
    Free-flow time is length / speed, in minutes, times `peak_time_factor` on every link
    except zone connectors. The BPR congestion term applies on top of that time.
    """
    if peak_time_factor <= 0:
        raise ValueError(f"peak_time_factor must be positive, got {peak_time_factor}")
    nodes = network_doc["nodes"]
    road_nodes = int(network_doc["n_road_nodes"])
    links = network_doc["links"]
    length = [float(link[2]) for link in links]
    speed = [float(link[3]) for link in links]
    factor = [1.0 if link[5] == CONNECTOR_CLASS else peak_time_factor for link in links]
    free_flow = [m / (v * 1000.0 / 60.0) * f for m, v, f in zip(length, speed, factor, strict=True)]
    m = len(links)
    return Network(
        n_nodes=len(nodes),
        tail=[int(link[0]) for link in links],
        head=[int(link[1]) for link in links],
        capacity=[float(link[6]) for link in links],
        free_flow_time=free_flow,
        b=[SNAPSHOT_B] * m,
        power=[SNAPSHOT_POWER] * m,
        no_through=range(road_nodes, len(nodes)),
    )


@dataclass(frozen=True)
class Assignment:
    flows: FloatArray
    times: FloatArray
    gap: float
    objective: float


def _as_flows(network: Network, flows: npt.ArrayLike) -> FloatArray:
    array = np.asarray(flows, dtype=np.float64)
    if array.shape != (network.n_links,):
        raise ValueError(f"expected {network.n_links} link flows, got shape {array.shape}")
    return array


def link_times(network: Network, flows: npt.ArrayLike) -> FloatArray:
    """BPR travel time of each link: t0 * (1 + b * (v / c) ** p)."""
    v = _as_flows(network, flows)
    return network.free_flow_time * (1.0 + network.b * (v / network.capacity) ** network.power)


def beckmann(network: Network, flows: npt.ArrayLike) -> float:
    """Beckmann objective: sum over links of the integral of the link time from 0 to v."""
    v = _as_flows(network, flows)
    ratio = v / network.capacity
    integral = v + network.b * v * ratio**network.power / (network.power + 1.0)
    return float(np.sum(network.free_flow_time * integral))


def _demand_arrays(
    network: Network, demand: Mapping[tuple[int, int], float]
) -> tuple[IntArray, IntArray, FloatArray]:
    rows = [(origin, dest, float(trips)) for (origin, dest), trips in demand.items()]
    origins = np.array([r[0] for r in rows], dtype=np.int64)
    dests = np.array([r[1] for r in rows], dtype=np.int64)
    trips = np.array([r[2] for r in rows], dtype=np.float64)
    n = network.n_nodes
    if np.any((origins < 0) | (origins >= n) | (dests < 0) | (dests >= n)):
        raise ValueError("node id out of range in demand")
    if np.any(trips < 0):
        raise ValueError("negative trips in demand")
    return origins, dests, trips


_ROOT_BLOCK = 64  # trees loaded together, to bound memory


class _Router:
    """All-or-nothing loading with one shortest-path tree per distinct origin.

    The routing graph has the network nodes plus one copy per no-through node. The copy takes
    over the node's outgoing links and has no incoming links, so a path can leave a no-through
    node only as a trip's origin.
    """

    def __init__(self, network: Network, origins: IntArray, dests: IntArray, trips: FloatArray):
        self.n = network.n_nodes + int(network.no_through.size)
        self.copy_of: IntArray = np.arange(network.n_nodes, dtype=np.int64)
        self.copy_of[network.no_through] = network.n_nodes + np.arange(
            network.no_through.size, dtype=np.int64
        )
        self.demand_origin = self.copy_of[origins]
        self.demand_dest = dests
        self.demand_trips = trips
        self.roots = np.unique(self.demand_origin)
        self.root_of_demand = np.searchsorted(self.roots, self.demand_origin)
        # Parallel links share one (tail, head) pair; the cheapest one carries the flow.
        keys = self.copy_of[network.tail] * self.n + network.head
        self.pair_keys, self.pair_of_link = np.unique(keys, return_inverse=True)
        self.pair_tail = self.pair_keys // self.n
        self.pair_head = self.pair_keys % self.n

    def _graph(self, times: FloatArray) -> tuple[csr_matrix, IntArray]:
        """Routing graph at these link times, and the cheapest link of each (tail, head) pair."""
        order = np.lexsort((times, self.pair_of_link))
        first = np.searchsorted(self.pair_of_link[order], np.arange(len(self.pair_keys)))
        cheapest = order[first]
        weights = np.maximum(times[cheapest], _MIN_TIME)
        graph = csr_matrix((weights, (self.pair_tail, self.pair_head)), shape=(self.n, self.n))
        return graph, cheapest

    def load(self, times: FloatArray) -> FloatArray:
        """Return the all-or-nothing link flows at these link times, for the current demand."""
        graph, cheapest = self._graph(times)
        dist, pred = dijkstra(graph, directed=True, indices=self.roots, return_predecessors=True)
        rows = self.root_of_demand
        if not np.all(np.isfinite(dist[rows, self.demand_dest])):
            raise ValueError("a demand pair cannot reach its destination")
        flows: FloatArray = np.zeros(len(times))
        for start in range(0, len(self.roots), _ROOT_BLOCK):
            block = (rows >= start) & (rows < start + _ROOT_BLOCK)
            self._load_trees(
                pred[start : start + _ROOT_BLOCK],
                (rows[block] - start) * self.n + self.demand_dest[block],
                self.demand_trips[block],
                cheapest,
                flows,
            )
        return flows

    def _load_trees(
        self,
        pred: npt.NDArray[np.int32],
        keys: IntArray,
        trips: FloatArray,
        cheapest: IntArray,
        flows: FloatArray,
    ) -> None:
        """Add to `flows` the trips on these shortest-path trees, one row of `pred` per tree.

        `keys` is row * n + destination. Each tree node passes its trips to its parent,
        deepest nodes first, so the cost does not grow with the number of demand pairs.
        """
        prev = pred.reshape(-1).astype(np.int64)
        offset = np.repeat(np.arange(pred.shape[0]) * self.n, self.n)
        parent = np.where(prev >= 0, offset + prev, -1)
        # Depth of each node in its tree, by pointer doubling.
        depth = (parent >= 0).astype(np.int64)
        jump = parent.copy()
        active = np.flatnonzero(jump >= 0)
        while active.size:
            target = jump[active]
            depth[active] += depth[target]
            jump[active] = jump[target]
            active = active[jump[active] >= 0]
        acc = np.bincount(keys, weights=trips, minlength=prev.size)
        order = np.argsort(depth, kind="stable")
        ends = np.cumsum(np.bincount(depth))
        for level in range(len(ends) - 1, 0, -1):
            nodes = order[ends[level - 1] : ends[level]]
            np.add.at(acc, parent[nodes], acc[nodes])
        used = np.flatnonzero((parent >= 0) & (acc > 0))
        pair = np.searchsorted(self.pair_keys, prev[used] * self.n + used % self.n)
        flows += np.bincount(cheapest[pair], weights=acc[used], minlength=flows.size)


def _gap(flows: FloatArray, times: FloatArray, aon: FloatArray) -> float:
    total = float(flows @ times)
    if total <= 0:
        return 0.0
    return (total - float(aon @ times)) / total


def _derivative(network: Network, flows: FloatArray) -> FloatArray:
    """Slope of each link time, used as the diagonal Hessian for conjugacy."""
    ratio = np.maximum(flows / network.capacity, _MIN_RATIO)
    slope = network.free_flow_time * network.b * network.power * ratio ** (network.power - 1.0)
    return slope / network.capacity


def _conjugate_target(
    network: Network,
    flows: FloatArray,
    aon: FloatArray,
    times: FloatArray,
    previous_target: FloatArray,
    previous_direction: FloatArray,
) -> FloatArray:
    """Target (1 - theta) * aon + theta * previous_target, with theta making the direction
    conjugate to the previous direction under the diagonal link Hessian.

    Both points are convex combinations of all-or-nothing loadings, so the target is too.
    Theta falls back to 0 (plain Frank-Wolfe) when no theta in [0, 1] gives conjugacy or
    when the resulting direction is not a descent direction.
    """
    hessian = _derivative(network, flows)
    a = float(((aon - flows) * hessian) @ previous_direction)
    b = float(((previous_target - flows) * hessian) @ previous_direction)
    theta = 0.0
    if a != b:
        candidate = a / (a - b)
        if 0.0 <= candidate <= 1.0:
            theta = candidate
    target = (1.0 - theta) * aon + theta * previous_target
    if (target - flows) @ times >= 0:
        target = aon
    return target


def _line_search(network: Network, x: FloatArray, direction: FloatArray) -> FloatArray:
    """Exact step alpha in [0, 1] where the slope of the objective changes sign."""

    def slope(alpha: float) -> float:
        return float(direction @ link_times(network, x + alpha * direction))

    if slope(1.0) < 0:
        return x + direction
    lo, hi = 0.0, 1.0
    for _ in range(_BISECTION_STEPS):
        mid = 0.5 * (lo + hi)
        if slope(mid) < 0:
            lo = mid
        else:
            hi = mid
    return x + 0.5 * (lo + hi) * direction


def od_times(
    network: Network, times: npt.ArrayLike, origins: npt.ArrayLike, dests: npt.ArrayLike
) -> FloatArray:
    """Minimum travel time from each origin node to each destination node at these link times.

    Rows follow `origins`, columns follow `dests`. The no-through rule applies, so a path
    never passes through a zone node. Unreachable pairs get inf.
    """
    link_t = _as_flows(network, times)
    origin_arr = np.asarray(origins, dtype=np.int64).reshape(-1)
    dest_arr = np.asarray(dests, dtype=np.int64).reshape(-1)
    if np.any((origin_arr < 0) | (origin_arr >= network.n_nodes)) or np.any(
        (dest_arr < 0) | (dest_arr >= network.n_nodes)
    ):
        raise ValueError("node id out of range")
    router = _Router(network, origin_arr, dest_arr, np.zeros(origin_arr.shape[0]))
    graph, _ = router._graph(link_t)
    dist = dijkstra(graph, directed=True, indices=router.roots)
    rows = np.searchsorted(router.roots, router.demand_origin)
    return np.asarray(dist[np.ix_(rows, dest_arr)], dtype=np.float64)


def all_or_nothing(
    network: Network, demand: Mapping[tuple[int, int], float], times: npt.ArrayLike
) -> FloatArray:
    """Link flows that load every trip of `demand` on its shortest path at these link times."""
    origins, dests, trips = _demand_arrays(network, demand)
    if origins.size == 0:
        return np.zeros(network.n_links)
    router = _Router(network, origins, dests, trips)
    return router.load(_as_flows(network, times))


def assign(
    network: Network,
    demand: Mapping[tuple[int, int], float],
    *,
    gap_target: float = 1e-4,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    initial_flows: npt.ArrayLike | None = None,
) -> Assignment:
    """User equilibrium link flows for demand (origin, destination) -> trips.

    `initial_flows` is an optional starting point. It must be non-negative and feasible for
    `demand` (it carries exactly the trips of each pair). Without it, the search starts from
    the all-or-nothing loading at free-flow times.
    """
    origins, dests, trips = _demand_arrays(network, demand)
    start = None if initial_flows is None else _as_flows(network, initial_flows)
    if start is not None and (not np.all(np.isfinite(start)) or np.any(start < 0)):
        raise ValueError("initial_flows must be finite and non-negative")
    if origins.size == 0:
        zero = np.zeros(network.n_links)
        return Assignment(zero, link_times(network, zero), 0.0, 0.0)
    router = _Router(network, origins, dests, trips)
    if start is None:
        flows = router.load(link_times(network, np.zeros(network.n_links)))
    else:
        flows = start.copy()
    times = link_times(network, flows)
    aon = router.load(times)
    gap = _gap(flows, times, aon)
    previous_target: FloatArray = flows.copy()
    previous_direction: FloatArray = np.zeros(network.n_links)
    for _ in range(max_iterations):
        if gap <= gap_target:
            break
        target = _conjugate_target(network, flows, aon, times, previous_target, previous_direction)
        previous_direction = target - flows
        previous_target = target
        flows = _line_search(network, flows, previous_direction)
        times = link_times(network, flows)
        aon = router.load(times)
        gap = _gap(flows, times, aon)
    return Assignment(flows, times, gap, beckmann(network, flows))
