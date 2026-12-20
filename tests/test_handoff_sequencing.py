"""Facility ladder handoffs: civil CLR→…→CENTER→… and military TWR→AWACS."""

from app.platform import Platform
from radio import handoff as handoff_seq
from radio.contracts import IntentName
from radio.router import Station


def _stations() -> list[Station]:
    return [
        Station("Batumi Ground", "GROUND", 130.0, "atc", "UGSB"),
        Station("Batumi Tower", "TOWER", 131.0, "atc", "UGSB"),
        Station("Batumi Departure", "DEPARTURE", 128.5, "ifr", "UGSB"),
        Station("Kutaisi Approach", "APPROACH", 133.0, "ifr", "UGKO"),
        Station("Kutaisi Tower", "TOWER", 132.0, "atc", "UGKO"),
        Station("Caucasus Center", "CENTER", 127.5, "ifr", None),
        Station("Overlord", "AWACS", 251.0, "awacs", None),
        Station("Pointer", "JTAC_TERMINAL", 249.5, "jtac", None),
    ]


def test_theater_has_center_station():
    p = Platform(kneeboard=False)
    centers = [s for s in p.router.stations if s.facility.upper() == "CENTER"]
    assert len(centers) == 1
    assert centers[0].callsign == "Caucasus Center"
    assert abs(centers[0].frequency_mhz - 127.5) < 0.001
    assert centers[0].airport_icao is None


def test_next_after_civil_ladder():
    st = _stations()
    assert handoff_seq.next_after("CLEARANCE", st, origin_icao="UGSB").facility == "GROUND"
    assert handoff_seq.next_after("GROUND", st, origin_icao="UGSB").facility == "TOWER"
    dep = handoff_seq.next_after(
        "TOWER", st, airport_kind="civilian", origin_icao="UGSB", context="takeoff"
    )
    assert dep is not None and dep.facility == "DEPARTURE"
    ctr = handoff_seq.next_after("DEPARTURE", st, origin_icao="UGSB", dest_icao="UGKO")
    assert ctr is not None and ctr.facility == "CENTER"
    app = handoff_seq.next_after("CENTER", st, dest_icao="UGKO")
    assert app is not None and app.facility == "APPROACH"
    twr = handoff_seq.next_after("APPROACH", st, dest_icao="UGKO")
    assert twr is not None and twr.facility == "TOWER"
    gnd = handoff_seq.next_after("TOWER", st, dest_icao="UGSB", context="landing")
    assert gnd is not None and gnd.facility == "GROUND"


def test_next_after_military_takeoff_awacs():
    st = _stations()
    nxt = handoff_seq.next_after(
        "TOWER", st, airport_kind="military", origin_icao="UGKS", context="takeoff"
    )
    assert nxt is not None and nxt.facility == "AWACS"
    cas = handoff_seq.next_after("AWACS", st, context="cas")
    assert cas is not None and cas.facility == "JTAC_TERMINAL"


def test_next_after_civil_takeoff_falls_back_to_approach():
    """No DEPARTURE → Approach is the outbound substitute before AWACS."""
    st = [
        Station("Sukhumi Tower", "TOWER", 129.2, "atc", "UGSS"),
        Station("Sukhumi Approach", "APPROACH", 130.7, "ifr", "UGSS"),
        Station("Overlord", "AWACS", 251.0, "awacs", None),
    ]
    nxt = handoff_seq.next_after(
        "TOWER", st, airport_kind="civilian", origin_icao="UGSS", context="takeoff"
    )
    assert nxt is not None and nxt.facility == "APPROACH"
    assert nxt.airport_icao == "UGSS"


def test_air_start_awacs_checkin_sets_tactical_lane():
    p = Platform(kneeboard=False, callsign="Colt 11", aircraft_id="A-10C_2")
    assert p.world.control_lane is None
    msg = p.speech.handle_text("Overlord, Colt 11 checking in", freq_mhz=251.0)
    assert msg.intent.name in {IntentName.CHECK_IN, IntentName.CHECK_IN_CAS, IntentName.UNKNOWN}
    assert p.world.control_lane == "tactical"
    assert msg.message.text


def test_air_start_departure_radar_contact_sets_civil_lane():
    p = Platform(kneeboard=False, callsign="Viper 11")
    msg = p.speech.handle_text("Batumi Departure, Viper 11, radar contact", freq_mhz=128.5)
    assert "radar contact" in msg.message.text.lower()
    assert p.world.control_lane == "civil"
    assert "caucasus center" in msg.message.text.lower()


def test_lane_flip_civil_to_tactical():
    p = Platform(kneeboard=False, callsign="Viper 11")
    p.speech.handle_text("Batumi Departure, Viper 11, radar contact", freq_mhz=128.5)
    assert p.world.control_lane == "civil"
    p.speech.handle_text("Overlord, Viper 11 checking in", freq_mhz=251.0)
    assert p.world.control_lane == "tactical"
