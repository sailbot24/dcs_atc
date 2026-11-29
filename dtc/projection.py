from __future__ import annotations

import math

# DCS theater map projections (WGS84 transverse Mercator, k0=0.9996).
# Central meridian + false easting/northing are public map constants used by
# community planners (derived from each theater's Beacons.lua).
PROJECTION = {
    "Caucasus": (33.0, -99516.9999999732, -4998114.999999984),
    "Nevada": (-117.0, -193996.80999964548, -4410028.063999966),
    "PersianGulf": (57.0, 75755.99999999645, -2894933.0000000377),
    "Syria": (39.0, 282801.00000003993, -3879865.9999999935),
    "MarianaIslands": (147.0, 238417.99999989968, -1491840.000000048),
    "Afghanistan": (63.0, -115699.0, -3920000.0),  # approximate; refine from Beacons if needed
    "Kola": (33.0, -99516.9999999732, -4998114.999999984),  # same family as Caucasus until refined
}

# Alias theater pack names → projection keys
ALIASES = {
    "caucasus": "Caucasus",
    "nevada": "Nevada",
    "syria": "Syria",
    "marianas": "MarianaIslands",
    "marianaislands": "MarianaIslands",
    "persiangulf": "PersianGulf",
    "persian_gulf": "PersianGulf",
    "afghanistan": "Afghanistan",
    "kola": "Kola",
}


def resolve_theater(name: str) -> str:
    key = ALIASES.get(name.strip().lower())
    if key:
        return key
    if name in PROJECTION:
        return name
    raise KeyError(f"unsupported theater for DTC projection: {name}")


def latlon_to_map(theater: str, latitude: float, longitude: float) -> tuple[float, float]:
    """Return DCS map (x=north, y=east) meters for native .dtc files."""
    theater = resolve_theater(theater)
    meridian, east0, north0 = PROJECTION[theater]
    a, f, k0 = 6378137.0, 1 / 298.257223563, 0.9996
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)
    phi = math.radians(latitude)
    lam = math.radians(longitude - meridian)
    sin_p, cos_p, tan_p = math.sin(phi), math.cos(phi), math.tan(phi)
    n = a / math.sqrt(1 - e2 * sin_p * sin_p)
    t, c, A = tan_p * tan_p, ep2 * cos_p * cos_p, lam * cos_p
    e4, e6 = e2 * e2, e2**3
    m = a * (
        (1 - e2 / 4 - 3 * e4 / 64 - 5 * e6 / 256) * phi
        - (3 * e2 / 8 + 3 * e4 / 32 + 45 * e6 / 1024) * math.sin(2 * phi)
        + (15 * e4 / 256 + 45 * e6 / 1024) * math.sin(4 * phi)
        - (35 * e6 / 3072) * math.sin(6 * phi)
    )
    east = k0 * n * (
        A
        + (1 - t + c) * A**3 / 6
        + (5 - 18 * t + t * t + 72 * c - 58 * ep2) * A**5 / 120
    )
    north = k0 * (
        m
        + n
        * tan_p
        * (
            A * A / 2
            + (5 - t + 9 * c + 4 * c * c) * A**4 / 24
            + (61 - 58 * t + t * t + 600 * c - 330 * ep2) * A**6 / 720
        )
    )
    return north + north0, east + east0