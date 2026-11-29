from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from dtc.package import CasWaypoint
from dtc.projection import latlon_to_map, resolve_theater
from jtac.coords import a10_target_card, latlon_to_utm
from kneeboard.render import write_kneeboard_pages

HORNET = "FA-18C_hornet"
VIPER = "F-16C_50"
A10 = "A-10C_2"
AIRCRAFT = {HORNET, VIPER}
# A-10 has no native community-stable .dtc NAV writer here; use TheWay + CDU card.


def _label(name: str, limit: int) -> str:
    clean = re.sub(r"[^A-Z0-9]", "", name.upper()) or "WP"
    return clean[:limit]


def export_theway(waypoints: list[CasWaypoint]) -> str:
    rows = [
        {
            "id": i + 1,
            "name": wp.name,
            "lat": wp.lat,
            "long": wp.lon,
            "elev": round(wp.elev_m, 1),
        }
        for i, wp in enumerate(waypoints)
    ]
    return json.dumps(rows, indent=2)


def export_generic_json(meta: dict[str, Any], waypoints: list[CasWaypoint]) -> str:
    payload = dict(meta)
    payload["waypoints"] = [w.as_dict() for w in waypoints]
    return json.dumps(payload, indent=2)


def export_combatflite_points(waypoints: list[CasWaypoint]) -> str:
    # CombatFlite / WaypointManager style: x=lon, y=lat
    rows = [{"x": w.lon, "y": w.lat} for w in waypoints]
    return json.dumps(rows, indent=2)


def export_native_dtc(
    waypoints: list[CasWaypoint],
    *,
    aircraft: str,
    theater: str,
    cartridge_name: str,
) -> str:
    if aircraft not in AIRCRAFT:
        raise ValueError(f"unsupported aircraft for native DTC: {aircraft}")
    theater_key = resolve_theater(theater)
    if aircraft == HORNET:
        data = _hornet(waypoints, theater_key, cartridge_name)
    else:
        data = _viper(waypoints, theater_key, cartridge_name)
    return json.dumps({"name": "", "type": aircraft, "data": data}, indent=2)


def _hornet(waypoints: list[CasWaypoint], theater: str, name: str) -> dict[str, Any]:
    points = []
    sequences: list[dict[str, Any]] = [{}, {}, {}]
    for i, wp in enumerate(waypoints[:59]):
        n = i + 1
        x, y = latlon_to_map(theater, wp.lat, wp.lon)
        label = _label(wp.name, 5)
        point: dict[str, Any] = {
            "id": f"STPT{n}",
            "idOA": f"OA{n}",
            "idOA_Line": f"OA{n}Line",
            "wypt_num": n,
            "x": x,
            "y": y,
            "alt": int(round(wp.elev_m)),
            "note": "",
            "text_note": label,
            "R1": False,
            "R2": False,
            "R3": False,
            "altitudeType": 1,
            "velocityType": 3,
            "isOA": False,
            "OA_Range": 0,
            "OA_Bearing": 0,
            "OA_X": 0,
            "OA_Y": 0,
            "OA_Alt": 0,
            "OA_DeltaX": 0,
            "OA_DeltaY": 0,
            "OA_Bearing_Units": 1,
            "OA_Range_Units": 1,
            "OA_Elevation_Units": 1,
        }
        seq = 0
        point["R1"] = True
        point["R1_order"] = n
        sequences[seq][f"STPT{n}"] = {
            "route_num": 1,
            "wypt_num": n,
            "alt": int(round(wp.elev_m)),
            "altitudeType": 1,
            "speed": 463.0,
            "ETA": 0,
            "FIX_Time": False,
            "TGT": wp.role == "TGT",
        }
        points.append(point)
    return {
        "type": HORNET,
        "name": name[:32],
        "terrain": theater,
        "WYPT": {
            "mirror_NAV_PTS": False,
            "terrain": theater,
            "NAV_PTS": points,
            "NAV_ROUTE": sequences,
        },
    }


def _viper(waypoints: list[CasWaypoint], theater: str, name: str) -> dict[str, Any]:
    points = []
    for i, wp in enumerate(waypoints[:25]):
        x, y = latlon_to_map(theater, wp.lat, wp.lon)
        points.append(
            {
                "id": f"STPT{i + 1}",
                "x": x,
                "y": y,
                "alt": int(round(wp.elev_m)),
                "note": wp.name[:8],
            }
        )
    return {
        "type": VIPER,
        "name": name[:32],
        "terrain": theater,
        "MPD": {"NAV_PTS": points, "mirror_NAV_PTS": False},
    }


def export_a10_bundle(
    waypoints: list[CasWaypoint],
    meta: dict[str, Any],
) -> dict[str, str]:
    """
    A-10C/CII CAS bundle:
      - TheWay .tw (auto-type IP/HA/TGT/EGR into the CDU)
      - CDU / kneeboard card with UTM + L/L for TGT→SPI workflow
      - markpoints.json listing TGT as the SPI candidate
    True SADL 'red triangle' JTAC messages are ED-only; this is the external workaround.
    """
    tgt = next((w for w in waypoints if w.role == "TGT"), waypoints[-1] if waypoints else None)
    nine = meta.get("nine_line") or {}
    laser = None
    if isinstance(nine.get("line7"), str) and "laser" in nine["line7"].lower():
        # "laser, code 1688"
        parts = nine["line7"].replace(",", " ").split()
        for i, p in enumerate(parts):
            if p.lower() == "code" and i + 1 < len(parts):
                laser = parts[i + 1]
                break
    card = a10_target_card(
        callsign=str(meta.get("package_name") or "CAS"),
        jtac=str(meta.get("terminal") or meta.get("tasking") or "JTAC"),
        target_name=tgt.name if tgt else "TGT",
        lat=tgt.lat if tgt else 0.0,
        lon=tgt.lon if tgt else 0.0,
        elev_ft=tgt.elev_ft if tgt else 0.0,
        laser_code=laser,
        ip_name=str(nine.get("line1") or meta.get("package_name") or "IP"),
        fah=nine.get("final_attack_heading"),
    )
    marks = []
    for w in waypoints:
        utm = latlon_to_utm(w.lat, w.lon)
        marks.append(
            {
                "name": w.name,
                "role": w.role,
                "lat": w.lat,
                "lon": w.lon,
                "elev_ft": w.elev_ft,
                "elev_m": w.elev_m,
                "utm": utm.short(),
                "spi_candidate": w.role == "TGT",
                "notes": w.notes,
            }
        )
    return {
        "a10-cdu-card.txt": card,
        "a10-markpoints.json": json.dumps(
            {
                "aircraft": A10,
                "note": "Import .tw with TheWay, then set TGT as Mission steerpoint / SPI. SADL JTAC triangles require stock DCS JTAC.",
                "markpoints": marks,
                "nine_line": nine,
            },
            indent=2,
        ),
    }


def export_package(
    waypoints: list[CasWaypoint],
    meta: dict[str, Any],
    *,
    aircraft: str = HORNET,
    theater: str = "Caucasus",
) -> dict[str, str]:
    """Return mapping of filename → file contents for all export flavors."""
    pkg = meta.get("package_id") or meta.get("package_name") or "JTAC"
    safe = re.sub(r"[^A-Za-z0-9_-]+", "", str(pkg)) or "JTAC"
    cart_name = f"DCSATC-{safe}"[:32]
    files = {
        f"{safe}-theway.tw": export_theway(waypoints),
        f"{safe}-package.json": export_generic_json(meta, waypoints),
        f"{safe}-combatflite.json": export_combatflite_points(waypoints),
    }
    if aircraft in AIRCRAFT:
        files[f"{safe}-{aircraft}.dtc"] = export_native_dtc(
            waypoints,
            aircraft=aircraft,
            theater=theater,
            cartridge_name=cart_name,
        )
    if aircraft in {A10, "A-10C", "A-10C_2", "A-10CII"}:
        for name, body in export_a10_bundle(waypoints, meta).items():
            files[f"{safe}-{name}"] = body
    # Live kneeboard pilot copy (same path JTAC radio updates during flight)
    nine = meta.get("nine_line")
    if isinstance(nine, dict):
        try:
            write_kneeboard_pages(
                nine,
                aircraft_id=aircraft,
                aircraft_name=str(meta.get("aircraft_name") or aircraft),
                package_name=str(meta.get("package_name") or safe),
                tasking=str(meta.get("tasking") or ""),
                terminal=str(meta.get("terminal") or ""),
                callsign=str(meta.get("callsign") or ""),
                profile=str(meta.get("dcs_profile") or "DCS"),
                also_local=Path("exports") / "kneeboard",
                brief_number=int(meta.get("brief_number") or 1),
            )
        except Exception:
            pass
    return files


def default_dtc_dir(profile: str = "DCS") -> Path:
    from bridge.install import safe_profile_name

    home = Path(os.environ.get("USERPROFILE") or Path.home())
    sg = (home / "Saved Games").resolve()
    root = (sg / safe_profile_name(profile) / "DTC").resolve()
    if not root.is_relative_to(sg):
        raise ValueError(f"DTC path escapes Saved Games: {profile!r}")
    return root


def _safe_export_filename(name: str) -> str:
    base = Path(str(name)).name  # drop any directory components
    if not base or base in {".", ".."} or ".." in base:
        raise ValueError(f"invalid export filename: {name!r}")
    return base


def write_to_saved_games(
    files: dict[str, str],
    *,
    profile: str = "DCS",
    also_local: Path | None = None,
    dtc_dir: Path | None = None,
) -> list[Path]:
    primary = Path(dtc_dir).expanduser().resolve() if dtc_dir else default_dtc_dir(profile)
    out_dirs = [primary]
    if also_local is not None:
        out_dirs.append(Path(also_local).resolve())
    written: list[Path] = []
    for folder in out_dirs:
        folder.mkdir(parents=True, exist_ok=True)
        folder_res = folder.resolve()
        for name, body in files.items():
            safe_name = _safe_export_filename(name)
            path = (folder_res / safe_name).resolve()
            if not path.is_relative_to(folder_res):
                raise ValueError(f"export path escapes folder: {name!r}")
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(body, encoding="utf-8")
            os.replace(tmp, path)
            written.append(path)
    return written