from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from world.state import Track, WorldState


def _destination_point(lat: float, lon: float, bearing_deg: float, distance_nm: float) -> tuple[float, float]:
    """Move from lat/lon along magnetic-ish true bearing for distance_nm."""
    r_nm = 3440.065
    δ = distance_nm / r_nm
    θ = math.radians(bearing_deg)
    φ1 = math.radians(lat)
    λ1 = math.radians(lon)
    φ2 = math.asin(math.sin(φ1) * math.cos(δ) + math.cos(φ1) * math.sin(δ) * math.cos(θ))
    λ2 = λ1 + math.atan2(
        math.sin(θ) * math.sin(δ) * math.cos(φ1),
        math.cos(δ) - math.sin(φ1) * math.sin(φ2),
    )
    return math.degrees(φ2), (math.degrees(λ2) + 540.0) % 360.0 - 180.0


def _bearing_range(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[int, float]:
    tmp = WorldState()
    b = tmp.braa(lat1, lon1, lat2, lon2)
    return int(round(b["bearing"])) % 360, float(b["range_nm"])


def _cardinal(bearing: int) -> str:
    dirs = [
        "north",
        "northeast",
        "east",
        "southeast",
        "south",
        "southwest",
        "west",
        "northwest",
    ]
    return dirs[int((bearing + 22.5) % 360) // 45]


def _dm(lat: float, lon: float) -> str:
    """Spoken degrees-decimal minutes location for Line 6."""

    def one(val: float, pos: str, neg: str) -> str:
        hemi = pos if val >= 0 else neg
        av = abs(val)
        deg = int(av)
        minutes = (av - deg) * 60.0
        return f"{deg} degrees {minutes:06.3f} minutes {hemi}"

    return f"{one(lat, 'north', 'south')}, {one(lon, 'east', 'west')}"


def _describe_target(track: Track) -> str:
    name = (track.name or "").lower()
    raw = str(track.raw.get("type") or "")
    blob = f"{name} {raw}".lower()
    if any(k in blob for k in ("t-72", "t72", "t-80", "t80", "t-90", "t90", "tank", "armor", "bmp", "btr", "mtl")):
        return "enemy armor, company minus"
    if any(k in blob for k in ("sa-", "sam", "osamax", "tor", "buk", "strela", "igla")):
        return "enemy air defense"
    if any(k in blob for k in ("artillery", "mlrs", "howitzer", "2s1", "2s3", "grad")):
        return "enemy artillery"
    if any(k in blob for k in ("infantry", "soldier", "troops")):
        return "enemy infantry in the open"
    if any(k in blob for k in ("truck", "ural", "supply", "fuel")):
        return "enemy soft vehicles"
    if track.name:
        return f"enemy ground unit, {track.name.replace('_', ' ')}"
    return "enemy ground unit"


@dataclass
class NineLine:
    """Doctrinal CAS 9-line + remarks/restrictions (JFIRE-style)."""

    line1_ip: str
    line2_heading: str
    line3_distance: str
    line4_elevation_ft: int
    line5_description: str
    line6_location: str
    line7_mark: str
    line8_friendlies: str
    line9_egress: str
    remarks: list[str] = field(default_factory=list)
    restrictions: list[str] = field(default_factory=list)
    target_id: str | None = None
    ip_lat: float | None = None
    ip_lon: float | None = None
    tgt_lat: float | None = None
    tgt_lon: float | None = None
    final_attack_heading: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "line1": self.line1_ip,
            "line2": self.line2_heading,
            "line3": self.line3_distance,
            "line4": self.line4_elevation_ft,
            "line5": self.line5_description,
            "line6": self.line6_location,
            "line7": self.line7_mark,
            "line8": self.line8_friendlies,
            "line9": self.line9_egress,
            "remarks": list(self.remarks),
            "restrictions": list(self.restrictions),
            "target_id": self.target_id,
            "final_attack_heading": self.final_attack_heading,
            "tgt_lat": self.tgt_lat,
            "tgt_lon": self.tgt_lon,
            # Back-compat keys used by older callers/tests
            "ip": self.line1_ip,
            "heading": self.line2_heading,
            "distance": self.line3_distance,
            "elevation": f"{self.line4_elevation_ft} feet MSL",
            "description": self.line5_description,
            "location": self.line6_location,
            "mark": self.line7_mark,
            "friendlies": self.line8_friendlies,
            "egress": self.line9_egress,
        }

    def speak(self, aircraft: str, jtac: str) -> str:
        parts = [
            f"{aircraft}, {jtac}, type 2 control, 9-line follows, advise when ready to copy.",
        ]
        return " ".join(parts)

    def speak_body(self, aircraft: str, jtac: str) -> str:
        rem = " ".join(self.remarks) if self.remarks else "none"
        restr = " ".join(self.restrictions) if self.restrictions else "none"
        return (
            f"{aircraft}, {jtac}, 9-line. "
            f"Line 1, {self.line1_ip}. "
            f"Line 2, {self.line2_heading}. "
            f"Line 3, {self.line3_distance}. "
            f"Line 4, {self.line4_elevation_ft}. "
            f"Line 5, {self.line5_description}. "
            f"Line 6, {self.line6_location}. "
            f"Line 7, {self.line7_mark}. "
            f"Line 8, {self.line8_friendlies}. "
            f"Line 9, {self.line9_egress}. "
            f"Remarks, {rem}. "
            f"Restrictions, {restr}. "
            f"Read back line 4, line 6, and restrictions."
        )

    def readback_ok(self, transcript: str) -> tuple[bool, list[str]]:
        """Validate pilot readback of Line 4, Line 6, and restrictions."""
        raw = (transcript or "").lower()
        compact = re.sub(r"[^a-z0-9]", "", raw)
        missing: list[str] = []

        elev = str(self.line4_elevation_ft)
        if elev not in compact and elev not in raw.replace(",", ""):
            missing.append("line 4 elevation")

        # Line 6: require both degree integers from lat/lon
        if self.tgt_lat is not None and self.tgt_lon is not None:
            lat_deg = str(int(abs(self.tgt_lat)))
            lon_deg = str(int(abs(self.tgt_lon)))
            if lat_deg not in compact:
                missing.append("line 6 latitude")
            if lon_deg not in compact:
                missing.append("line 6 longitude")

        for restr in self.restrictions:
            key = re.sub(r"[^a-z0-9 ]", "", restr.lower())
            tokens = [t for t in key.split() if len(t) > 2 and t not in {"the", "and", "for"}]
            # At least half of significant tokens should appear
            hits = sum(1 for t in tokens if t in raw)
            if tokens and hits < max(1, len(tokens) // 2):
                missing.append(f"restriction '{restr}'")
                break

        return (len(missing) == 0), missing


def build_nine_line(
    target: Track,
    world: WorldState,
    *,
    ip_name: str = "IP Steel",
    ip_lat: float | None = None,
    ip_lon: float | None = None,
    ip_offset_nm: float = 5.0,
    ip_offset_bearing_from_target: float = 180.0,
    friendly_coalition: int = 2,
    mark: str = "no mark",
    laser_code: str | None = None,
    observer: Track | None = None,
) -> NineLine:
    """
    Build a realistic 9-line from target + optional observer.

    When an observer is provided:
      - Line 8 is keyed to that unit
      - IP defaults opposite the observer→target line so the attack run
        keeps friendlies offset (not over the observer)
    Lines 2/3 are IP → target (doctrine), not aircraft → target.
    """
    tgt_lat, tgt_lon = target.lat, target.lon
    elev = max(0, int(round(target.alt_ft)))

    obs_to_tgt_brg: int | None = None
    if observer is not None:
        obs_to_tgt_brg, _ = _bearing_range(observer.lat, observer.lon, tgt_lat, tgt_lon)

    if ip_lat is None or ip_lon is None:
        # Prefer IP on the reciprocal of observer→target so attack heading
        # runs toward the target with friendlies off to one side.
        if obs_to_tgt_brg is not None:
            ip_brg = (obs_to_tgt_brg + 180) % 360
        else:
            ip_brg = ip_offset_bearing_from_target
        ip_lat, ip_lon = _destination_point(tgt_lat, tgt_lon, ip_brg, ip_offset_nm)

    hdg, dist_nm = _bearing_range(ip_lat, ip_lon, tgt_lat, tgt_lon)
    line2 = f"{hdg:03d} degrees magnetic"
    line3 = f"{dist_nm:.1f} nautical miles"

    friendlies = _friendly_call(world, target, friendly_coalition, observer=observer)
    egress_brg = (hdg + 180) % 360
    egress = f"egress {_cardinal(egress_brg)}, left pull"

    obs_name = (observer.name.replace("_", " ") if observer else None)
    remarks: list[str] = [
        f"final attack heading {hdg:03d} plus or minus 30",
        "guns hot south of the IP",
    ]
    if obs_name:
        remarks.insert(0, f"observer {obs_name} talking")
    restrictions: list[str] = [
        "stay above 500 feet AGL",
        f"do not egress {_cardinal((egress_brg + 180) % 360)} of the target",
    ]
    if friendlies != "no friendlies":
        restrictions.insert(0, "danger close, confirm with initials on final")

    mark_txt = mark
    if laser_code:
        mark_txt = f"laser, code {laser_code}"
        remarks.append(f"laser code {laser_code}")
    elif str(mark).lower() == "laser":
        mark_txt = "laser, code 1688"
        remarks.append("laser code 1688")
        laser_code = "1688"

    if observer is not None and not ip_name:
        ip_name = f"IP {obs_name}"
    elif observer is not None and ip_name.lower() in {"ip steel", "ip"}:
        ip_name = f"IP {obs_name}"

    return NineLine(
        line1_ip=ip_name,
        line2_heading=line2,
        line3_distance=line3,
        line4_elevation_ft=elev,
        line5_description=_describe_target(target),
        line6_location=_dm(tgt_lat, tgt_lon),
        line7_mark=mark_txt,
        line8_friendlies=friendlies,
        line9_egress=egress,
        remarks=remarks,
        restrictions=restrictions,
        target_id=target.id,
        ip_lat=ip_lat,
        ip_lon=ip_lon,
        tgt_lat=tgt_lat,
        tgt_lon=tgt_lon,
        final_attack_heading=hdg,
    )


def _friendly_call(
    world: WorldState,
    target: Track,
    friendly_coalition: int,
    observer: Track | None = None,
) -> str:
    if observer is not None:
        brg, nm = _bearing_range(target.lat, target.lon, observer.lat, observer.lon)
        meters = max(50, int(nm * 1852))
        name = observer.name.replace("_", " ")
        return (
            f"friendlies {_cardinal(brg)} {meters} meters, "
            f"observer {name}, marked by smoke when able"
        )

    friends = [
        t
        for t in world.tracks.values()
        if t.id != target.id
        and t.coalition_id == friendly_coalition
        and not t.human
        and t.alt_ft < 500
    ]
    if not friends:
        return "no friendlies"
    nearest = min(
        friends,
        key=lambda t: WorldState().braa(target.lat, target.lon, t.lat, t.lon)["range_nm"],
    )
    brg, nm = _bearing_range(target.lat, target.lon, nearest.lat, nearest.lon)
    meters = max(50, int(nm * 1852))
    return f"friendlies {_cardinal(brg)} {meters} meters, marked by smoke when able"


def game_plan_brief(
    aircraft: str,
    tasking: str,
    terminal: str,
    nine: NineLine,
    playtime_min: int,
    *,
    observer_name: str | None = None,
    observer_range_nm: float | None = None,
) -> str:
    obs = ""
    if observer_name:
        rng = f", {observer_range_nm:.1f} miles from the target" if observer_range_nm is not None else ""
        obs = f"Observer {observer_name} has eyes on{rng}. "
    return (
        f"{aircraft}, {tasking}, copy. "
        f"Game plan: Type 2 CAS, terminal controller {terminal}. "
        f"{obs}"
        f"IP is {nine.line1_ip}, {nine.line3_distance} out, heading {nine.line2_heading}. "
        f"Target is {nine.line5_description}. "
        f"Push {terminal}, report IP inbound. "
        f"Playtime {playtime_min} minutes."
    )
