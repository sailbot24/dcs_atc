from __future__ import annotations

import math
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from bridge.ingest import TelemetryFrame


def _haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r_nm = 3440.065
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r_nm * math.asin(min(1.0, math.sqrt(a)))


def nearest_airport(
    lat: float,
    lon: float,
    airports: list[dict[str, Any]],
    *,
    max_nm: float = 12.0,
) -> dict[str, Any] | None:
    """Pick the closest theater airport within ``max_nm`` of a lat/lon fix.

    Used by the map payload so the UI never invents a sticky home field
    (e.g. Batumi) when Export places the jet elsewhere.
    """
    if abs(lat) < 0.01 and abs(lon) < 0.01:
        return None
    best: dict[str, Any] | None = None
    best_nm = float(max_nm)
    for raw in airports or []:
        try:
            a_lat = float(raw["lat"])
            a_lon = float(raw["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        icao = str(raw.get("icao") or "").upper()
        if not icao:
            continue
        nm = _haversine_nm(lat, lon, a_lat, a_lon)
        if nm < best_nm:
            best_nm = nm
            best = {
                "icao": icao,
                "name": str(raw.get("name") or icao),
                "lat": a_lat,
                "lon": a_lon,
                "range_nm": round(nm, 3),
            }
    return best


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlmb = math.radians(lon2 - lon1)
    y = math.sin(dlmb) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlmb)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


# LoGetWorldObjects Type.level1 (wsTypes.lua), forwarded as unit["type"] by the bridge.
_WSTYPE_AIR = "1"
_WSTYPE_SURFACE = frozenset({"2", "3", "5"})  # ground, navy, static
_WSTYPE_DROP = frozenset({"4", "6"})  # weapon, destroyed


def _module_name(raw: Any) -> str | None:
    """Aircraft module id from Export. A bare wsType level ("1") is not one."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.isdigit():
        return None
    return text


def _ownship_module(payload: dict[str, Any]) -> str | None:
    """First real module id on a self-data or human-track record."""
    for key in ("type_name", "type"):
        name = _module_name(payload.get(key))
        if name:
            return name
    return None


def coalition_int(value: Any) -> int | None:
    """DCS CoalitionID as int. 0 neutral, 1 red, 2 blue. None if missing."""
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def is_neutral_coalition(value: Any) -> bool:
    """True for DCS neutral (CoalitionID 0). Not a threat and not a friendly."""
    return coalition_int(value) == 0


# Internal fuelMassMax (kg) for modules this app flies. Full-fidelity Export
# reports LoGetEngineInfo fuel as a 0–1 fraction (1 = full; bags can push it
# above 1). FC3 reports kilograms. Values at or below this cap are treated as
# a fraction so a full jet is not scored as 1 kg and sent home as bingo.
_FRACTION_FUEL_MAX = 5.0
_INTERNAL_FUEL_KG: dict[str, float] = {
    "A-10C": 5029.0,
    "A-10C_2": 5029.0,
    "A-10CII": 5029.0,
    "F-16C": 3249.0,
    "F-16C_50": 3249.0,
    "FA-18C_hornet": 4900.0,
    "F/A-18C": 4900.0,
    "F-15ESE": 10245.53,
    "AH-64D_BLK_II": 1140.0,
}


def _internal_fuel_capacity_kg(type_name: str | None) -> float | None:
    if not type_name:
        return None
    raw = str(type_name).strip()
    if raw in _INTERNAL_FUEL_KG:
        return _INTERNAL_FUEL_KG[raw]
    upper = raw.upper()
    for key, kg in _INTERNAL_FUEL_KG.items():
        if key.upper() == upper:
            return kg
    return None


def _track_kind(unit: dict[str, Any], alt_m: float) -> str | None:
    """Classify a picture track as air or ground, or None to drop it.

    Live Export sends wsType level1 in ``type``. A 400 m MSL cutoff marks
    Tbilisi/Vaziani armor (~495 m) as aircraft and a low helicopter as a
    vehicle, so CAS and CAP task the wrong object. Frames that omit ``type``
    (fixtures, older replays) keep that altitude guess.
    """
    if unit.get("human"):
        return "air"
    level = str(unit.get("type") or "").strip()
    if level == _WSTYPE_AIR:
        return "air"
    if level in _WSTYPE_SURFACE:
        return "ground"
    if level in _WSTYPE_DROP:
        return None
    if alt_m < 400:
        return "ground"
    return "air"


@dataclass
class Track:
    id: str
    name: str
    coalition_id: int | None = None
    lat: float = 0.0
    lon: float = 0.0
    alt_ft: float = 0.0
    heading_deg: float = 0.0
    human: bool = False
    ai: bool = True
    kind: str = "air"  # air | ground | unknown
    raw: dict[str, Any] = field(default_factory=dict)
    updated_at: float = field(default_factory=time.time)


@dataclass
class Ownship:
    unit_key: str
    callsign: str
    lat: float = 0.0
    lon: float = 0.0
    alt_ft: float = 0.0
    heading_deg: float = 0.0
    on_ground: bool = True
    coalition_id: int | None = None
    type_name: str | None = None
    freq_mhz: float | None = None  # active / radio 1 default
    radio1_mhz: float | None = None
    radio2_mhz: float | None = None
    fuel_kg: float | None = None
    fuel_internal_kg: float | None = None
    fuel_external_kg: float | None = None
    fuel_source: str | None = None
    weapons_tag: str | None = None
    weapons_detail: list = field(default_factory=list)
    weapons_source: str | None = None


@dataclass
class ClearanceRecord:
    id: str
    unit_key: str
    facility: str
    kind: str
    payload: dict[str, Any]
    created_at: float = field(default_factory=time.time)
    active: bool = True


class WorldState:
    """Authoritative live picture + clearance lifecycle."""

    def __init__(self) -> None:
        self.model_time: float = 0.0
        # Seconds from midnight when the mission clock started. 0 if unknown.
        self.mission_start_s: float = 0.0
        self.ownship: Ownship | None = None
        self.tracks: dict[str, Track] = {}
        self.airdromes: list[dict[str, Any]] = []
        self.weather: dict[str, Any] = {}
        self.radios: dict[str, Any] = {}
        self.mission_name: str | None = None
        self.theater: str | None = None
        self.clearances: dict[str, ClearanceRecord] = {}
        self._unit_generation: dict[str, str] = {}
        self.updated_at: float = 0.0
        # Separate from updated_at: radios/weather frames must not keep an old
        # lat/lon looking "live" (sticky Batumi after Replay / previous sortie).
        self.ownship_updated_at: float = 0.0
        # export | human_unit — last source that wrote lat/lon.
        self.ownship_source: str | None = None
        self.payload: dict[str, Any] = {}
        self.active_cas_site: Any = None
        # Soft civil|tactical lane for handoff suggestions; never gates TX.
        self.control_lane: str | None = None
        # Armed when a facility says Contact/Switch X; cleared on arrival TX.
        # {facility, callsign, frequency_mhz, from_facility, airport_icao?}
        self.pending_handoff: dict[str, Any] | None = None
        # Sortie ownership: origin/dest/leg/expected (see radio.strip).
        self.flight_strip: dict[str, Any] | None = None

    @staticmethod
    def _truthy_flag(value: Any) -> bool:
        """DCS Flags may be bool true or integer 1."""
        if value is True or value == 1:
            return True
        if isinstance(value, str) and value.strip().lower() in {"1", "true", "yes"}:
            return True
        return False

    def clear_ownship_position(self) -> None:
        """Drop the drawn fix without wiping radios/clearances."""
        self.ownship = None
        self.ownship_updated_at = 0.0
        self.ownship_source = None

    def apply_frame(self, frame: TelemetryFrame) -> None:
        self.model_time = frame.model_time
        start_s = getattr(frame, "mission_start_time", None)
        if start_s is not None:
            self.mission_start_s = float(start_s)
        self.weather = frame.weather
        self.airdromes = frame.airdromes
        self.radios = self._normalize_radios(frame.radios)
        self.payload = dict(getattr(frame, "payload", None) or {})
        fuel_info = dict(getattr(frame, "fuel", None) or {})
        if frame.mission_name:
            self.mission_name = str(frame.mission_name)
        if frame.theater:
            self.theater = str(frame.theater)
        self.updated_at = frame.received_at

        own_payload = frame.ownship
        position_source: str | None = None
        if own_payload and isinstance(own_payload, dict):
            try:
                lat0 = float(own_payload.get("lat") or 0.0)
                lon0 = float(own_payload.get("lon") or 0.0)
            except (TypeError, ValueError):
                lat0, lon0 = 0.0, 0.0
            if abs(lat0) > 0.01 or abs(lon0) > 0.01:
                position_source = "export"
            else:
                own_payload = None
        else:
            own_payload = None

        # Fallback: if Export self-data missing, use the human unit from the picture
        if own_payload is None:
            for u in frame.units or []:
                if not self._truthy_flag(u.get("human")):
                    continue
                if u.get("lat") is None or u.get("lon") is None:
                    continue
                own_payload = dict(u)
                own_payload.setdefault("name", u.get("name") or "PLAYER")
                position_source = "human_unit"
                break

        position_updated = False
        if own_payload is not None:
            o = own_payload
            lat = float(o.get("lat") or 0.0)
            lon = float(o.get("lon") or 0.0)
            if abs(lat) > 0.01 or abs(lon) > 0.01:
                name = str(o.get("name") or "PLAYER")
                unit_key = self._identity_key(name, o.get("group"), lat, lon)
                prev = self.ownship
                if prev and prev.unit_key != unit_key:
                    self._revoke_unit(prev.unit_key)
                r1, r2 = self._radio_pair(self.radios)
                fuel_fields = self._fuel_fields(fuel_info, o)
                weap_fields = self._weapons_fields(self.payload, o)
                module = _ownship_module(o)
                self.ownship = Ownship(
                    unit_key=unit_key,
                    callsign=self._callsign_from_name(name),
                    lat=lat,
                    lon=lon,
                    alt_ft=float(o.get("alt") or 0.0) * 3.28084,
                    heading_deg=float(o.get("heading_deg") or 0.0),
                    on_ground=bool(o.get("on_ground", True)),
                    coalition_id=o.get("coalition_id"),
                    type_name=module,
                    freq_mhz=r1 or r2,
                    radio1_mhz=r1,
                    radio2_mhz=r2,
                    **fuel_fields,
                    **weap_fields,
                )
                self.ownship_updated_at = frame.received_at
                self.ownship_source = position_source or "export"
                position_updated = True

        new_tracks: dict[str, Track] = {}
        for u in frame.units:
            tid = str(u.get("id") or u.get("name") or uuid.uuid4())
            alt_m = float(u.get("alt") or 0.0)
            kind = _track_kind(u, alt_m)
            if kind is None:
                continue
            new_tracks[tid] = Track(
                id=tid,
                name=str(u.get("name") or tid),
                coalition_id=u.get("coalition_id"),
                lat=float(u.get("lat") or 0.0),
                lon=float(u.get("lon") or 0.0),
                alt_ft=alt_m * 3.28084,
                heading_deg=float(u.get("heading_deg") or 0.0),
                human=self._truthy_flag(u.get("human")),
                ai=bool(u.get("ai", True)),
                kind=kind,
                raw=u,
            )
        self.tracks = new_tracks

        # If still no ownship, synthesize from nearest human track already parsed
        if not position_updated and self.ownship is None:
            for t in new_tracks.values():
                if t.human and (abs(t.lat) > 0.01 or abs(t.lon) > 0.01):
                    r1, r2 = self._radio_pair(self.radios)
                    fuel_fields = self._fuel_fields(
                        fuel_info,
                        {**(frame.ownship or {}), **t.raw, "type_name": _ownship_module(t.raw)},
                    )
                    weap_fields = self._weapons_fields(self.payload, frame.ownship or {})
                    self.ownship = Ownship(
                        unit_key=t.id,
                        callsign=self._callsign_from_name(t.name),
                        lat=t.lat,
                        lon=t.lon,
                        alt_ft=t.alt_ft,
                        heading_deg=t.heading_deg,
                        on_ground=t.kind == "ground",
                        coalition_id=t.coalition_id,
                        type_name=_ownship_module(t.raw),
                        freq_mhz=r1 or r2,
                        radio1_mhz=r1,
                        radio2_mhz=r2,
                        **fuel_fields,
                        **weap_fields,
                    )
                    self.ownship_updated_at = frame.received_at
                    self.ownship_source = "human_unit"
                    position_updated = True
                    break
        if self.ownship is not None:
            # Refresh radios / fuel / weapons every frame (does not refresh position age)
            r1, r2 = self._radio_pair(self.radios)
            self.ownship.radio1_mhz = r1
            self.ownship.radio2_mhz = r2
            if r1 or r2:
                self.ownship.freq_mhz = r1 or r2
            own_fuel = dict(frame.ownship or {})
            if self.ownship.type_name and not own_fuel.get("type_name"):
                own_fuel["type_name"] = self.ownship.type_name
            fuel_fields = self._fuel_fields(fuel_info, own_fuel)
            weap_fields = self._weapons_fields(self.payload, frame.ownship or {})
            for k, v in {**fuel_fields, **weap_fields}.items():
                setattr(self.ownship, k, v)

    def _identity_key(self, name: str, group: Any, lat: Any, lon: Any) -> str:
        # Stable-ish key; respawn at distant location rotates identity
        base = f"{name}|{group or ''}"
        gen = self._unit_generation.get(base)
        if gen is None:
            gen = str(uuid.uuid4())[:8]
            self._unit_generation[base] = gen
        return f"{base}#{gen}"

    def force_respawn_identity(self) -> None:
        if not self.ownship:
            return
        base = self.ownship.unit_key.split("#")[0]
        self._revoke_unit(self.ownship.unit_key)
        self._unit_generation[base] = str(uuid.uuid4())[:8]

    def reset_session(self, *, keep_picture: bool = True) -> None:
        """Clear clearances, CAS bind, and radio strip; optionally keep live tracks."""
        for c in self.clearances.values():
            c.active = False
        self.clearances.clear()
        self.active_cas_site = None
        # Flight strip / armed handoff are procedural, not part of the live picture.
        # Leaving them set makes the next Ground call "unable" after a retry.
        self.pending_handoff = None
        self.flight_strip = None
        self.control_lane = None
        if self.ownship is not None:
            base = self.ownship.unit_key.split("#")[0]
            self._unit_generation[base] = str(uuid.uuid4())[:8]
            self.ownship.unit_key = f"{base}#{self._unit_generation[base]}"
        if not keep_picture:
            self.tracks.clear()
            self.airdromes = []
            self.clear_ownship_position()

    def _revoke_unit(self, unit_key: str) -> None:
        for c in self.clearances.values():
            if c.unit_key == unit_key:
                c.active = False

    def add_clearance(
        self,
        unit_key: str,
        facility: str,
        kind: str,
        payload: dict[str, Any],
    ) -> ClearanceRecord:
        rec = ClearanceRecord(
            id=str(uuid.uuid4()),
            unit_key=unit_key,
            facility=facility,
            kind=kind,
            payload=payload,
        )
        self.clearances[rec.id] = rec
        return rec

    def active_clearances(self, unit_key: str | None = None) -> list[ClearanceRecord]:
        out = [c for c in self.clearances.values() if c.active]
        if unit_key:
            out = [c for c in out if c.unit_key == unit_key]
        return out

    def braa(self, from_lat: float, from_lon: float, to_lat: float, to_lon: float) -> dict[str, float]:
        bearing = _bearing_deg(from_lat, from_lon, to_lat, to_lon)
        range_nm = _haversine_nm(from_lat, from_lon, to_lat, to_lon)
        return {"bearing": bearing, "range_nm": range_nm}

    @staticmethod
    def _callsign_from_name(name: str) -> str:
        return name.replace("_", " ").strip() or "PLAYER"

    @staticmethod
    def _fuel_fields(fuel: dict[str, Any] | None, own: dict[str, Any] | None) -> dict[str, Any]:
        src = dict(fuel or {})
        o = dict(own or {})
        out: dict[str, Any] = {
            "fuel_kg": None,
            "fuel_internal_kg": None,
            "fuel_external_kg": None,
            "fuel_source": None,
        }

        def num(*keys: str) -> float | None:
            for k in keys:
                if k in src and src[k] is not None:
                    try:
                        return float(src[k])
                    except (TypeError, ValueError):
                        continue
                if k in o and o[k] is not None:
                    try:
                        return float(o[k])
                    except (TypeError, ValueError):
                        continue
            return None

        internal = num("fuel_internal_kg", "fuel_internal")
        external = num("fuel_external_kg", "fuel_external")
        total = num("fuel_kg", "fuel_total_kg")
        if total is None and (internal is not None or external is not None):
            total = (internal or 0.0) + (external or 0.0)
        if total is not None:
            converted = WorldState._fuel_fraction_to_kg(total, internal, external, o)
            if converted is None:
                # Fraction with no known tank size: do not treat 0.85 as 0.85 kg.
                return out
            total, internal, external = converted
            out["fuel_kg"] = total
            out["fuel_internal_kg"] = internal
            out["fuel_external_kg"] = external
            out["fuel_source"] = str(src.get("fuel_source") or o.get("fuel_source") or "jet")
        return out

    @staticmethod
    def _fuel_fraction_to_kg(
        total: float,
        internal: float | None,
        external: float | None,
        own: dict[str, Any],
    ) -> tuple[float, float | None, float | None] | None:
        """Scale a full-fidelity 0–1 fuel sample to kg. Leave kilogram samples alone.

        Returns None when the sample looks like a fraction but the airframe
        capacity is unknown — caller must drop the sample rather than bingo.
        """
        samples = [v for v in (total, internal, external) if v is not None]
        if not samples or max(samples) > _FRACTION_FUEL_MAX or max(samples) <= 0.0:
            return total, internal, external
        cap = _internal_fuel_capacity_kg(_ownship_module(own) or own.get("type_name") or own.get("type"))
        if cap is None:
            return None
        scaled_internal = None if internal is None else float(internal) * cap
        scaled_external = None if external is None else float(external) * cap
        if scaled_internal is not None or scaled_external is not None:
            scaled_total = (scaled_internal or 0.0) + (scaled_external or 0.0)
        else:
            scaled_total = float(total) * cap
        return scaled_total, scaled_internal, scaled_external

    @staticmethod
    def _weapons_fields(payload: dict[str, Any] | None, own: dict[str, Any] | None) -> dict[str, Any]:
        from mission.capability import classify_payload_stations

        pl = dict(payload or {})
        o = dict(own or {})
        stations = pl.get("stations") or o.get("weapons") or o.get("stations") or []
        if isinstance(stations, dict):
            stations = list(stations.values())
        tag = pl.get("weapons_tag") or o.get("weapons_tag")
        detail: list[str] = []
        if tag:
            detail = [str(x) for x in (pl.get("weapons_detail") or o.get("weapons_detail") or [])]
        else:
            tag, detail = classify_payload_stations(list(stations) if isinstance(stations, list) else [])
        return {
            "weapons_tag": tag if tag and tag != "unknown" else (tag or None),
            "weapons_detail": detail,
            "weapons_source": str(pl.get("weapons_source") or o.get("weapons_source") or ("jet" if tag and tag != "unknown" else None)),
        }

    @staticmethod
    def _normalize_radios(radios: dict[str, Any] | None) -> dict[str, Any]:
        if not radios:
            return {}
        data = dict(radios)
        raw = data.get("file")
        if isinstance(raw, str) and raw.strip().startswith("{"):
            import json

            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    data = {**parsed, **{k: v for k, v in data.items() if k != "file"}}
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
        return data

    @classmethod
    def _radio_pair(cls, radios: dict[str, Any] | None) -> tuple[float | None, float | None]:
        if not radios:
            return None, None
        data = cls._normalize_radios(radios)

        def pick(*keys: str) -> float | None:
            for k in keys:
                if k in data and data[k] is not None:
                    try:
                        v = float(data[k])
                        if 30.0 <= v <= 400.0:
                            return round(v, 3)
                    except (TypeError, ValueError):
                        continue
            return None

        r1 = pick("radio1_mhz", "comm1_mhz", "uhf_mhz", "freq_mhz")
        r2 = pick("radio2_mhz", "comm2_mhz", "vhf_mhz")
        return r1, r2