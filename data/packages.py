from __future__ import annotations

import json
from typing import Any

from data.loader import load_theater, theater_path


def load_packages(theater: str) -> list[dict[str, Any]]:
    """JTAC/CAS package defs for the theater (file or agencies.json fallback)."""
    path = theater_path(theater) / "jtac_packages.json"
    if not path.exists():
        th = load_theater(theater)
        jt = th["agencies"]["jtac"]
        return [
            {
                "id": "default",
                "name": f"{jt.get('ip_name', 'JTAC')} package",
                "tasking_callsign": jt["tasking_callsign"],
                "terminal_callsign": jt["terminal_callsign"],
                "tasking_frequency_mhz": jt.get("tasking_frequency_mhz"),
                "terminal_frequency_mhz": jt.get("terminal_frequency_mhz"),
                "ip_name": jt.get("ip_name", "IP"),
                "ip": jt.get("ip") or {},
                "mark": jt.get("mark", "no mark"),
                "laser_code": jt.get("laser_code"),
                "friendly_coalition": jt.get("friendly_coalition", 2),
                "default_target": {"name": "TGT", "lat": 41.65, "lon": 41.72, "elev_ft": 300},
                "notes": "Generated from agencies.json",
            }
        ]
    return list(json.loads(path.read_text(encoding="utf-8"))["packages"])
