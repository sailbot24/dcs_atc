from __future__ import annotations

from typing import Any

from dtc.export import A10, HORNET, VIPER

# Module id → planner profile. Selecting a jet drives export + cockpit workflow.
AIRCRAFT_CATALOG: list[dict[str, Any]] = [
    {
        "id": HORNET,
        "name": "F/A-18C Hornet",
        "family": "navy",
        "load_method": "dtc",
        "exports": ["dtc", "theway", "json"],
        "default_include_hold": True,
        "default_include_bullseye": False,
        "supports_spi": False,
        "blurb": "Native .dtc into Saved Games\\DCS\\DTC — load from MUMI/DTC page.",
        "cockpit_steps": [
            "Live kneeboard: each new 9-line overwrites your pilot copy page — cycle kneeboard to refresh.",
            "Export also writes a Hornet .dtc into Saved Games\\DCS\\DTC.",
            "In the jet, open the DTC / MUMI page and LOAD the cartridge.",
            "Sequence 1 has IP → HA → TGT → EGR. Select TGT when running the attack.",
        ],
    },
    {
        "id": VIPER,
        "name": "F-16C Viper",
        "family": "usaf",
        "load_method": "dtc",
        "exports": ["dtc", "theway", "json"],
        "default_include_hold": True,
        "default_include_bullseye": False,
        "supports_spi": False,
        "blurb": "Native .dtc steerpoints — load from the DTE/DTC page.",
        "cockpit_steps": [
            "Live kneeboard: each new 9-line overwrites your pilot copy page — cycle kneeboard to refresh.",
            "Export also writes a Viper .dtc into Saved Games\\DCS\\DTC.",
            "In the jet, LOAD the cartridge on the DTE/DTC page.",
            "Steerpoints are IP, HA, TGT, EGR in order — dial to TGT for the attack.",
        ],
    },
    {
        "id": A10,
        "name": "A-10C / A-10C II",
        "family": "usaf",
        "load_method": "theway_spi",
        "exports": ["theway", "a10_card", "json"],
        "default_include_hold": True,
        "default_include_bullseye": False,
        "supports_spi": True,
        "blurb": "TheWay + live kneeboard 9-line. SADL red-triangle is ED-only; TGT is SPI'd from TheWay/CDU.",
        "cockpit_steps": [
            "Live kneeboard: when Pointer passes a 9-line, your kneeboard card fills in / updates automatically.",
            "In DCS, flip kneeboard page away and back to see the new brief.",
            "Use TheWay .tw for IP/HA/TGT/EGR into the CDU, then SPI TGT.",
            "Match TGP laser code from the card (e.g. 1688) if laser mark is briefed.",
        ],
    },
    {
        "id": "AH-64D_BLK_II",
        "name": "AH-64D Apache",
        "family": "army",
        "load_method": "theway",
        "exports": ["theway", "json"],
        "default_include_hold": False,
        "default_include_bullseye": False,
        "supports_spi": True,
        "blurb": "TheWay waypoint entry for CPG/PLT. Use TGT as the attack point.",
        "cockpit_steps": [
            "Export writes a TheWay .tw file.",
            "Run TheWay and transfer waypoints into the Apache.",
            "Select TGT as the point for TADS / attack geometry.",
            "Match laser code from the 9-line if using laser designation.",
        ],
    },
    {
        "id": "F-15ESE",
        "name": "F-15E Strike Eagle",
        "family": "usaf",
        "load_method": "theway",
        "exports": ["theway", "json"],
        "default_include_hold": True,
        "default_include_bullseye": False,
        "supports_spi": False,
        "blurb": "TheWay route load (A/B/C style planning still manual in jet).",
        "cockpit_steps": [
            "Export writes a TheWay .tw file.",
            "Transfer with TheWay while in the jet.",
            "Use TGT as the target steerpoint on your chosen route.",
        ],
    },
]


def get_aircraft(aircraft_id: str) -> dict[str, Any] | None:
    for a in AIRCRAFT_CATALOG:
        if a["id"] == aircraft_id:
            return a
    return None


def list_aircraft() -> list[dict[str, Any]]:
    return list(AIRCRAFT_CATALOG)


def supports_native_dtc(aircraft: dict[str, Any] | None) -> bool:
    if not aircraft:
        return False
    exports = aircraft.get("exports") or []
    return "dtc" in exports or str(aircraft.get("load_method") or "") == "dtc"


def _fragment_in(needle: str, haystack: str) -> bool:
    """True when ``needle`` is a real module fragment of ``haystack``.

    A one-digit wsType level (``"1"`` for every aircraft) is a substring of
    ``FA-18C_hornet``, ``F-16C_50``, and ``A-10C_2``. That must not select a jet.
    """
    if len(needle) < 4 or needle.isdigit():
        return False
    return needle in haystack


def resolve_aircraft_id(raw: str | None) -> str | None:
    """Map a DCS TypeName / unit type string onto a catalog id."""
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if get_aircraft(text):
        return text
    # Common aliases
    aliases = {
        "A-10C": A10,
        "A-10CII": A10,
        "A-10C_2": A10,
        "F-16C": VIPER,
        "F-16C_50": VIPER,
        "FA-18C_hornet": HORNET,
        "F/A-18C": HORNET,
    }
    if text in aliases:
        return aliases[text]
    # Live Export's Type table is a wsType, not a module id.
    if text.isdigit():
        return None
    upper = text.upper()
    for a in AIRCRAFT_CATALOG:
        aid = str(a["id"])
        name = str(a.get("name") or "")
        if aid.upper() == upper or _fragment_in(upper, aid.upper()) or aid.upper() in upper:
            return aid
        if name and (_fragment_in(upper, name.upper()) or name.upper() in upper):
            return aid
    return None