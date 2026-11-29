"""Flight strip ownership: wrong airport blocked; skip-line discipline-gated."""

from app.platform import Platform
from radio import strip as flight_strip
from radio.discipline import RadioDiscipline


def test_cross_airport_ground_a_tower_b_blocked():
    p = Platform(kneeboard=False, callsign="Viper 11")
    # Batumi Ground binds origin UGSB
    taxi = p.speech.handle_text("Batumi Ground, Viper 11, request taxi", freq_mhz=130.0)
    assert "hold short" in taxi.message.text.lower()
    strip = flight_strip.get_strip(p.world)
    assert strip is not None and strip.origin_icao == "UGSB"

    # Senaki Tower must not continue Batumi strip
    bad = p.speech.handle_text("Senaki Tower, Viper 11, ready for takeoff", freq_mhz=139.0)
    assert "unable" in bad.message.text.lower()
    assert "batumi" in bad.message.text.lower() or "131.000" in bad.message.text
    # Senaki engine phase must not look like a successful takeoff continuation
    senaki = p.atc_by_icao["UGKS"]
    st = senaki.states.get("Viper 11")
    assert st is None or st.phase not in {"airborne", "airborne_handoff"}


def test_same_field_ground_to_tower_ok():
    p = Platform(kneeboard=False, callsign="Viper 11")
    p.speech.handle_text("Batumi Ground, Viper 11, request taxi", freq_mhz=130.0)
    to = p.speech.handle_text("Batumi Tower, Viper 11, ready for departure", freq_mhz=131.0)
    assert "cleared for takeoff" in to.message.text.lower()
    assert "unable" not in to.message.text.lower()
    strip = flight_strip.get_strip(p.world)
    assert strip is not None and strip.origin_icao == "UGSB"


def test_ifr_dest_approach_ok_after_batumi_origin():
    p = Platform(kneeboard=False, callsign="Viper 11")
    clr = p.speech.handle_text(
        "Batumi Clearance, Viper 11, request IFR to Kutaisi",
        freq_mhz=129.75,
    )
    assert "cleared to ugko" in clr.message.text.lower()
    strip = flight_strip.get_strip(p.world)
    assert strip is not None
    assert strip.origin_icao == "UGSB"
    assert strip.dest_icao == "UGKO"

    p.speech.handle_text("Batumi Departure, Viper 11, radar contact", freq_mhz=128.5)
    p.speech.handle_text("Caucasus Center, Viper 11, radar contact", freq_mhz=127.5)
    app = p.speech.handle_text("Kutaisi Approach, Viper 11, field in sight", freq_mhz=133.0)
    assert "approach" in app.message.text.lower()
    assert "unable" not in app.message.text.lower()


def test_air_start_awacs_binds_tactical():
    p = Platform(kneeboard=False, callsign="Colt 11", aircraft_id="A-10C_2")
    assert flight_strip.get_strip(p.world) is None
    p.speech.handle_text("Overlord, Colt 11 checking in", freq_mhz=251.0)
    strip = flight_strip.get_strip(p.world)
    assert strip is not None
    assert strip.leg == "tactical"
    assert p.world.control_lane == "tactical"


def test_strict_skip_when_pending_center():
    # Build the strip under lenient, then tighten for the skip check.
    p = Platform(kneeboard=False, callsign="Viper 11")
    p.speech.handle_text(
        "Batumi Clearance, Viper 11, request IFR to Kutaisi",
        freq_mhz=129.75,
    )
    p.speech.handle_text("Batumi Departure, Viper 11, radar contact", freq_mhz=128.5)
    pending = p.world.pending_handoff
    assert pending is not None and pending["facility"] == "CENTER"

    p.set_discipline("strict")
    # Skip Center — call Departure again while Center is armed
    skip = p.speech.handle_text("Batumi Departure, Viper 11, radar contact", freq_mhz=128.5)
    assert "unable" in skip.message.text.lower()
    assert "center" in skip.message.text.lower() or "127.500" in skip.message.text
