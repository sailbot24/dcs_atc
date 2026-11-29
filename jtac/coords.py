from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class UTMCoord:
    zone: int
    hemisphere: str  # N/S
    easting: float
    northing: float

    def short(self) -> str:
        # Common DCS JTAC style: zone + compact easting/northing (meters)
        return f"{self.zone}{self.hemisphere} {int(self.easting)} {int(self.northing)}"

    def cdu_hint(self) -> str:
        return (
            f"UTM {self.zone}{self.hemisphere} "
            f"E {int(self.easting):06d} N {int(self.northing):07d}"
        )


def latlon_to_utm(lat: float, lon: float) -> UTMCoord:
    """WGS84 → UTM (standard formulas). Good enough for DCS CAS briefing cards."""
    zone = int((lon + 180) // 6) + 1
    # Norway / Svalbard specials omitted — fine for Caucasus/Syria/Nevada
    lat_rad = math.radians(lat)
    lon_rad = math.radians(lon)
    lon0 = math.radians((zone - 1) * 6 - 180 + 3)

    a = 6378137.0
    f = 1 / 298.257223563
    k0 = 0.9996
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)
    n = a / math.sqrt(1 - e2 * math.sin(lat_rad) ** 2)
    t = math.tan(lat_rad) ** 2
    c = ep2 * math.cos(lat_rad) ** 2
    A = (lon_rad - lon0) * math.cos(lat_rad)
    m = a * (
        (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256) * lat_rad
        - (3 * e2 / 8 + 3 * e2**2 / 32 + 45 * e2**3 / 1024) * math.sin(2 * lat_rad)
        + (15 * e2**2 / 256 + 45 * e2**3 / 1024) * math.sin(4 * lat_rad)
        - (35 * e2**3 / 3072) * math.sin(6 * lat_rad)
    )
    easting = (
        k0
        * n
        * (
            A
            + (1 - t + c) * A**3 / 6
            + (5 - 18 * t + t**2 + 72 * c - 58 * ep2) * A**5 / 120
        )
        + 500000.0
    )
    northing = k0 * (
        m
        + n
        * math.tan(lat_rad)
        * (
            A**2 / 2
            + (5 - t + 9 * c + 4 * c**2) * A**4 / 24
            + (61 - 58 * t + t**2 + 600 * c - 330 * ep2) * A**6 / 720
        )
    )
    hemi = "N"
    if lat < 0:
        hemi = "S"
        northing += 10000000.0
    return UTMCoord(zone=zone, hemisphere=hemi, easting=easting, northing=northing)


def latlon_cdu_ll(lat: float, lon: float) -> tuple[str, str]:
    """A-10 CDU L/L style strings (approx DD MM SS)."""

    def fmt(val: float, pos: str, neg: str) -> str:
        hemi = pos if val >= 0 else neg
        av = abs(val)
        deg = int(av)
        minutes_full = (av - deg) * 60.0
        minutes = int(minutes_full)
        seconds = (minutes_full - minutes) * 60.0
        if hemi in {"E", "W"}:
            return f"{hemi} {deg:03d} {minutes:02d} {seconds:05.2f}"
        return f"{hemi} {deg:02d} {minutes:02d} {seconds:05.2f}"

    return fmt(lat, "N", "S"), fmt(lon, "E", "W")


def a10_target_card(
    *,
    callsign: str,
    jtac: str,
    target_name: str,
    lat: float,
    lon: float,
    elev_ft: float,
    laser_code: str | None,
    ip_name: str,
    fah: int | None,
) -> str:
    utm = latlon_to_utm(lat, lon)
    n_str, e_str = latlon_cdu_ll(lat, lon)
    lines = [
        f"A-10 CAS CARD — {callsign} / {jtac}",
        f"Target: {target_name}",
        f"Elev: {int(round(elev_ft))} ft MSL",
        f"UTM: {utm.cdu_hint()}",
        f"L/L: {n_str}  {e_str}",
        f"IP: {ip_name}",
    ]
    if fah is not None:
        lines.append(f"Final attack hdg: {fah:03d}")
    if laser_code:
        lines.append(f"Laser code: {laser_code}  (set TGP code to match)")
    else:
        lines.append("Mark: talk-on / no laser (or set package laser_code)")
    lines.extend(
        [
            "",
            "In jet (digital SADL not available from this tool):",
            "1) Import TheWay .tw  OR  type TGT into CDU as Mission point",
            "2) STEER PT dial → MISSION, select TGT",
            "3) Slave TGP (China Hat forward long) → TMS Up Long = SPI",
            "4) If using laser JTAC mark, match laser code on TGP",
        ]
    )
    return "\n".join(lines) + "\n"