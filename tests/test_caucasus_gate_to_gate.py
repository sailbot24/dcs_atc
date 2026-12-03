"""DAP-15 Slice D: Platform gate-to-gate smoke for major Caucasus fields.

taxi → hold-short handoff → parking approved clears strip/pending (fixtures only).
"""

from __future__ import annotations

import pytest

from app.platform import Platform
from radio import handoff as handoff_seq
from radio import strip as flight_strip
from world.state import Ownship


# Major fields: Georgian civil + mil + Russian civil (ICAO only; freqs from theater).
_MAJOR_ICAOS = ("UGSB", "UGTB", "UGKO", "UGKS", "URSS", "URKK")


def _stations_for(p: Platform, icao: str) -> tuple:
    gnd = next(
        s
        for s in p.router.stations
        if s.facility.upper() == "GROUND" and s.airport_icao == icao
    )
    twr = next(
        s
        for s in p.router.stations
        if s.facility.upper() == "TOWER" and s.airport_icao == icao
    )
    return gnd, twr


def _place_near(p: Platform, eng, callsign: str = "Viper 11") -> None:
    lat = float(eng.airport_lat or 0.0)
    lon = float(eng.airport_lon or 0.0)
    p.world.ownship = Ownship(
        unit_key="u1",
        callsign=callsign,
        lat=lat + 0.001,
        lon=lon,
        on_ground=True,
    )


def _gate_to_gate_parking(icao: str) -> Platform:
    """Shared helper: Ground taxi → hold-short handoff → parking clears strip."""
    p = Platform(kneeboard=False, callsign="Viper 11")
    eng = p.atc_by_icao[icao]
    gnd, twr = _stations_for(p, icao)
    _place_near(p, eng)

    gnd_mhz = float(gnd.frequency_mhz)
    twr_mhz = float(twr.frequency_mhz)
    gnd_cs = gnd.callsign
    verb = "switch" if eng.kind == "military" else "contact"

    p.set_tuned_freq(gnd_mhz)
    taxi = p.speech.handle_text(f"{gnd_cs}, Viper 11, request taxi", freq_mhz=gnd_mhz)
    text = taxi.message.text.lower()
    assert "hold short" in text
    assert "unable" not in text
    assert eng.active_runway.lower() in text or eng.active_runway in taxi.message.text
    assert "tower" in text
    assert taxi.message.clearance and taxi.message.clearance.hold_short
    assert eng._state("Viper 11").phase == "holding"
    assert p.world.flight_strip is not None
    assert p.world.pending_handoff is not None
    assert abs(float(p.world.pending_handoff["frequency_mhz"]) - twr_mhz) < 0.01

    hold = p.speech.handle_text(f"{gnd_cs}, Viper 11, holding short", freq_mhz=gnd_mhz)
    hold_txt = hold.message.text.lower()
    assert verb in hold_txt
    assert twr.callsign.lower() in hold_txt
    pending = handoff_seq.get_pending(p.world)
    assert pending is not None
    assert pending.facility == "TOWER"
    assert abs(pending.frequency_mhz - twr_mhz) < 0.01
    assert flight_strip.get_strip(p.world) is not None

    park = p.speech.handle_text(f"{gnd_cs}, Viper 11, taxi to parking", freq_mhz=gnd_mhz)
    assert "parking" in park.message.text.lower()
    assert eng._state("Viper 11").phase == "taxi_in"

    ready = p.speech.handle_text(f"{gnd_cs}, Viper 11, ready for parking", freq_mhz=gnd_mhz)
    assert "parking approved" in ready.message.text.lower()
    assert eng._state("Viper 11").phase == "parking"
    # release_sortie parity with reset_session: strip + pending + lane gone
    assert flight_strip.get_strip(p.world) is None
    assert handoff_seq.get_pending(p.world) is None
    assert p.world.control_lane is None
    return p


@pytest.mark.parametrize("icao", _MAJOR_ICAOS)
def test_major_field_gate_to_gate_parking_clears_strip(icao: str):
    p = _gate_to_gate_parking(icao)
    # Fresh Ground taxi after parking must not be strip-blocked
    gnd, _ = _stations_for(p, icao)
    eng = p.atc_by_icao[icao]
    # Engine keeps parking phase; reset_sortie mirrors a new try / next flight
    p.reset_sortie(keep_picture=True)
    assert p.world.flight_strip is None
    assert p.world.pending_handoff is None
    out = p.speech.handle_text(
        f"{gnd.callsign}, Viper 11, request taxi",
        freq_mhz=float(gnd.frequency_mhz),
    )
    assert "unable" not in out.message.text.lower()
    assert "hold short" in out.message.text.lower()
    assert eng._state("Viper 11").phase == "holding"


def test_parking_approved_platform_matches_release_sortie():
    """Platform path must not rebind strip after engine release_sortie (#6+#7)."""
    p = _gate_to_gate_parking("UGSB")
    assert p.world.flight_strip is None
    assert p.world.pending_handoff is None
    assert p.world.control_lane is None
