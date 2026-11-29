"""Graph taxi routing from airport taxi_networks.json (diagram-space nodes)."""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class TaxiRoute:
    runway: str
    hold_short_node: str
    node_path: tuple[str, ...]
    taxiway_names: tuple[str, ...]
    start_node: str

    def as_route_list(self) -> list[str]:
        return list(self.taxiway_names)


@dataclass
class _Edge:
    to: str
    name: str
    weight: float


@dataclass
class TaxiNetwork:
    """Undirected weighted taxi graph for one airport."""

    icao: str
    active_runway: str
    nodes: dict[str, tuple[float, float]]
    hold_shorts: dict[str, str]  # runway -> hold-short node id
    _adj: dict[str, list[_Edge]] = field(default_factory=dict)
    _canned: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def from_airport_dict(cls, net: dict[str, Any]) -> TaxiNetwork:
        nodes_raw = net.get("nodes") or {}
        nodes: dict[str, tuple[float, float]] = {}
        for key, xy in nodes_raw.items():
            if not isinstance(xy, (list, tuple)) or len(xy) < 2:
                continue
            nodes[str(key)] = (float(xy[0]), float(xy[1]))

        adj: dict[str, list[_Edge]] = {k: [] for k in nodes}
        for seg in net.get("segments") or []:
            a = str(seg.get("from") or "")
            b = str(seg.get("to") or "")
            name = str(seg.get("name") or "").strip()
            if not a or not b or a not in nodes or b not in nodes or not name:
                continue
            w = _dist(nodes[a], nodes[b])
            adj.setdefault(a, []).append(_Edge(b, name, w))
            adj.setdefault(b, []).append(_Edge(a, name, w))

        hold_shorts: dict[str, str] = {}
        for hs in net.get("hold_shorts") or []:
            rw = str(hs.get("runway") or "").strip()
            node = str(hs.get("node") or "").strip()
            taxiway = str(hs.get("taxiway") or "").strip()
            if not rw or not node:
                continue
            if node not in nodes:
                continue
            hold_shorts[rw] = node
            adj.setdefault(node, [])
            if adj[node]:
                continue
            # Orphan hold-short: attach to nearest endpoint on matching taxiway.
            _attach_hold_short(adj, nodes, node, taxiway)

        canned = {str(k): list(v) for k, v in (net.get("routes") or {}).items() if isinstance(v, list)}
        return cls(
            icao=str(net.get("icao") or ""),
            active_runway=str(net.get("active_runway") or ""),
            nodes=nodes,
            hold_shorts=hold_shorts,
            _adj=adj,
            _canned=canned,
        )

    def nearest_node(self, x: float, y: float) -> str | None:
        best: str | None = None
        best_d = float("inf")
        for name, (nx, ny) in self.nodes.items():
            d = (nx - x) * (nx - x) + (ny - y) * (ny - y)
            if d < best_d:
                best_d = d
                best = name
        return best

    def hold_short_for(self, runway: str) -> str | None:
        rw = str(runway or "").strip()
        if rw in self.hold_shorts:
            return self.hold_shorts[rw]
        # Soft match: "13" vs "13R" only when unique prefix/suffix not needed
        for key, node in self.hold_shorts.items():
            if key.startswith(rw) or rw.startswith(key):
                return node
        return None

    def route_to_hold_short(
        self,
        runway: str,
        *,
        start: str | None = None,
        start_xy: tuple[float, float] | None = None,
    ) -> TaxiRoute | None:
        """Shortest path from stand/position to the hold-short of ``runway``."""
        goal = self.hold_short_for(runway)
        if goal is None:
            return None
        if start_xy is not None:
            start_node = self.nearest_node(start_xy[0], start_xy[1])
        else:
            start_node = start or ("apron" if "apron" in self.nodes else None)
        if not start_node or start_node not in self.nodes:
            return None
        if start_node == goal:
            return TaxiRoute(
                runway=str(runway),
                hold_short_node=goal,
                node_path=(start_node,),
                taxiway_names=(),
                start_node=start_node,
            )
        path = self._dijkstra(start_node, goal)
        if not path:
            return None
        names = self._taxiway_names_for_path(path)
        return TaxiRoute(
            runway=str(runway),
            hold_short_node=goal,
            node_path=tuple(path),
            taxiway_names=tuple(names),
            start_node=start_node,
        )

    def canned_to_runway(self, runway: str) -> list[str] | None:
        key = f"to_runway_{runway}"
        if key in self._canned:
            return list(self._canned[key])
        for k, v in self._canned.items():
            if k.startswith("to_runway_"):
                return list(v)
        return None

    def _dijkstra(self, start: str, goal: str) -> list[str] | None:
        dist: dict[str, float] = {start: 0.0}
        prev: dict[str, str | None] = {start: None}
        heap: list[tuple[float, str]] = [(0.0, start)]
        seen: set[str] = set()
        while heap:
            cost, node = heapq.heappop(heap)
            if node in seen:
                continue
            seen.add(node)
            if node == goal:
                break
            for edge in self._adj.get(node) or []:
                nxt = edge.to
                nd = cost + edge.weight
                if nd < dist.get(nxt, float("inf")):
                    dist[nxt] = nd
                    prev[nxt] = node
                    heapq.heappush(heap, (nd, nxt))
        if goal not in prev and goal != start:
            return None
        out: list[str] = []
        cur: str | None = goal
        while cur is not None:
            out.append(cur)
            cur = prev.get(cur)
        out.reverse()
        if not out or out[0] != start:
            return None
        return out

    def _taxiway_names_for_path(self, path: list[str]) -> list[str]:
        names: list[str] = []
        for a, b in zip(path, path[1:]):
            edge_name = self._edge_name(a, b)
            if not edge_name:
                continue
            if names and names[-1] == edge_name:
                continue
            names.append(edge_name)
        return names

    def _edge_name(self, a: str, b: str) -> str | None:
        for edge in self._adj.get(a) or []:
            if edge.to == b:
                return edge.name
        return None


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _attach_hold_short(
    adj: dict[str, list[_Edge]],
    nodes: dict[str, tuple[float, float]],
    hs_node: str,
    taxiway: str,
) -> None:
    """Link orphan hold-short to nearest node already on the named taxiway."""
    candidates: list[str] = []
    tw = taxiway.strip().lower()
    for node, edges in adj.items():
        if node == hs_node:
            continue
        for edge in edges:
            if tw and edge.name.lower() == tw:
                candidates.append(node)
                break
            if not tw:
                candidates.append(node)
                break
    if not candidates:
        # Fall back: nearest any graph node with degree > 0
        candidates = [n for n, edges in adj.items() if n != hs_node and edges]
    if not candidates:
        return
    hs_xy = nodes[hs_node]
    best = min(candidates, key=lambda n: _dist(nodes[n], hs_xy))
    name = taxiway.strip() or "Taxiway"
    w = _dist(nodes[best], hs_xy)
    adj.setdefault(hs_node, []).append(_Edge(best, name, w))
    adj.setdefault(best, []).append(_Edge(hs_node, name, w))
