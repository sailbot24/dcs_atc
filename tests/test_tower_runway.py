"""Tower runway clearances: line-up, cross non-active, takeoff/landing (fixtures)."""

from atc.engine import ATCEngine, reciprocal_runway
from radio.contracts import Intent, IntentName
from radio.discipline import RadioDiscipline
from radio.router import Station
from speech.nlu import IntentParser
from world.state import WorldState


def _batumi_tower(**kwargs) -> tuple[ATCEngine, Station, WorldState]:
    twr = Station("Batumi Tower", "TOWER", 131.0, "atc", "UGSB")
    eng = ATCEngine(
        airport_icao="UGSB",
        airport_name="Batumi",
        kind="civilian",
        active_runway="13",
        runway_ids=["13", "31"],
        taxi_routes={"to_runway_13": ["Bravo", "Charlie"], "to_runway_31": ["Bravo", "Delta"]},
        tower_name="Batumi Tower",
        tower_freq=131.0,
        dep_name="Batumi Departure",
        dep_freq=128.5,
        stations=[twr],
        **kwargs,
    )
    return eng, twr, WorldState()


def test_reciprocal_runway():
    assert reciprocal_runway("13") == "31"
    assert reciprocal_runway("31") == "13"
    assert reciprocal_runway("05R") == "23L"


def test_nlu_request_cross_runway():
    intent, _ = IntentParser().parse(
        "Batumi Tower, Viper 11, request cross runway 31",
        default_callsign="Viper 11",
    )
    assert intent.name == IntentName.REQUEST_CROSS
    assert intent.slots.get("runway") == "31"


def test_lineup_binds_atis_active_runway():
    eng, twr, world = _batumi_tower()
    st = eng._state("Viper 11")
    st.phase = "holding"
    st.runway = "31"  # stale
    msg = eng.handle(
        Intent(name=IntentName.LINE_UP, callsign="Viper 11", transcript="line up"),
        world,
        twr,
    )
    assert "line up and wait" in msg.text.lower()
    assert "13" in msg.text
    assert eng._state("Viper 11").runway == "13"
    assert eng._state("Viper 11").phase == "lined_up"
    assert msg.facts and msg.facts.get("template_key") == "lineup"


def test_cross_non_active_cleared():
    eng, twr, world = _batumi_tower()
    msg = eng.handle(
        Intent(
            name=IntentName.REQUEST_CROSS,
            callsign="Viper 11",
            transcript="request cross runway 31",
            slots={"runway": "31"},
        ),
        world,
        twr,
    )
    assert "cross runway 31" in msg.text.lower()
    assert msg.clearance and msg.clearance.kind == "cross"
    assert msg.facts and msg.facts.get("template_key") == "cross"


def test_cross_active_runway_unable():
    eng, twr, world = _batumi_tower()
    msg = eng.handle(
        Intent(
            name=IntentName.REQUEST_CROSS,
            callsign="Viper 11",
            transcript="request cross runway 13",
            slots={"runway": "13"},
        ),
        world,
        twr,
    )
    assert "unable" in msg.text.lower()
    assert "active" in msg.text.lower()
    assert "hold short" in msg.text.lower()


def test_takeoff_hold_when_strip_occupied():
    eng, twr, world = _batumi_tower()
    other = eng._state("Hawk 11")
    other.phase = "lined_up"
    eng._occupy_strip("13", "Hawk 11", "lineup")

    st = eng._state("Viper 11")
    st.phase = "holding"
    msg = eng.handle(
        Intent(
            name=IntentName.REQUEST_TAKEOFF,
            callsign="Viper 11",
            transcript="ready for takeoff",
        ),
        world,
        twr,
    )
    assert "hold short" in msg.text.lower()
    assert "hawk 11" in msg.text.lower()


def test_landing_binds_active_and_blocks_when_busy():
    eng, twr, world = _batumi_tower()
    st = eng._state("Viper 11")
    st.phase = "airborne"
    ok = eng.handle(
        Intent(name=IntentName.REQUEST_LANDING, callsign="Viper 11", transcript="request landing"),
        world,
        twr,
    )
    assert "cleared to land" in ok.text.lower()
    assert "13" in ok.text
    assert "vacate" in ok.text.lower()

    busy = eng.handle(
        Intent(name=IntentName.REQUEST_LANDING, callsign="Hawk 11", transcript="request landing"),
        world,
        twr,
    )
    assert "continue approach" in busy.text.lower()
    assert "occupied" in busy.text.lower()


def test_vacate_releases_strip_for_next_landing():
    eng, twr, world = _batumi_tower()
    eng._state("Viper 11").phase = "inbound"
    eng._occupy_strip("13", "Viper 11", "landing")
    eng.handle(
        Intent(name=IntentName.RUNWAY_VACATED, callsign="Viper 11", transcript="runway vacated"),
        world,
        twr,
    )
    msg = eng.handle(
        Intent(name=IntentName.REQUEST_LANDING, callsign="Hawk 11", transcript="request landing"),
        world,
        twr,
    )
    assert "cleared to land" in msg.text.lower()


def test_strict_discipline_blocks_takeoff_from_apron():
    eng, twr, world = _batumi_tower(discipline=RadioDiscipline.from_value("strict"))
    eng._state("Viper 11").phase = "apron"
    msg = eng.handle(
        Intent(
            name=IntentName.REQUEST_TAKEOFF,
            callsign="Viper 11",
            transcript="ready for takeoff",
        ),
        world,
        twr,
    )
    assert "hold short" in msg.text.lower()
    assert "cleared for takeoff" not in msg.text.lower()


def test_lenient_takeoff_from_holding_uses_atis_runway():
    eng, twr, world = _batumi_tower()
    eng._state("Viper 11").phase = "holding"
    msg = eng.handle(
        Intent(
            name=IntentName.REQUEST_TAKEOFF,
            callsign="Viper 11",
            transcript="ready for departure",
        ),
        world,
        twr,
    )
    assert "cleared for takeoff" in msg.text.lower()
    assert "13" in msg.text
    assert "128.500" in msg.text or "128.5" in msg.text
