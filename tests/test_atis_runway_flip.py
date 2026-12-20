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


def test_placeholder_wind_keeps_published_runway_until_export_sample():
    """Empty weather must not treat the seeded ``{first heading} at 6`` as live.

    URKK publishes 23L but the first runway is 05R (heading 44). URMN publishes
    24 but the first runway is 06 (heading 55). A Ground taxi — and a windless
    telemetry frame — must keep that runway and the ATIS letter. A real
    northeast wind still flips Krasnodar to 05R.
    """
    import math

    from app.platform import Platform
    from bridge.ingest import TelemetryFrame

    expected = {"URKK": ("23L", "05R"), "URMN": ("24", "06")}
    for icao, (published, reciprocal) in expected.items():
        p = Platform(kneeboard=False, callsign="Viper 11")
        eng = p.atc_by_icao[icao]
        assert eng.active_runway == published
        gnd = next(
            s
            for s in p.router.stations
            if s.facility.upper() == "GROUND" and s.airport_icao == icao
        )
        p.set_tuned_freq(float(gnd.frequency_mhz))
        taxi = p.speech.handle_text(
            f"{gnd.callsign}, Viper 11, request taxi",
            freq_mhz=float(gnd.frequency_mhz),
        )
        assert eng.active_runway == published
        assert eng.atis_letter == "G"
        assert f"runway {published}" in taxi.message.text
        assert reciprocal not in taxi.message.text

        p.ingest_frame(
            TelemetryFrame.from_dict(
                {
                    "seq": 1,
                    "model_time": 5.0,
                    "weather": {"wind": None, "pressure": 760},
                    "ownship": {
                        "name": "Viper",
                        "lat": eng.airport_lat,
                        "lon": eng.airport_lon,
                        "alt": 30,
                        "heading_deg": 220,
                    },
                }
            )
        )
        assert eng.active_runway == published
        assert eng.atis_letter == "G"

    p = Platform(kneeboard=False, callsign="Viper 11")
    eng = p.atc_by_icao["URKK"]
    gnd = next(
        s
        for s in p.router.stations
        if s.facility.upper() == "GROUND" and s.airport_icao == "URKK"
    )
    p.set_tuned_freq(float(gnd.frequency_mhz))
    p.speech.handle_text(
        f"{gnd.callsign}, Viper 11, request taxi",
        freq_mhz=float(gnd.frequency_mhz),
    )
    # Air moving toward 220 → meteorological wind from ~040, headwind on 05R.
    speed_mps = 6.2
    to_rad = math.radians(220.0)
    p.world.weather = {
        "wind": {"x": speed_mps * math.cos(to_rad), "z": speed_mps * math.sin(to_rad)}
    }
    amend = p.speech.handle_text(
        f"{gnd.callsign}, Viper 11, holding short",
        freq_mhz=float(gnd.frequency_mhz),
    )
    assert eng.active_runway == "05R"
    assert eng.atis_letter == "H"
    assert "05R" in amend.message.text
    assert "amend" in amend.message.text.lower() or "amendment" in amend.message.text.lower()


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
