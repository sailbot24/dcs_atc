from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# Coarse aircraft defaults when Export payload is empty
_TYPE_DEFAULTS: dict[str, dict[str, Any]] = {
    "A-10C": {"role": "cas", "weapons_tag": "ag", "burn_kg_per_min": 25.0},
    "A-10C_2": {"role": "cas", "weapons_tag": "ag", "burn_kg_per_min": 25.0},
    "A-10CII": {"role": "cas", "weapons_tag": "ag", "burn_kg_per_min": 25.0},
    "F-16C_50": {"role": "fighter", "weapons_tag": "mixed", "burn_kg_per_min": 40.0},
    "FA-18C_hornet": {"role": "fighter", "weapons_tag": "mixed", "burn_kg_per_min": 45.0},
    "F-15ESE": {"role": "strike", "weapons_tag": "mixed", "burn_kg_per_min": 55.0},
    "AH-64D_BLK_II": {"role": "cas", "weapons_tag": "ag", "burn_kg_per_min": 20.0},
}


@dataclass
class PilotCapability:
    aircraft_id: str | None = None
    role: str = "unknown"  # cas | fighter | strike | unknown
    fuel_kg: float | None = None
    fuel_source: str = "none"  # jet | spoken | default | none
    weapons_tag: str = "unknown"  # ag | aa | mixed | gun_only | unknown
    weapons_source: str = "none"
    weapons_detail: list[str] = field(default_factory=list)
    playtime_min: int | None = None
    spoken_fuel_kg: float | None = None
    spoken_weapons: str | None = None
    mismatch_notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "aircraft_id": self.aircraft_id,
            "role": self.role,
            "fuel_kg": self.fuel_kg,
            "fuel_source": self.fuel_source,
            "weapons_tag": self.weapons_tag,
            "weapons_source": self.weapons_source,
            "weapons_detail": list(self.weapons_detail),
            "playtime_min": self.playtime_min,
            "mismatch_notes": list(self.mismatch_notes),
        }


def _defaults_for(aircraft_id: str | None) -> dict[str, Any]:
    if not aircraft_id:
        return {"role": "unknown", "weapons_tag": "unknown", "burn_kg_per_min": 35.0}
    if aircraft_id in _TYPE_DEFAULTS:
        return dict(_TYPE_DEFAULTS[aircraft_id])
    for key, val in _TYPE_DEFAULTS.items():
        if key in aircraft_id or aircraft_id in key:
            return dict(val)
    return {"role": "unknown", "weapons_tag": "unknown", "burn_kg_per_min": 35.0}


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _wstype_levels(station: dict[str, Any]) -> tuple[int, int, int, int] | None:
    """wsType from an explicit block, or from LoGetPayloadInfo's weapon table stored as name."""
    raw = station.get("wstype")
    if not isinstance(raw, dict):
        name = station.get("name")
        if isinstance(name, dict):
            raw = name
        elif any(k in station for k in ("level1", "level2", "level3", "level4")):
            raw = station
        else:
            return None
    levels = (
        _as_int(raw.get("level1")),
        _as_int(raw.get("level2")),
        _as_int(raw.get("level3")),
        _as_int(raw.get("level4")),
    )
    if levels == (0, 0, 0, 0):
        return None
    return levels


def _tag_from_wstype(levels: tuple[int, int, int, int]) -> str | None:
    """Map DCS wsTypes.lua weapon levels to aa | ag | gun. None means not ordnance."""
    level1, level2, level3, _level4 = levels
    if level3 == 43:  # wsType_FuelTank
        return None
    if level1 != 4:  # wsType_Weapon
        return None
    if level2 == 4:  # wsType_Missile
        if level3 in {7, 100}:  # AA, AA training
            return "aa"
        if level3 in {8, 101}:  # air-to-surface, AS training
            return "ag"
        return None
    if level2 in {5, 7, 8}:  # bomb, rockets, torpedo
        return "ag"
    if level2 == 6 or (level2 == 15 and level3 == 46):  # shell or cannon pod
        return "gun"
    if level2 == 15:  # jammer, TGP, smoke, chute
        return None
    return None


def classify_payload_stations(stations: list[dict[str, Any]] | None) -> tuple[str, list[str]]:
    """Return (weapons_tag, detail names) from Export payload stations."""
    if not stations:
        return "unknown", []
    details: list[str] = []
    ag = aa = gun = False
    for st in stations:
        if not isinstance(st, dict):
            continue
        levels = _wstype_levels(st)
        if levels is not None or isinstance(st.get("name"), dict):
            kind = _tag_from_wstype(levels) if levels is not None else None
            if kind is None:
                continue
            label = st.get("name") if isinstance(st.get("name"), str) and st.get("name") else kind
            details.append(str(label))
            if kind == "aa":
                aa = True
            elif kind == "ag":
                ag = True
            elif kind == "gun":
                gun = True
            continue
        name = str(st.get("name") or st.get("CLSID") or st.get("clsid") or "").lower()
        if not name or name in {"nil", "none", "<empty>", "empty"}:
            continue
        details.append(str(st.get("name") or st.get("CLSID") or name))
        if any(k in name for k in ("aim-", "aim9", "aim7", "aim120", "sidewinder", "sparrow", "amraam", "python", "r-73", "r-77")):
            aa = True
        elif any(k in name for k in ("gbu", "mk-", "mk_", "jdam", "maverick", "agm-", "cbu", "rocket", "hydra", "hellfire", "sdb", "bomb")):
            ag = True
        elif "gun" in name or "gau" in name:
            gun = True
        else:
            # Unknown store — treat as AG-capable if looks like munition
            if "tank" not in name and "fuel" not in name and "pod" not in name:
                ag = True
    if ag and aa:
        return "mixed", details
    if aa:
        return "aa", details
    if ag:
        return "ag", details
    if gun:
        return "gun_only", details
    return "unknown", details


def _parse_spoken_fuel_kg(slots: dict[str, Any] | None) -> float | None:
    if not slots:
        return None
    if slots.get("fuel_kg") is not None:
        try:
            return float(slots["fuel_kg"])
        except (TypeError, ValueError):
            pass
    if slots.get("fuel_lbs") is not None:
        try:
            return float(slots["fuel_lbs"]) * 0.453592
        except (TypeError, ValueError):
            pass
    return None


def merge_capability(
    *,
    aircraft_id: str | None,
    jet_fuel_kg: float | None = None,
    jet_weapons_tag: str | None = None,
    jet_weapons_detail: list[str] | None = None,
    spoken_slots: dict[str, Any] | None = None,
) -> PilotCapability:
    """Jet telemetry wins over spoken check-in when both present."""
    defaults = _defaults_for(aircraft_id)
    spoken = spoken_slots or {}
    spoken_fuel = _parse_spoken_fuel_kg(spoken)
    spoken_weapons = spoken.get("weapons")
    spoken_play = spoken.get("playtime_min")
    notes: list[str] = []

    cap = PilotCapability(aircraft_id=aircraft_id, role=str(defaults["role"]))

    if jet_fuel_kg is not None and jet_fuel_kg >= 0:
        cap.fuel_kg = float(jet_fuel_kg)
        cap.fuel_source = "jet"
        if spoken_fuel is not None and abs(spoken_fuel - cap.fuel_kg) > max(50.0, 0.08 * cap.fuel_kg):
            notes.append(f"spoken fuel {spoken_fuel:.0f} kg vs jet {cap.fuel_kg:.0f} kg — using jet")
            cap.spoken_fuel_kg = spoken_fuel
    elif spoken_fuel is not None:
        cap.fuel_kg = spoken_fuel
        cap.fuel_source = "spoken"
        cap.spoken_fuel_kg = spoken_fuel
    else:
        # Soft default: assume ~60% tanks if unknown (tasking still works)
        cap.fuel_kg = None
        cap.fuel_source = "none"

    jet_tag = (jet_weapons_tag or "").lower() or None
    if jet_tag and jet_tag != "unknown":
        cap.weapons_tag = jet_tag
        cap.weapons_source = "jet"
        cap.weapons_detail = list(jet_weapons_detail or [])
        if spoken_weapons:
            cap.spoken_weapons = str(spoken_weapons)
            notes.append("spoken ordnance ignored — jet payload is source of truth")
    elif spoken_weapons:
        cap.spoken_weapons = str(spoken_weapons)
        low = str(spoken_weapons).lower()
        if any(k in low for k in ("aim", "sidewinder", "amraam", "fox")):
            cap.weapons_tag = "aa"
        elif any(k in low for k in ("gbu", "mk", "maverick", "rocket", "hellfire", "bomb", "jdam")):
            cap.weapons_tag = "ag"
        else:
            cap.weapons_tag = str(defaults["weapons_tag"])
        cap.weapons_source = "spoken"
    else:
        cap.weapons_tag = str(defaults["weapons_tag"])
        cap.weapons_source = "default"

    if spoken_play is not None:
        try:
            cap.playtime_min = int(spoken_play)
        except (TypeError, ValueError):
            cap.playtime_min = None
    if cap.playtime_min is None and cap.fuel_kg is not None:
        burn = float(defaults.get("burn_kg_per_min") or 35.0)
        # Reserve ~20% for RTB
        usable = max(0.0, cap.fuel_kg * 0.8)
        cap.playtime_min = max(5, int(usable / burn))

    cap.mismatch_notes = notes
    return cap
