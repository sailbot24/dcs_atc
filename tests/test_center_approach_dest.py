"""Center must hand Approach at the flight's field, not the first theater APP."""

from __future__ import annotations

from app.platform import Platform
from radio import handoff as handoff_seq
from world.state import Ownship


def _place(p: Platform, icao: str, *, on_ground: bool = True) -> None:
    eng = p.atc_by_icao[icao]
    p.world.ownship = Ownship(
        unit_key="u1",
        callsign="Viper 11",
        lat=float(eng.airport_lat or 0.0),
        lon=float(eng.airport_lon or 0.0),
        alt_ft=20.0 if on_ground else 12000.0,
        on_ground=on_ground,
    )


def test_kutaisi_vfr_center_hands_kutaisi_approach_not_batumi():
    """Civil VFR never files IFR. Center must still recover to the departure field."""
    p = Platform(kneeboard=False, callsign="Viper 11")
    _place(p, "UGKO")
    p.speech.handle_text("Kutaisi Ground, Viper 11, request taxi", freq_mhz=129.0)
    p.speech.handle_text("Kutaisi Tower, Viper 11, ready for takeoff", freq_mhz=132.0)
    p.speech.handle_text("Kutaisi Departure, Viper 11, radar contact", freq_mhz=132.5)
    ctr = p.speech.handle_text("Caucasus Center, Viper 11, radar contact", freq_mhz=127.5)
    text = ctr.message.text.lower()
    assert "unable" not in text
    assert "kutaisi approach" in text
    assert "133.000" in ctr.message.text
    assert "batumi approach" not in text
    pending = handoff_seq.get_pending(p.world)
    assert pending is not None
    assert pending.facility == "APPROACH"
    assert pending.airport_icao == "UGKO"

    app = p.speech.handle_text("Kutaisi Approach, Viper 11, inbound", freq_mhz=133.0)
    assert "unable" not in app.message.text.lower()
    assert "kutaisi tower" in app.message.text.lower()


def test_tbilisi_vfr_center_hands_tbilisi_approach():
    p = Platform(kneeboard=False, callsign="Viper 11")
    _place(p, "UGTB")
    p.speech.handle_text("Tbilisi Ground, Viper 11, request taxi", freq_mhz=137.7)
    p.speech.handle_text("Tbilisi Tower, Viper 11, ready for takeoff", freq_mhz=138.2)
    p.speech.handle_text("Tbilisi Departure, Viper 11, radar contact", freq_mhz=140.5)
    ctr = p.speech.handle_text("Caucasus Center, Viper 11, radar contact", freq_mhz=127.5)
    text = ctr.message.text.lower()
    assert "tbilisi approach" in text
    assert "139.500" in ctr.message.text
    assert "batumi" not in text
    pending = handoff_seq.get_pending(p.world)
    assert pending is not None and pending.airport_icao == "UGTB"


def test_filed_ifr_center_still_uses_cleared_destination():
    p = Platform(kneeboard=False, callsign="Viper 11")
    _place(p, "UGSB")
    p.speech.handle_text(
        "Batumi Clearance, Viper 11, request IFR to Kutaisi",
        freq_mhz=129.75,
    )
    p.speech.handle_text("Batumi Departure, Viper 11, radar contact", freq_mhz=128.5)
    ctr = p.speech.handle_text("Caucasus Center, Viper 11, radar contact", freq_mhz=127.5)
    assert "kutaisi approach" in ctr.message.text.lower()
    pending = handoff_seq.get_pending(p.world)
    assert pending is not None and pending.airport_icao == "UGKO"


def test_air_start_center_near_kutaisi_uses_nearest_field():
    p = Platform(kneeboard=False, callsign="Viper 11")
    _place(p, "UGKO", on_ground=False)
    ctr = p.speech.handle_text("Caucasus Center, Viper 11, radar contact", freq_mhz=127.5)
    text = ctr.message.text.lower()
    assert "kutaisi approach" in text
    assert "batumi approach" not in text
    pending = handoff_seq.get_pending(p.world)
    assert pending is not None and pending.airport_icao == "UGKO"
