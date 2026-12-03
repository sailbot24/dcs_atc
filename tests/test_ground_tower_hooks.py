"""Ground → Tower hold-short position/words hooks + parking release."""

from atc.engine import ATCEngine
from radio.contracts import Intent, IntentName
from radio.discipline import RadioDiscipline
from radio import handoff as handoff_seq
from radio import strip as flight_strip
from radio.router import Station
from world.state import Ownship, WorldState


BATUMI_LAT, BATUMI_LON = 41.6096, 41.6002


def _ground_station() -> Station:
    return Station(
        callsign="Batumi Ground",
        facility="GROUND",
        frequency_mhz=130.0,
        agency="atc",
        airport_icao="UGSB",
    )


def _tower_station() -> Station:
    return Station(
        callsign="Batumi Tower",
        facility="TOWER",
        frequency_mhz=131.0,
        agency="atc",
        airport_icao="UGSB",
    )


def _engine(*, kind: str = "civilian", discipline: str = "lenient") -> ATCEngine:
    stations = [_ground_station(), _tower_station()]
    return ATCEngine(
        airport_icao="UGSB",
        airport_name="Batumi",
        kind=kind,
        active_runway="13",
        tower_name="Batumi Tower",
        tower_freq=131.0,
        stations=stations,
        airport_lat=BATUMI_LAT,
        airport_lon=BATUMI_LON,
        discipline=RadioDiscipline.from_value(discipline),
    )


def _world_near(*, on_ground: bool = True) -> WorldState:
    world = WorldState()
    world.ownship = Ownship(
        unit_key="u1",
        callsign="Viper 11",
        lat=BATUMI_LAT + 0.001,
        lon=BATUMI_LON,
        on_ground=on_ground,
    )
    return world


def _world_far() -> WorldState:
    world = WorldState()
    # ~5 nm away
    world.ownship = Ownship(
        unit_key="u1",
        callsign="Viper 11",
        lat=BATUMI_LAT + 0.08,
        lon=BATUMI_LON,
        on_ground=True,
    )
    return world


def test_region_from_icao():
    assert flight_strip.region_from_icao("UGSB") == "georgia"
    assert flight_strip.region_from_icao("URSS") == "russia"
    assert flight_strip.region_from_icao("LTAC") == "turkey"
    assert flight_strip.region_from_icao("XXXX") == "generic"


def test_holding_short_near_contact_tower():
    eng = _engine(kind="civilian")
    world = _world_near()
    st = eng._state("Viper 11")
    st.phase = "holding"
    intent = Intent(
        name=IntentName.READY,
        callsign="Viper 11",
        transcript="Batumi Ground, Viper 11, holding short runway 13",
        slots={"holding_short": True},
    )
    msg = eng.handle(intent, world, _ground_station())
    assert msg is not None
    lower = msg.text.lower()
    assert "contact" in lower
    assert "batumi tower" in lower
    assert "131.000" in msg.text or "131" in msg.text
    pending = handoff_seq.get_pending(world)
    assert pending is not None and pending.facility == "TOWER"


def test_holding_short_military_switch():
    eng = _engine(kind="military")
    world = _world_near()
    st = eng._state("Viper 11")
    st.phase = "holding"
    intent = Intent(
        name=IntentName.READY,
        callsign="Viper 11",
        transcript="Ground, Viper 11, holding short",
        slots={"holding_short": True},
    )
    msg = eng.handle(intent, world, _ground_station())
    assert msg is not None
    lower = msg.text.lower()
    assert "switch" in lower
    assert "contact" not in lower


def test_far_strict_continue_taxi():
    eng = _engine(discipline="strict")
    world = _world_far()
    st = eng._state("Viper 11")
    st.phase = "holding"
    intent = Intent(
        name=IntentName.READY,
        callsign="Viper 11",
        transcript="Ground, Viper 11, holding short",
        slots={"holding_short": True},
    )
    msg = eng.handle(intent, world, _ground_station())
    assert msg is not None
    lower = msg.text.lower()
    assert "continue taxi" in lower
    assert handoff_seq.get_pending(world) is None


def test_far_lenient_still_handoff():
    eng = _engine(discipline="lenient")
    world = _world_far()
    st = eng._state("Viper 11")
    st.phase = "holding"
    intent = Intent(
        name=IntentName.READY,
        callsign="Viper 11",
        transcript="Ground, Viper 11, holding short",
        slots={"holding_short": True},
    )
    msg = eng.handle(intent, world, _ground_station())
    assert msg is not None
    assert "contact" in msg.text.lower()
    assert handoff_seq.get_pending(world) is not None


def test_parking_approved_releases_sortie():
    eng = _engine()
    world = _world_near()
    flight_strip.set_strip(
        world,
        flight_strip.FlightStrip(origin_icao="UGSB", expected_facility="GROUND"),
    )
    handoff_seq.arm_pending(
        world,
        handoff_seq.HandoffTarget(
            facility="TOWER",
            callsign="Batumi Tower",
            frequency_mhz=131.0,
            airport_icao="UGSB",
        ),
        from_facility="GROUND",
    )
    world.control_lane = "civil"
    st = eng._state("Viper 11")
    st.phase = "taxi_in"
    intent = Intent(
        name=IntentName.READY,
        callsign="Viper 11",
        transcript="Ground, Viper 11, ready for parking",
    )
    msg = eng.handle(intent, world, _ground_station())
    assert msg is not None
    assert "parking approved" in msg.text.lower()
    assert st.phase == "parking"
    assert flight_strip.get_strip(world) is None
    assert handoff_seq.get_pending(world) is None
    assert world.control_lane is None


def test_platform_passes_airport_lat_lon():
    from app.platform import Platform

    p = Platform(kneeboard=False, callsign="Viper 11")
    batumi = p.atc_by_icao["UGSB"]
    assert batumi.airport_lat is not None
    assert batumi.airport_lon is not None
    assert abs(batumi.airport_lat - BATUMI_LAT) < 0.01
    assert batumi.region == "georgia"
