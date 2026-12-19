"""DAP-43: DEPARTURE for non-major Caucasus civilians (Slice I deferred).

After takeoff, Tower must Contact Departure (then Center), not fall through to AWACS.
Fixtures only; no live DCS.
"""

from __future__ import annotations

import pytest

from app.platform import Platform
from radio import handoff as handoff_seq
from radio import strip as flight_strip
from world.state import Ownship

# Outside Slice I majors (UGSB/UGTB/UGKO/UGKS/URSS/URKK) — civil fields that
# previously lacked DEPARTURE or only fell back via Approach.
_NON_MAJOR_CIVIL = ("UGSS", "URKA", "URMN", "URMO", "UG24", "URKG", "URKN")


def _tower_for(p: Platform, icao: str):
    return next(
        s
        for s in p.router.stations
        if s.facility.upper() == "TOWER" and s.airport_icao == icao
    )


def _place_near(p: Platform, eng, callsign: str) -> None:
    lat = float(eng.airport_lat or 0.0)
    lon = float(eng.airport_lon or 0.0)
    p.world.ownship = Ownship(
        unit_key="u1",
        callsign=callsign,
        lat=lat + 0.001,
        lon=lon,
        on_ground=True,
    )


def _takeoff(p: Platform, icao: str, callsign: str):
    eng = p.atc_by_icao[icao]
    twr = _tower_for(p, icao)
    _place_near(p, eng, callsign)
    twr_mhz = float(twr.frequency_mhz)
    p.set_tuned_freq(twr_mhz)
    out = p.speech.handle_text(
        f"{twr.callsign}, {callsign}, ready for takeoff",
        freq_mhz=twr_mhz,
    )
    text = out.message.text.lower()
    assert "cleared for takeoff" in text
    assert "unable" not in text
    pending = handoff_seq.get_pending(p.world)
    assert pending is not None
    return eng, pending, out


@pytest.mark.parametrize("icao", _NON_MAJOR_CIVIL)
def test_non_major_civil_takeoff_hands_to_departure(icao: str):
    callsign = "Viper 11"
    p = Platform(kneeboard=False, callsign=callsign)
    eng = p.atc_by_icao[icao]
    assert eng.kind == "civilian"
    assert eng.dep_name and eng.dep_freq

    _eng, pending, to = _takeoff(p, icao, callsign)
    assert pending.facility == "DEPARTURE"
    assert pending.airport_icao == icao
    assert eng.dep_name in to.message.text
    assert "Contact" in to.message.text or "contact" in to.message.text.lower()
    assert "Overlord" not in to.message.text
    assert p.world.control_lane == "civil"
    strip = flight_strip.get_strip(p.world)
    assert strip is not None
    assert strip.origin_icao == icao


@pytest.mark.parametrize("icao", _NON_MAJOR_CIVIL)
def test_non_major_departure_hands_to_center(icao: str):
    callsign = "Viper 11"
    p = Platform(kneeboard=False, callsign=callsign)
    _eng, pending, _to = _takeoff(p, icao, callsign)
    assert pending.facility == "DEPARTURE"

    mhz = float(pending.frequency_mhz)
    p.set_tuned_freq(mhz)
    dep = p.speech.handle_text(
        f"{pending.callsign}, {callsign}, radar contact",
        freq_mhz=mhz,
    )
    text = dep.message.text.lower()
    assert "unable" not in text
    assert "radar contact" in text
    nxt = handoff_seq.get_pending(p.world)
    assert nxt is not None
    assert nxt.facility == "CENTER"
    assert "caucasus center" in text
    assert p.world.control_lane == "civil"
