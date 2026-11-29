from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_THEATER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_ICAO_RE = re.compile(r"^[A-Za-z0-9]{3,4}$")


def safe_theater_name(name: str | None, *, default: str = "caucasus") -> str:
    """Reject path traversal / odd slugs for theater directory names."""
    raw = (default if name is None else str(name)).strip()
    if not _THEATER_RE.fullmatch(raw):
        raise ValueError(f"invalid theater name: {name!r}")
    return raw


def safe_icao(icao: str | None) -> str | None:
    """Normalize ICAO; return None if not a safe 3–4 char code."""
    if icao is None:
        return None
    key = str(icao).strip().upper()
    if not _ICAO_RE.fullmatch(key):
        return None
    return key


def theater_path(name: str = "caucasus") -> Path:
    safe = safe_theater_name(name)
    root = Path(__file__).resolve().parent / "theaters"
    path = (root / safe).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"theater path escapes data root: {name!r}")
    return path


def load_theater(name: str = "caucasus") -> dict[str, Any]:
    root = theater_path(name)
    airports = _read_json(root / "airports.json")
    frequencies = _read_json(root / "frequencies.json")
    nav = _read_json(root / "navdata.json")
    agencies = _read_json(root / "agencies.json")
    map_path = root / "map.json"
    theater_map = _read_json(map_path) if map_path.exists() else _default_map(airports)
    taxi_path = root / "taxi_networks.json"
    taxi_networks = _read_json(taxi_path) if taxi_path.exists() else {"airports": {}}
    return {
        "name": name,
        "airports": airports,
        "frequencies": frequencies,
        "navdata": nav,
        "agencies": agencies,
        "map": theater_map,
        "taxi_networks": taxi_networks,
        "root": root,
    }


def _default_map(airports: dict[str, Any]) -> dict[str, Any]:
    pts = airports.get("airports") or []
    if not pts:
        return {
            "name": "AO",
            "bounds": {"south": 41.0, "west": 41.0, "north": 43.0, "east": 44.0},
            "grid_deg": 0.5,
        }
    lats = [float(a["lat"]) for a in pts]
    lons = [float(a["lon"]) for a in pts]
    pad = 0.25
    return {
        "name": "AO",
        "bounds": {
            "south": min(lats) - pad,
            "west": min(lons) - pad,
            "north": max(lats) + pad,
            "east": max(lons) + pad,
        },
        "grid_deg": 0.25,
    }


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)