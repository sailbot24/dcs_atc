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
    # Optional diagram→geo binding (airport lat/lon + runway axis).
    _geo_lat: float | None = None
    _geo_lon: float | None = None
    _geo_heading_deg: float | None = None
    _geo_nm_per_unit: float | None = None
    _geo_origin_xy: tuple[float, float] | None = None
    _geo_axis_u: tuple[float, float] | None = None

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

    @property
    def geo_bound(self) -> bool:
        return (
            self._geo_lat is not None
            and self._geo_lon is not None
            and self._geo_heading_deg is not None
            and self._geo_nm_per_unit is not None
            and self._geo_origin_xy is not None
            and self._geo_axis_u is not None
        )

    def bind_geo(
        self,
        *,
        airport_lat: float,
        airport_lon: float,
        runway_heading_deg: float,
        runway_length_nm: float,
    ) -> None:
        """Map diagram xy onto airport geo using rwy_a→rwy_b as the runway axis."""
        rwy_a = self.nodes.get("rwy_a")
        rwy_b = self.nodes.get("rwy_b")
        if rwy_a and rwy_b:
            origin = ((rwy_a[0] + rwy_b[0]) / 2.0, (rwy_a[1] + rwy_b[1]) / 2.0)
            span = _dist(rwy_a, rwy_b)
            if span < 1e-9:
                return
            u = ((rwy_b[0] - rwy_a[0]) / span, (rwy_b[1] - rwy_a[1]) / span)
        else:
            xs = [xy[0] for xy in self.nodes.values()]
            ys = [xy[1] for xy in self.nodes.values()]
            if not xs:
                return
            origin = ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)
            span = max(max(xs) - min(xs), max(ys) - min(ys), 1e-6)
            u = (1.0, 0.0)
        length = float(runway_length_nm)
        if length <= 0:
            length = 1.0
        self._geo_lat = float(airport_lat)
        self._geo_lon = float(airport_lon)
        self._geo_heading_deg = float(runway_heading_deg) % 360.0
        self._geo_nm_per_unit = length / span
        self._geo_origin_xy = origin
        self._geo_axis_u = u

    def node_latlon(self, node: str) -> tuple[float, float] | None:
        """Approximate lat/lon for a diagram node (requires bind_geo)."""
        if not self.geo_bound:
            return None
        xy = self.nodes.get(node)
        if xy is None:
            return None
        assert self._geo_origin_xy is not None
        assert self._geo_axis_u is not None
        assert self._geo_nm_per_unit is not None
        assert self._geo_heading_deg is not None
        assert self._geo_lat is not None
        assert self._geo_lon is not None
        ox, oy = self._geo_origin_xy
        ux, uy = self._geo_axis_u
        rx, ry = xy[0] - ox, xy[1] - oy
        along_nm = (rx * ux + ry * uy) * self._geo_nm_per_unit
        cross_nm = (-rx * uy + ry * ux) * self._geo_nm_per_unit
        return _offset_nm(
            self._geo_lat,
            self._geo_lon,
            self._geo_heading_deg,
            along_nm,
            cross_nm,
        )

    def latlon_to_diagram(self, lat: float, lon: float) -> tuple[float, float] | None:
        """Inverse of node_latlon: jet lat/lon → diagram xy (requires bind_geo)."""
        if not self.geo_bound:
            return None
        assert self._geo_origin_xy is not None
        assert self._geo_axis_u is not None
        assert self._geo_nm_per_unit is not None
        assert self._geo_heading_deg is not None
        assert self._geo_lat is not None
        assert self._geo_lon is not None
        east_nm, north_nm = _local_en_nm(self._geo_lat, self._geo_lon, lat, lon)
        θ = math.radians(self._geo_heading_deg)
        # along = projection onto runway heading; cross = left-of-heading
        along_nm = north_nm * math.cos(θ) + east_nm * math.sin(θ)
        cross_nm = -north_nm * math.sin(θ) + east_nm * math.cos(θ)
        scale = self._geo_nm_per_unit
        if scale < 1e-12:
            return None
        ux, uy = self._geo_axis_u
        ox, oy = self._geo_origin_xy
        # along * u + cross * perp(u), perp = (-uy, ux)
        x = ox + (along_nm / scale) * ux + (cross_nm / scale) * (-uy)
        y = oy + (along_nm / scale) * uy + (cross_nm / scale) * ux
        return (x, y)

    def nearest_node_latlon(self, lat: float, lon: float) -> str | None:
        xy = self.latlon_to_diagram(lat, lon)
        if xy is None:
            return None
        return self.nearest_node(xy[0], xy[1])

    def distance_nm_to_hold_short(
        self,
        lat: float,
        lon: float,
        *,
        runway: str | None = None,
    ) -> float | None:
        """Haversine nm from jet to assigned (or nearest) hold-short node."""
        if not self.geo_bound or not self.hold_shorts:
            return None
        targets: list[str] = []
        if runway:
            node = self.hold_short_for(runway)
            if node:
                targets = [node]
        if not targets:
            targets = list(dict.fromkeys(self.hold_shorts.values()))
        best: float | None = None
        for node in targets:
            ll = self.node_latlon(node)
            if ll is None:
                continue
            d = _haversine_nm(lat, lon, ll[0], ll[1])
            if best is None or d < best:
                best = d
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


def _haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r_nm = 3440.065
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r_nm * math.asin(min(1.0, math.sqrt(a)))


def _local_en_nm(from_lat: float, from_lon: float, to_lat: float, to_lon: float) -> tuple[float, float]:
    """East/north offset in nm on a local tangent plane."""
    north_nm = (to_lat - from_lat) * 60.0
    cos_lat = math.cos(math.radians(from_lat))
    east_nm = (to_lon - from_lon) * 60.0 * max(0.2, cos_lat)
    return east_nm, north_nm


def _offset_nm(
    lat: float,
    lon: float,
    heading_deg: float,
    along_nm: float,
    cross_nm: float,
) -> tuple[float, float]:
    """Offset from lat/lon: along runway heading, cross = left of heading."""
    θ = math.radians(heading_deg)
    east_nm = along_nm * math.sin(θ) + cross_nm * math.cos(θ)
    north_nm = along_nm * math.cos(θ) - cross_nm * math.sin(θ)
    cos_lat = math.cos(math.radians(lat))
    dlat = north_nm / 60.0
    dlon = east_nm / (60.0 * max(0.2, cos_lat))
    return lat + dlat, lon + dlon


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
