from app.platform import Platform
from radio.contracts import IntentName


def test_civilian_gate_to_gate_batumi():
    p = Platform(kneeboard=False, callsign="Viper 11")

    p.set_tuned_freq(131.825)
    atis = p.speech.handle_text("Batumi Information", freq_mhz=131.825)
    assert "information" in atis.message.text.lower()
    assert "qnh" in atis.message.text.lower()

    p.set_tuned_freq(130.0)
    start = p.speech.handle_text("Batumi Ground, Viper 11, request startup", freq_mhz=130.0)
    assert start.intent.name == IntentName.REQUEST_STARTUP
    assert "startup approved" in start.message.text.lower()

    push = p.speech.handle_text("Batumi Ground, Viper 11, request pushback", freq_mhz=130.0)
    assert push.intent.name == IntentName.REQUEST_PUSHBACK
    assert "pushback" in push.message.text.lower()

    taxi = p.speech.handle_text("Batumi Ground, Viper 11, request taxi", freq_mhz=130.0)
    assert "hold short" in taxi.message.text.lower()
    assert taxi.message.clearance and taxi.message.clearance.hold_short

    p.set_tuned_freq(131.0)
    to = p.speech.handle_text("Batumi Tower, Viper 11, ready for departure", freq_mhz=131.0)
    assert "cleared for takeoff" in to.message.text.lower()
    assert "batumi departure" in to.message.text.lower()
    assert "128.500" in to.message.text

    land = p.speech.handle_text("Batumi Tower, Viper 11, request landing", freq_mhz=131.0)
    assert "cleared to land" in land.message.text.lower()
    assert "batumi ground" in land.message.text.lower()
    assert "130.000" in land.message.text

    p.set_tuned_freq(130.0)
    park = p.speech.handle_text("Batumi Ground, Viper 11, taxi to parking", freq_mhz=130.0)
    assert park.intent.name == IntentName.REQUEST_TAXI_PARKING
    assert "parking" in park.message.text.lower()


def test_tower_inbound_and_visual_are_landing_not_takeoff():
    """First call to tower defaults to phase apron; arrival words must not clear takeoff."""
    p = Platform(kneeboard=False, callsign="Viper 11")

    inbound = p.speech.handle_text("Batumi Tower, Viper 11, inbound", freq_mhz=131.0)
    assert inbound.intent.name == IntentName.REQUEST_LANDING
    assert "cleared to land" in inbound.message.text.lower()
    assert "takeoff" not in inbound.message.text.lower()
    assert "departure" not in inbound.message.text.lower()

    p2 = Platform(kneeboard=False, callsign="Viper 11")
    visual = p2.speech.handle_text(
        "Batumi Tower, Viper 11, request visual approach", freq_mhz=131.0
    )
    assert "cleared to land" in visual.message.text.lower()
    assert "takeoff" not in visual.message.text.lower()

    p3 = Platform(kneeboard=False, callsign="Viper 11")
    ground = p3.speech.handle_text("Batumi Ground, Viper 11, inbound", freq_mhz=130.0)
    assert "taxi via" not in ground.message.text.lower()
    assert "hold short" not in ground.message.text.lower()

    p4 = Platform(kneeboard=False, callsign="Colt 11")
    mil = p4.speech.handle_text("Senaki Tower, Colt 11, inbound", freq_mhz=139.0)
    assert "cleared to land" in mil.message.text.lower()
    assert "takeoff" not in mil.message.text.lower()
    assert "overlord" not in mil.message.text.lower()


def test_military_senaki_line_up_then_takeoff():
    p = Platform(kneeboard=False, callsign="Colt 11")
    eng = p.atc_by_icao["UGKS"]
    assert eng.kind == "military"

    p.set_tuned_freq(138.0)
    taxi = p.speech.handle_text("Senaki Ground, Colt 11, request taxi", freq_mhz=138.0)
    assert "hold short" in taxi.message.text.lower()
    assert "taxi to runway" in taxi.message.text.lower()

    p.set_tuned_freq(139.0)
    ready = p.speech.handle_text("Senaki Tower, Colt 11, holding short", freq_mhz=139.0)
    assert "line up and wait" in ready.message.text.lower()

    go = p.speech.handle_text("Senaki Tower, Colt 11, ready for takeoff", freq_mhz=139.0)
    assert "cleared for takeoff" in go.message.text.lower()
    assert "Overlord" in go.message.text
    assert "251.000" in go.message.text or "251" in go.message.text
    assert p.world.control_lane == "tactical"


def test_ifr_clearance_departure_approach_kutaisi():
    p = Platform(kneeboard=False, callsign="Viper 11")
    p.set_tuned_freq(129.75)
    clr = p.speech.handle_text(
        "Batumi Clearance, Viper 11, request IFR to Kutaisi",
        freq_mhz=129.75,
    )
    assert clr.intent.name == IntentName.REQUEST_IFR_CLEARANCE
    assert "cleared to ugko" in clr.message.text.lower()
    assert clr.message.clearance and clr.message.clearance.squawk
    assert "batumi ground" in clr.message.text.lower()
    assert "130.000" in clr.message.text

    p.set_tuned_freq(128.5)
    dep = p.speech.handle_text("Batumi Departure, Viper 11, radar contact", freq_mhz=128.5)
    assert "radar contact" in dep.message.text.lower()
    assert "caucasus center" in dep.message.text.lower()
    assert "127.500" in dep.message.text

    p.set_tuned_freq(127.5)
    ctr = p.speech.handle_text("Caucasus Center, Viper 11, radar contact", freq_mhz=127.5)
    assert "radar contact" in ctr.message.text.lower()
    assert "kutaisi approach" in ctr.message.text.lower()
    assert "133.000" in ctr.message.text

    p.set_tuned_freq(133.0)
    app = p.speech.handle_text("Kutaisi Approach, Viper 11, field in sight", freq_mhz=133.0)
    assert "approach" in app.message.text.lower()
    assert "07" in app.message.text  # Kutaisi active runway
    assert "kutaisi tower" in app.message.text.lower()
    assert "132.000" in app.message.text
