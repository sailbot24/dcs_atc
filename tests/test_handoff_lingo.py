"""Handoff lingo: Contact/Switch, AcceptHandoff, pending listen arming."""

from app.platform import Platform
from radio.contracts import IntentName
from speech.nlu import IntentParser


def test_nlu_accept_handoff_phrases():
    nlu = IntentParser()
    for phrase in (
        "Viper 11 switching",
        "contacting Overlord",
        "going over to departure",
        "changing frequency",
        "wilco",
        "roger",
    ):
        intent, _ = nlu.parse(phrase, default_callsign="Viper 11")
        assert intent.name == IntentName.ACCEPT_HANDOFF, phrase


def test_nlu_radar_contact_vs_check_in():
    nlu = IntentParser()
    rad, _ = nlu.parse("Batumi Departure, Viper 11, radar contact", default_callsign="Viper 11")
    assert rad.name == IntentName.RADAR_CONTACT
    chk, _ = nlu.parse("Overlord, Viper 11 checking in", default_callsign="Viper 11")
    assert chk.name == IntentName.CHECK_IN


def test_tower_with_you_holding_short_is_a_clearance():
    """Initial Tower contact is 'with you, holding short', not an AWACS check-in."""
    p = Platform(kneeboard=False, callsign="Viper 11")
    tower = next(s for s in p.router.stations if s.facility == "TOWER" and s.airport_icao == "UGSB")
    result = p.speech.handle_text(
        "Batumi Tower, Viper 11, with you, holding short runway 13",
        freq_mhz=tower.frequency_mhz,
    )
    text = result.message.text.lower()
    assert result.intent.name == IntentName.READY
    assert "go ahead" not in text
    assert "takeoff" in text or "line up" in text


def test_takeoff_arms_pending_and_accept_ack():
    p = Platform(kneeboard=False, callsign="Viper 11")
    tower = next(s for s in p.router.stations if s.facility == "TOWER" and s.airport_icao == "UGSB")
    to = p.speech.handle_text("Viper 11 ready for takeoff", freq_mhz=tower.frequency_mhz)
    assert "Contact Batumi Departure" in to.message.text or "Contact" in to.message.text
    assert p.world.pending_handoff is not None
    assert p.world.pending_handoff["facility"] == "DEPARTURE"
    assert abs(float(p.world.pending_handoff["frequency_mhz"]) - 128.5) < 0.001

    ack = p.speech.handle_text("Viper 11 switching", freq_mhz=tower.frequency_mhz)
    assert ack.intent.name == IntentName.ACCEPT_HANDOFF
    assert "roger" in ack.message.text.lower()
    assert "departure" in ack.message.text.lower()
    # Still armed until they TX on Departure
    assert p.world.pending_handoff is not None


def test_next_facility_listening_clears_on_radar_contact():
    p = Platform(kneeboard=False, callsign="Viper 11")
    tower = next(s for s in p.router.stations if s.facility == "TOWER" and s.airport_icao == "UGSB")
    p.speech.handle_text("Viper 11 ready for takeoff", freq_mhz=tower.frequency_mhz)
    assert p.world.pending_handoff is not None

    dep = p.speech.handle_text("Batumi Departure, Viper 11, radar contact", freq_mhz=128.5)
    assert "radar contact" in dep.message.text.lower()
    assert p.world.pending_handoff is None or p.world.pending_handoff["facility"] == "CENTER"
    # Departure arms Center next
    assert p.world.pending_handoff is not None
    assert p.world.pending_handoff["facility"] == "CENTER"


def test_military_takeoff_uses_switch_and_arms_awacs():
    p = Platform(kneeboard=False, callsign="Colt 11")
    tower = next(s for s in p.router.stations if s.facility == "TOWER" and s.airport_icao == "UGKS")
    go = p.speech.handle_text("Colt 11 ready for takeoff", freq_mhz=tower.frequency_mhz)
    assert "Switch Overlord" in go.message.text or (
        "Overlord" in go.message.text and "251" in go.message.text
    )
    assert p.world.pending_handoff is not None
    assert p.world.pending_handoff["facility"] == "AWACS"

    # Soft entry once listening: bare callsign on Overlord
    soft = p.speech.handle_text("Colt 11", freq_mhz=251.0)
    assert soft.message.text
    assert p.world.pending_handoff is None or p.world.control_lane == "tactical"
