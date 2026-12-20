"""Caucasus theater has all 21 airfields with airspace-matched ATC steps."""

from collections import Counter

from app.platform import Platform
from data.loader import load_theater


EXPECTED_ICAOS = {
    "UGSB",
    "UGKO",
    "UGKS",
    "UGSK",
    "UGTB",
    "UG27",
    "UG24",
    "UGSS",
    "UG23",
    "URSS",
    "URKG",
    "URKA",
    "URKW",
    "URKN",
    "URKL",
    "URKK",
    "URKM",
    "URMM",
    "URMN",
    "URMO",
    "XRMF",
}

# Facility ladder by airspace type (real-world-ish ATC steps).
REQUIRED = {
    "class_c": {"ATIS", "CLEARANCE", "GROUND", "TOWER", "APPROACH", "DEPARTURE"},
    "class_d": {"ATIS", "GROUND", "TOWER"},  # CLR/APP optional for small fields
    "military": {"ATIS", "GROUND", "TOWER", "DEPARTURE"},
}
CLASS_D_FULL = {"UGSB", "UGKO", "UGSS", "URKA", "URMN", "URMO"}  # regional with CLR+APP+DEP
# Civilian fields that previously lacked DEPARTURE (Slice I deferred) — civil Tower→DEP→Center.
CIVIL_DEPARTURE_ICAOS = {
    "UGSB",
    "UGKO",
    "UG24",
    "UGSS",
    "UGTB",
    "URSS",
    "URKG",
    "URKA",
    "URKN",
    "URKK",
    "URMM",
    "URMN",
    "URMO",
}


def test_all_caucasus_airports_present():
    theater = load_theater("caucasus")
    airports = theater["airports"]["airports"]
    icaos = {a["icao"] for a in airports}
    assert icaos == EXPECTED_ICAOS
    assert len(airports) == 21
    for a in airports:
        assert a.get("airspace") in {"class_c", "class_d", "military"}
        assert a.get("kind") in {"civilian", "military"}
        assert a["lat"] and a["lon"]
        assert a.get("runways")


def test_frequency_ladder_matches_airspace():
    theater = load_theater("caucasus")
    airports = {a["icao"]: a for a in theater["airports"]["airports"]}
    by_icao: dict[str, set[str]] = {}
    freqs: list[float] = []
    for s in theater["frequencies"]["stations"]:
        icao = s.get("icao")
        if not icao:
            continue
        by_icao.setdefault(icao, set()).add(str(s["facility"]).upper())
        freqs.append(round(float(s["frequency_mhz"]), 3))

    assert set(by_icao) == EXPECTED_ICAOS
    # Unique tuned frequencies across ATC stations (router matches by freq).
    counts = Counter(freqs)
    dupes = [f for f, n in counts.items() if n > 1]
    assert not dupes, f"duplicate frequencies: {dupes}"

    for icao, meta in airports.items():
        space = meta["airspace"]
        have = by_icao[icao]
        need = set(REQUIRED[space])
        if icao in CLASS_D_FULL:
            need |= {"CLEARANCE", "APPROACH", "DEPARTURE"}
        assert need <= have, f"{icao} ({space}) missing {need - have}"

        if space == "class_c":
            assert REQUIRED["class_c"] <= have, icao
        if space == "military":
            assert "CLEARANCE" not in have, f"military {icao} should not have clearance delivery"
            assert "DEPARTURE" in have, f"military {icao} missing DEPARTURE"

        if meta.get("kind") == "civilian":
            assert icao in CIVIL_DEPARTURE_ICAOS
            assert "DEPARTURE" in have, f"civilian {icao} missing DEPARTURE for Tower→Center ladder"

    # Batumi Approach is the real AIP APP freq (124.425); DCS ME only lists Tower.
    assert "APPROACH" in by_icao["UGSB"]
    assert "DEPARTURE" in by_icao["UGSB"]
    ugsb_app = next(
        s
        for s in theater["frequencies"]["stations"]
        if s.get("icao") == "UGSB" and str(s["facility"]).upper() == "APPROACH"
    )
    assert abs(float(ugsb_app["frequency_mhz"]) - 124.425) < 1e-6
    assert ugsb_app["callsign"] == "Batumi Approach"


def test_platform_builds_engines_for_all_airports():
    p = Platform(kneeboard=False, callsign="Colt 11")
    assert set(p.atc_by_icao) == EXPECTED_ICAOS
    assert p.atc_by_icao["UGSB"].style == "civilian"
    assert p.atc_by_icao["UGKS"].style == "military"
    assert p.atc_by_icao["URKW"].style == "military"
    assert p.atc_by_icao["UGTB"].style == "civilian"

    # Sochi tower (DCS 127.0) routes to TOWER
    st = p.router.station_for_freq(127.0)
    assert st is not None
    assert st.airport_icao == "URSS"
    assert st.facility.upper() == "TOWER"

    atis = p.atc_by_icao["URSS"].build_atis(p.world, station_callsign="Sochi Information")
    assert "Sochi" in atis.text


def test_map_bounds_cover_full_theater():
    theater = load_theater("caucasus")
    b = theater["map"]["bounds"]
    assert b["west"] <= 37.4
    assert b["east"] >= 45.0
    assert b["south"] <= 41.5
    assert b["north"] >= 45.0
