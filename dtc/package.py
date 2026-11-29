from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from jtac.nine_line import _bearing_range, _destination_point, build_nine_line
from world.state import Track, WorldState


@dataclass
class CasWaypoint:
    name: str
    role: str  # IP | HA | TGT | EGR | BP | BULL
    lat: float
    lon: float
    elev_ft: float
    elev_m: float
    notes: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_cas_waypoints(
    *,
    package: dict[str, Any],
    target_lat: float,
    target_lon: float,
    target_elev_ft: float,
    target_name: str = "TGT",
    theater: str = "Caucasus",
    include_bullseye: bool = False,
    bullseye: dict[str, float] | None = None,
    include_hold: bool = True,
    egress_nm: float = 5.0,
) -> tuple[list[CasWaypoint], dict[str, Any]]:
    """
    Build the steerpoint package a pilot needs for a JTAC CAS run.

    Order (Hornet/Viper friendly):
      1 IP   — initial point
      2 HA   — hold / stack near IP (optional)
      3 TGT  — target
      4 EGR  — egress point past target along attack heading
      5 BULL — optional bullseye reference
    """
    world = WorldState()
    tgt = Track(
        id="tgt",
        name=target_name,
        lat=target_lat,
        lon=target_lon,
        alt_ft=target_elev_ft,
        kind="ground",
        coalition_id=1,
    )
    ip = package.get("ip") or {}
    ip_lat = float(ip["lat"]) if ip.get("lat") is not None else None
    ip_lon = float(ip["lon"]) if ip.get("lon") is not None else None
    nine = build_nine_line(
        tgt,
        world,
        ip_name=str(package.get("ip_name") or package.get("name") or "IP"),
        ip_lat=ip_lat,
        ip_lon=ip_lon,
        ip_offset_nm=float(package.get("ip_offset_nm", 5.0)),
        ip_offset_bearing_from_target=float(package.get("ip_bearing_from_target", 180.0)),
        friendly_coalition=int(package.get("friendly_coalition", 2)),
        mark=str(package.get("mark", "no mark")),
        laser_code=package.get("laser_code"),
    )
    assert nine.ip_lat is not None and nine.ip_lon is not None
    fah = nine.final_attack_heading or 0
    egr_lat, egr_lon = _destination_point(target_lat, target_lon, fah, egress_nm)

    wps: list[CasWaypoint] = []
    ip_elev = float(package.get("ip_elev_ft", target_elev_ft))
    wps.append(
        CasWaypoint(
            name="IP",
            role="IP",
            lat=nine.ip_lat,
            lon=nine.ip_lon,
            elev_ft=ip_elev,
            elev_m=ip_elev / 3.28084,
            notes=f"{nine.line1_ip}; hdg to tgt {nine.line2_heading}; {nine.line3_distance}",
        )
    )
    if include_hold:
        # Hold ~1.5 NM short of IP along reciprocal of attack heading
        ha_lat, ha_lon = _destination_point(nine.ip_lat, nine.ip_lon, (fah + 180) % 360, 1.5)
        wps.append(
            CasWaypoint(
                name="HA",
                role="HA",
                lat=ha_lat,
                lon=ha_lon,
                elev_ft=ip_elev + 1000,
                elev_m=(ip_elev + 1000) / 3.28084,
                notes="hold / stack prior to IP inbound",
            )
        )
    wps.append(
        CasWaypoint(
            name="TGT",
            role="TGT",
            lat=target_lat,
            lon=target_lon,
            elev_ft=target_elev_ft,
            elev_m=target_elev_ft / 3.28084,
            notes=nine.line5_description,
        )
    )
    wps.append(
        CasWaypoint(
            name="EGR",
            role="EGR",
            lat=egr_lat,
            lon=egr_lon,
            elev_ft=target_elev_ft + 500,
            elev_m=(target_elev_ft + 500) / 3.28084,
            notes=nine.line9_egress,
        )
    )
    if include_bullseye and bullseye:
        be_lat = float(bullseye["lat"])
        be_lon = float(bullseye["lon"])
        brg, nm = _bearing_range(be_lat, be_lon, target_lat, target_lon)
        wps.append(
            CasWaypoint(
                name="BULL",
                role="BULL",
                lat=be_lat,
                lon=be_lon,
                elev_ft=0,
                elev_m=0,
                notes=f"bullseye; target {brg:03d}/{nm:.0f}",
            )
        )

    meta = {
        "theater": theater,
        "package_id": package.get("id"),
        "package_name": package.get("name"),
        "tasking": package.get("tasking_callsign"),
        "terminal": package.get("terminal_callsign"),
        "tasking_freq_mhz": package.get("tasking_frequency_mhz"),
        "terminal_freq_mhz": package.get("terminal_frequency_mhz"),
        "nine_line": nine.as_dict(),
        "waypoints": [w.as_dict() for w in wps],
    }
    return wps, meta