"""ATIS / wind runway flip re-plans taxi and phrases amendment via templates."""

from atc.engine import ATCEngine, parse_wind_spoken
from charts.taxi_render import load_taxi_networks
from radio.contracts import Intent, IntentName
from radio.facts import RadioFacts
from radio.router import Station
from speech.voice_render import TemplateVoiceRenderer
from world.state import WorldState


def _batumi_net() -> dict:
    return load_taxi_networks()["airports"]["UGSB"]


def _batumi_engine(**kwargs) -> ATCEngine:
    net = _batumi_net()
    gnd = Station("Batumi Ground", "GROUND", 130.0, "atc", "UGSB")
    defaults = dict(
        airport_icao="UGSB",
        airport_name="Batumi",
        active_runway="13",
        taxi_routes=dict(net["routes"]),
        taxi_network=net,
        runway_headings={"13": 124.0, "31": 305.0},
        tower_name="Batumi Tower",
        tower_freq=131.0,
        stations=[gnd],
        airport_lat=41.6096,
        airport_lon=41.6002,
        runway_lengths_ft={"13": 6793.0, "31": 6793.0},
    )
    defaults.update(kwargs)
    return ATCEngine(**defaults)


def test_parse_wind_spoken():
    assert parse_wind_spoken("calm") == (None, 0.0)
    assert parse_wind_spoken("310 at 12") == (310.0, 12.0)
    assert parse_wind_spoken("090/8")[0] == 90.0


def test_preferred_runway_favors_headwind_batumi():
    eng = _batumi_engine()
    assert eng.preferred_runway_for_wind(310.0, 12.0) == "31"
    assert eng.preferred_runway_for_wind(120.0, 10.0) == "13"
    # Calm keeps current ATIS runway
    assert eng.preferred_runway_for_wind(None, 0.0) == "13"


def test_batumi_wind_flip_amends_taxi_via_templates():
    """Caucasus major with taxi graph: holding short of 13 → wind flip → amend to 31."""
    eng = _batumi_engine()
    gnd = eng.stations[0]
    world = WorldState()
    # Initial taxi to runway 13 via Bravo, Charlie
    msg = eng.handle(
        Intent(name=IntentName.REQUEST_TAXI, callsign="Viper 11", transcript="request taxi"),
        world,
        gnd,
    )
    assert "13" in msg.text
    assert "bravo" in msg.text.lower()
    st = eng._state("Viper 11")
    assert st.phase == "holding"
    assert st.runway == "13"
    assert st.taxi_route == ["Bravo", "Charlie"]
    assert eng.atis_letter == "G"

    # Opposing wind: air moving southeast → meteorological wind from ~310.
    # LoGetVectorWindVelocity points where air moves: toward ~130 → from 310.
    world.weather = {"wind": {"x": -4.5, "y": 0.0, "z": 3.5}, "pressure": 29.92}

    amend = eng.handle(
        Intent(name=IntentName.READY, callsign="Viper 11", transcript="holding short ready"),
        world,
        gnd,
    )
    text = amend.text.lower()
    assert eng.active_runway == "31"
    assert eng.atis_letter == "H"
    assert "amend" in text
    assert "31" in amend.text
    assert "whiskey" in text or "delta" in text
    assert st.runway == "31"
    assert st.taxi_route == ["Whiskey", "Delta"]
    assert amend.facts is not None
    assert amend.facts.get("template_key") == "taxi_amend"
    assert "31" in (amend.facts.get("must_include") or [])

    # Template path (no LLM) must render the amendment.
    rendered = TemplateVoiceRenderer(seed=0).render(RadioFacts.model_validate(amend.facts))
    assert "amend" in rendered.lower() or "amendment" in rendered.lower()
    assert "31" in rendered
    assert "whiskey" in rendered.lower() or "delta" in rendered.lower()


def test_atis_broadcast_reflects_wind_flip_and_letter_bump():
    eng = _batumi_engine()
    world = WorldState()
    world.weather = {"wind": {"x": -5.0, "y": 0.0, "z": 0.5}, "pressure": 29.92}
    # Wind velocity mostly south → from ~360/northish; still check flip path via sync.
    # Strong wind from 310:
    world.weather = {"wind": {"x": -4.0, "z": 3.2}, "pressure": 29.92}
    msg = eng.build_atis(world, station_callsign="Batumi Information", callsign="Viper 11")
    assert eng.active_runway == "31"
    assert eng.atis_letter == "H"
    assert "31" in msg.text
    assert "information h" in msg.text.lower() or "information H" in msg.text


def test_apron_taxi_after_flip_uses_new_route_without_amend():
    eng = _batumi_engine()
    gnd = eng.stations[0]
    world = WorldState()
    world.weather = {"wind": {"x": -4.5, "z": 3.5}, "pressure": 29.92}
    msg = eng.handle(
        Intent(name=IntentName.REQUEST_TAXI, callsign="Colt 11", transcript="request taxi"),
        world,
        gnd,
    )
    text = msg.text.lower()
    assert eng.active_runway == "31"
    assert "amend" not in text
    assert "31" in msg.text
    assert "whiskey" in text and "delta" in text
    assert msg.facts and msg.facts.get("template_key") == "taxi"


def test_after_amend_ready_handoffs_tower_not_re_amend():
    """Position-based amend route must not block the next Ground ready call."""
    from world.state import Ownship

    eng = _batumi_engine()
    gnd = eng.stations[0]
    world = WorldState()
    eng.handle(
        Intent(name=IntentName.REQUEST_TAXI, callsign="Viper 11", transcript="request taxi"),
        world,
        gnd,
    )
    world.weather = {"wind": {"x": -4.5, "z": 3.5}, "pressure": 29.92}
    amend = eng.handle(
        Intent(name=IntentName.READY, callsign="Viper 11", transcript="holding short"),
        world,
        gnd,
    )
    assert amend.facts and amend.facts.get("template_key") == "taxi_amend"
    # Non-apron route after amend: old equality check would re-amend forever.
    st = eng._state("Viper 11")
    assert st.runway == "31"
    st.taxi_route = ["Delta"]
    world.ownship = Ownship(
        unit_key="Viper_11",
        callsign="Viper 11",
        lat=41.6096,
        lon=41.6002,
        alt_ft=30.0,
        heading_deg=124.0,
        on_ground=True,
        coalition_id=2,
    )
    ready = eng.handle(
        Intent(name=IntentName.READY, callsign="Viper 11", transcript="ready for departure"),
        world,
        gnd,
    )
    text = ready.text.lower()
    assert "amend" not in text
    assert "tower" in text or "contact" in text or "switch" in text


def _apply_batumi_rwy31_wind(platform) -> None:
    from bridge.ingest import TelemetryFrame

    platform.ingest_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 20.0,
                "ownship": {
                    "name": "Viper_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 8000,
                    "heading_deg": 310,
                    "type": "F-16C_50",
                    "coalition_id": 2,
                    "on_ground": False,
                },
                "weather": {"wind": {"x": -4.5, "y": 0.0, "z": 3.5}, "pressure": 29.92},
                "units": [],
            }
        )
    )


def test_approach_and_landing_follow_atis_runway_after_wind_flip():
    """RTB after a wind flip must not recover to the departure / published runway."""
    from app.platform import Platform

    p = Platform(kneeboard=False, callsign="Viper 11")
    p.speech.handle_text("Batumi Ground, Viper 11, request taxi", freq_mhz=130.0)
    takeoff = p.speech.handle_text(
        "Batumi Tower, Viper 11, ready for departure", freq_mhz=131.0
    )
    assert "runway 13" in takeoff.message.text.lower()

    _apply_batumi_rwy31_wind(p)
    eng = p.atc_by_icao["UGSB"]
    assert eng.active_runway == "31"
    assert eng._state("Viper 11").runway == "13"

    atis = p.speech.handle_text("Batumi Information", freq_mhz=131.825)
    assert "31" in atis.message.text

    approach = p.speech.handle_text(
        "Batumi Approach, Viper 11, field in sight", freq_mhz=124.425
    )
    app_txt = approach.message.text.lower()
    assert "runway 31" in app_txt
    assert "runway 13" not in app_txt

    land = p.speech.handle_text(
        "Batumi Tower, Viper 11, request landing", freq_mhz=131.0
    )
    land_txt = land.message.text.lower()
    assert "cleared to land" in land_txt
    assert "runway 31" in land_txt
    assert "runway 13" not in land_txt
    assert eng._state("Viper 11").runway == "31"


def test_air_start_approach_uses_live_atis_runway():
    from app.platform import Platform

    p = Platform(kneeboard=False, callsign="Viper 11")
    _apply_batumi_rwy31_wind(p)
    assert p.atc_by_icao["UGSB"].active_runway == "31"

    approach = p.speech.handle_text(
        "Batumi Approach, Viper 11, field in sight", freq_mhz=124.425
    )
    assert "runway 31" in approach.message.text.lower()
    assert "runway 13" not in approach.message.text.lower()

    land = p.speech.handle_text("Batumi Tower, Viper 11, inbound", freq_mhz=131.0)
    assert "runway 31" in land.message.text.lower()
    assert "cleared to land" in land.message.text.lower()


def test_tower_takeoff_after_wind_flip_returns_to_ground():
    """Holding short of the old runway: Tower must not clear a downwind takeoff."""
    from app.platform import Platform

    p = Platform(kneeboard=False, callsign="Viper 11")
    taxi = p.speech.handle_text("Batumi Ground, Viper 11, request taxi", freq_mhz=130.0)
    assert "runway 13" in taxi.message.text.lower()

    _apply_batumi_rwy31_wind(p)
    assert p.atc_by_icao["UGSB"].active_runway == "31"

    takeoff = p.speech.handle_text(
        "Batumi Tower, Viper 11, ready for departure", freq_mhz=131.0
    )
    text = takeoff.message.text.lower()
    assert "cleared for takeoff" not in text
    assert "runway 31" in text
    assert "ground" in text
    assert "130.000" in takeoff.message.text

    amend = p.speech.handle_text(
        "Batumi Ground, Viper 11, holding short", freq_mhz=130.0
    )
    amend_txt = amend.message.text.lower()
    assert "31" in amend.message.text
    assert "amend" in amend_txt or "taxi" in amend_txt


def test_crosswind_hysteresis_keeps_active_runway():
    eng = _batumi_engine(active_runway="13")
    # Pure crosswind ~217°: both runways similar; keep 13.
    assert eng.preferred_runway_for_wind(217.0, 10.0) == "13"
    eng.set_active_runway("31")
    assert eng.preferred_runway_for_wind(217.0, 10.0) == "31"
    # Small noise toward 31 while on 13 must not flip without advantage.
    assert eng.preferred_runway_for_wind(220.0, 8.0, min_advantage_kt=2.0) == "31"
    eng.set_active_runway("13")
    assert eng.preferred_runway_for_wind(220.0, 8.0, min_advantage_kt=2.0) == "13"
