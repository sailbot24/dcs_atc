"""Render DCS-ATC taxi diagrams from taxi_networks.json (no third-party chart assets)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from PIL import Image, ImageDraw, ImageFont

WIDTH = 1024
HEIGHT = 1536


def theater_charts_dir(theater: str = "caucasus") -> Path:
    from data.loader import theater_path

    return theater_path(theater) / "charts"


def taxi_networks_path(theater: str = "caucasus") -> Path:
    from data.loader import theater_path

    return theater_path(theater) / "taxi_networks.json"


def load_taxi_networks(theater: str = "caucasus") -> dict[str, Any]:
    path = taxi_networks_path(theater)
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def taxi_chart_filename(icao: str) -> str:
    from data.loader import safe_icao

    key = safe_icao(icao)
    if key is None:
        raise ValueError(f"invalid ICAO for taxi chart: {icao!r}")
    return f"02_DCS-ATC_TAXI_{key}.png"


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    import os

    windir = os.environ.get("WINDIR", r"C:\Windows")
    fonts_dir = Path(windir) / "Fonts"
    names = (
        ["consolab.ttf", "arialbd.ttf", "segoeuib.ttf"]
        if bold
        else ["consola.ttf", "arial.ttf", "segoeui.ttf"]
    )
    for name in names:
        path = fonts_dir / name
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _xy(node: list[float] | tuple[float, float], margin: float = 80.0) -> tuple[float, float]:
    """Map normalized 0–1 node into portrait canvas (diagram area above footer)."""
    diagram_h = HEIGHT * 0.72
    x = margin + float(node[0]) * (WIDTH - 2 * margin)
    y = 120 + float(node[1]) * (diagram_h - 40)
    return x, y


def svg_points_for_nodes(
    nodes: dict[str, Any],
    node_path: list[str] | tuple[str, ...],
) -> list[tuple[float, float]]:
    """Map diagram node ids → SVG canvas coordinates (same space as render_taxi_svg)."""
    out: list[tuple[float, float]] = []
    for nid in node_path:
        xy = nodes.get(nid)
        if not isinstance(xy, (list, tuple)) or len(xy) < 2:
            continue
        out.append(_xy((float(xy[0]), float(xy[1]))))
    return out


def taxi_path_highlight_markup(
    points: list[tuple[float, float]],
    *,
    runway: str = "",
    source: str = "graph",
    taxiway_names: list[str] | None = None,
) -> str:
    """SVG ``<g>`` overlay for a computed taxi path (extensible id/data attrs)."""
    if len(points) < 2:
        return ""
    pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
    via = escape(", ".join(taxiway_names or []))
    rw = escape(str(runway or ""))
    src = escape(str(source or "graph"))
    return (
        f'<g id="dcs-atc-taxi-path" class="taxi-path-highlight" '
        f'data-runway="{rw}" data-source="{src}" data-via="{via}">'
        f'<polyline points="{pts}" fill="none" stroke="#7dffa0" stroke-width="16" '
        f'stroke-linecap="round" stroke-linejoin="round" opacity="0.35"/>'
        f'<polyline points="{pts}" fill="none" stroke="#b8ffd0" stroke-width="5" '
        f'stroke-linecap="round" stroke-linejoin="round"/>'
        f'<circle cx="{points[0][0]:.1f}" cy="{points[0][1]:.1f}" r="9" '
        f'fill="#0b0f0c" stroke="#7dffa0" stroke-width="2"/>'
        f'<circle cx="{points[-1][0]:.1f}" cy="{points[-1][1]:.1f}" r="9" '
        f'fill="#7dffa0" stroke="#0b0f0c" stroke-width="2"/>'
        f"</g>"
    )


def inject_taxi_path_highlight(
    svg: str,
    points: list[tuple[float, float]],
    *,
    runway: str = "",
    source: str = "graph",
    taxiway_names: list[str] | None = None,
) -> str:
    """Inject (or replace) the live path overlay on an existing chart SVG."""
    markup = taxi_path_highlight_markup(
        points, runway=runway, source=source, taxiway_names=taxiway_names
    )
    if not markup:
        return svg
    # Drop a previous overlay so refresh stays idempotent.
    start = svg.find('<g id="dcs-atc-taxi-path"')
    if start >= 0:
        end = svg.find("</g>", start)
        if end >= 0:
            svg = svg[:start] + svg[end + 4 :]
    close = svg.rfind("</svg>")
    if close < 0:
        return svg + "\n" + markup
    return svg[:close] + markup + "\n" + svg[close:]


def apply_path_highlight(
    svg: str,
    net: dict[str, Any],
    path: dict[str, Any] | None,
) -> str:
    """Highlight ``path['node_path']`` on ``svg`` using network node coordinates."""
    if not path:
        return svg
    nodes = net.get("nodes") or {}
    node_path = path.get("node_path") or []
    points = svg_points_for_nodes(nodes, list(node_path))
    if len(points) < 2:
        return svg
    return inject_taxi_path_highlight(
        svg,
        points,
        runway=str(path.get("runway") or ""),
        source=str(path.get("source") or "graph"),
        taxiway_names=list(path.get("taxiway_names") or []),
    )


def render_taxi_svg(net: dict[str, Any], *, path: dict[str, Any] | None = None) -> str:
    icao = escape(str(net.get("icao") or ""))
    name = escape(str(net.get("name") or icao))
    source = str(net.get("sign_source") or "derived")
    footer = "DCS-ATC · in-game signs" if source == "in_game" else "DCS-ATC · derived layout"
    active = escape(str(net.get("active_runway") or ""))
    nodes = net.get("nodes") or {}
    segments = net.get("segments") or []
    hold_shorts = net.get("hold_shorts") or []
    routes = net.get("routes") or {}
    rw_key = f"to_runway_{net.get('active_runway')}"
    route = list(path.get("taxiway_names") or []) if path else []
    if not route:
        route = routes.get(rw_key) or next(
            (v for k, v in routes.items() if k.startswith("to_runway_")),
            [],
        )

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'width="{WIDTH}" height="{HEIGHT}">',
        '<rect width="100%" height="100%" fill="#0b0f0c"/>',
        f'<text x="48" y="48" fill="#e8e8e8" font-family="Consolas,monospace" font-size="28" font-weight="700">'
        f"{icao}  {name}</text>",
        f'<text x="48" y="78" fill="#8fbf8f" font-family="Consolas,monospace" font-size="16">'
        f"ACTIVE RWY {active}  ·  TAXI VIA {escape(', '.join(route))}</text>",
    ]

    # Runway bar from rwy_a → rwy_b if present
    if "rwy_a" in nodes and "rwy_b" in nodes:
        ax, ay = _xy(nodes["rwy_a"])
        bx, by = _xy(nodes["rwy_b"])
        parts.append(
            f'<line x1="{ax:.1f}" y1="{ay:.1f}" x2="{bx:.1f}" y2="{by:.1f}" '
            f'stroke="#c8c8c8" stroke-width="18" stroke-linecap="square"/>'
        )
        parts.append(
            f'<line x1="{ax:.1f}" y1="{ay:.1f}" x2="{bx:.1f}" y2="{by:.1f}" '
            f'stroke="#3a3a3a" stroke-width="2" stroke-dasharray="12 10"/>'
        )

    # Apron blob
    if "apron" in nodes:
        ax, ay = _xy(nodes["apron"])
        parts.append(
            f'<rect x="{ax-55:.1f}" y="{ay-35:.1f}" width="110" height="70" '
            f'rx="6" fill="#1a2a1a" stroke="#4a6a4a" stroke-width="2"/>'
        )
        parts.append(
            f'<text x="{ax:.1f}" y="{ay+5:.1f}" fill="#9fbf9f" text-anchor="middle" '
            f'font-family="Consolas,monospace" font-size="14">APRON</text>'
        )

    for seg in segments:
        a = nodes.get(seg.get("from"))
        b = nodes.get(seg.get("to"))
        if not a or not b:
            continue
        x1, y1 = _xy(a)
        x2, y2 = _xy(b)
        label = escape(str(seg.get("name") or ""))
        fr = escape(str(seg.get("from") or ""))
        to = escape(str(seg.get("to") or ""))
        parts.append(
            f'<line class="taxi-seg" data-from="{fr}" data-to="{to}" data-taxiway="{label}" '
            f'x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="#6a9a6a" stroke-width="10" stroke-linecap="round"/>'
        )
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        short = label[:1] if label else "?"
        parts.append(
            f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="12" fill="#0b0f0c" stroke="#8fbf8f" stroke-width="1.5"/>'
        )
        parts.append(
            f'<text x="{mx:.1f}" y="{my+4:.1f}" fill="#cfe8cf" text-anchor="middle" '
            f'font-family="Consolas,monospace" font-size="12" font-weight="700">{short}</text>'
        )

    for hs in hold_shorts:
        node_id = hs.get("node") or f"hs_{hs.get('runway')}"
        n = nodes.get(node_id)
        if not n:
            continue
        x, y = _xy(n)
        rw = escape(str(hs.get("runway") or ""))
        parts.append(
            f'<rect x="{x-22:.1f}" y="{y-10:.1f}" width="44" height="20" fill="#5a2020" stroke="#ff6a6a" stroke-width="1.5"/>'
        )
        parts.append(
            f'<text x="{x:.1f}" y="{y+5:.1f}" fill="#ffc8c8" text-anchor="middle" '
            f'font-family="Consolas,monospace" font-size="11">HS {rw}</text>'
        )

    # North arrow
    parts.append(
        '<g transform="translate(940,140)">'
        '<polygon points="0,-28 10,10 -10,10" fill="#ddd"/>'
        '<text x="0" y="28" fill="#aaa" text-anchor="middle" font-family="Consolas,monospace" font-size="14">N</text>'
        "</g>"
    )

    # Legend / route box
    y0 = HEIGHT * 0.78
    parts.append(
        f'<rect x="40" y="{y0:.0f}" width="{WIDTH-80}" height="280" fill="#111611" stroke="#2a3a2a"/>'
    )
    parts.append(
        f'<text x="60" y="{y0+36:.0f}" fill="#ddd" font-family="Consolas,monospace" font-size="18" font-weight="700">'
        f"VFR DEPARTURE TAXI</text>"
    )
    route_txt = escape(", ".join(route) if route else "—")
    parts.append(
        f'<text x="60" y="{y0+70:.0f}" fill="#8fbf8f" font-family="Consolas,monospace" font-size="16">'
        f"Via {route_txt}, hold short runway {active}</text>"
    )
    twys = ", ".join(net.get("taxiways") or [])
    parts.append(
        f'<text x="60" y="{y0+110:.0f}" fill="#888" font-family="Consolas,monospace" font-size="14">'
        f"Taxiways: {escape(twys)}</text>"
    )
    parts.append(
        f'<text x="60" y="{y0+150:.0f}" fill="#666" font-family="Consolas,monospace" font-size="13">'
        f"{escape(footer)} · for DCS World use only</text>"
    )
    parts.append(
        f'<text x="60" y="{y0+185:.0f}" fill="#555" font-family="Consolas,monospace" font-size="12">'
        f"ATC speaks in-game sign names where painted; derived elsewhere.</text>"
    )
    if path and (path.get("node_path") or []):
        pts = svg_points_for_nodes(nodes, list(path.get("node_path") or []))
        markup = taxi_path_highlight_markup(
            pts,
            runway=str(path.get("runway") or net.get("active_runway") or ""),
            source=str(path.get("source") or "graph"),
            taxiway_names=list(path.get("taxiway_names") or route),
        )
        if markup:
            parts.append(markup)
    parts.append("</svg>")
    return "\n".join(parts)


def render_taxi_png(net: dict[str, Any]) -> Image.Image:
    """Pillow redraw from the same network (no cairosvg dependency)."""
    img = Image.new("RGB", (WIDTH, HEIGHT), "#0b0f0c")
    draw = ImageDraw.Draw(img)
    title = _font(28, bold=True)
    body = _font(16)
    small = _font(13)
    tiny = _font(12)

    icao = str(net.get("icao") or "")
    name = str(net.get("name") or icao)
    source = str(net.get("sign_source") or "derived")
    footer = "DCS-ATC · in-game signs" if source == "in_game" else "DCS-ATC · derived layout"
    active = str(net.get("active_runway") or "")
    nodes = net.get("nodes") or {}
    segments = net.get("segments") or []
    hold_shorts = net.get("hold_shorts") or []
    routes = net.get("routes") or {}
    rw_key = f"to_runway_{net.get('active_runway')}"
    route = routes.get(rw_key) or next(
        (v for k, v in routes.items() if k.startswith("to_runway_")),
        [],
    )

    draw.text((48, 28), f"{icao}  {name}", font=title, fill="#e8e8e8")
    draw.text(
        (48, 64),
        f"ACTIVE RWY {active}  ·  TAXI VIA {', '.join(route)}",
        font=body,
        fill="#8fbf8f",
    )

    if "rwy_a" in nodes and "rwy_b" in nodes:
        ax, ay = _xy(nodes["rwy_a"])
        bx, by = _xy(nodes["rwy_b"])
        draw.line([(ax, ay), (bx, by)], fill="#c8c8c8", width=18)

    if "apron" in nodes:
        ax, ay = _xy(nodes["apron"])
        draw.rounded_rectangle([ax - 55, ay - 35, ax + 55, ay + 35], radius=6, fill="#1a2a1a", outline="#4a6a4a")
        draw.text((ax - 28, ay - 8), "APRON", font=small, fill="#9fbf9f")

    for seg in segments:
        a = nodes.get(seg.get("from"))
        b = nodes.get(seg.get("to"))
        if not a or not b:
            continue
        x1, y1 = _xy(a)
        x2, y2 = _xy(b)
        draw.line([(x1, y1), (x2, y2)], fill="#6a9a6a", width=10)
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        label = str(seg.get("name") or "?")[:1]
        draw.ellipse([mx - 12, my - 12, mx + 12, my + 12], fill="#0b0f0c", outline="#8fbf8f")
        draw.text((mx - 4, my - 7), label, font=tiny, fill="#cfe8cf")

    for hs in hold_shorts:
        node_id = hs.get("node") or f"hs_{hs.get('runway')}"
        n = nodes.get(node_id)
        if not n:
            continue
        x, y = _xy(n)
        rw = str(hs.get("runway") or "")
        draw.rectangle([x - 22, y - 10, x + 22, y + 10], fill="#5a2020", outline="#ff6a6a")
        draw.text((x - 16, y - 7), f"HS {rw}", font=tiny, fill="#ffc8c8")

    # North
    draw.polygon([(940, 112), (950, 150), (930, 150)], fill="#dddddd")
    draw.text((934, 158), "N", font=small, fill="#aaaaaa")

    y0 = int(HEIGHT * 0.78)
    draw.rectangle([40, y0, WIDTH - 40, y0 + 280], fill="#111611", outline="#2a3a2a")
    draw.text((60, y0 + 20), "VFR DEPARTURE TAXI", font=title, fill="#dddddd")
    draw.text(
        (60, y0 + 60),
        f"Via {', '.join(route) if route else '—'}, hold short runway {active}",
        font=body,
        fill="#8fbf8f",
    )
    twys = ", ".join(net.get("taxiways") or [])
    draw.text((60, y0 + 100), f"Taxiways: {twys}", font=small, fill="#888888")
    draw.text((60, y0 + 140), f"{footer} · for DCS World use only", font=small, fill="#666666")
    draw.text(
        (60, y0 + 175),
        "ATC speaks in-game sign names where painted; derived elsewhere.",
        font=tiny,
        fill="#555555",
    )
    return img


def write_svg_file(net: dict[str, Any], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_taxi_svg(net), encoding="utf-8")
    return path


def generate_all_svgs(theater: str = "caucasus") -> list[Path]:
    data = load_taxi_networks(theater)
    out_dir = theater_charts_dir(theater)
    written: list[Path] = []
    for icao, net in (data.get("airports") or {}).items():
        written.append(write_svg_file(net, out_dir / f"{icao}.svg"))
    return written
