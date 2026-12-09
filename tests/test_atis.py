"""Enriched ATIS text + auto-listen API."""

from fastapi.testclient import TestClient

from app.control import SESSION
from app.platform import Platform
from app.web_server import app
from atc.engine import ATCEngine, weather_from_world
from bridge.ingest import TelemetryFrame
from world.state import WorldState


def test_weather_from_world_vector_and_pressure():
    world = WorldState()
    world.weather = {
        "wind": {"x": 0.0, "y": 0.0, "z": 4.115},  # ~8 kt from north-ish
        "pressure": 760.0,
        "temperature_c": 18,
    }
    wx = weather_from_world(world, default_wind="calm", default_qnh="2992")
    assert "at 8" in wx["wind"]
    assert wx["qnh"] == "2992" or len(wx["qnh"]) == 4
    assert wx["temp_c"] == "18"


def test_atis_zulu_adds_mission_start_to_model_time():
    """Live Export: model time is elapsed, start time is the clock offset."""
    eng = ATCEngine(
        airport_icao="UGSB",
        airport_name="Batumi",
        kind="civilian",
        active_runway="13",
    )
    world = WorldState()
    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 120,
                "mission_start_time": 8 * 3600,
                "units": [],
            }
        )
    )
    assert world.mission_start_s == 8 * 3600
    msg = eng.build_atis(world, station_callsign="Batumi Information", callsign="Colt 11")
    assert "0802" in msg.text
    assert msg.facts["slots"]["zulu"] == "0802"


def test_build_atis_includes_runway_letter_and_weather():
    eng = ATCEngine(
        airport_icao="UGSB",
        airport_name="Batumi",
        kind="civilian",
        active_runway="13",
        wind="090 at 5",
        qnh="2992",
    )
    world = WorldState()
    world.model_time = 18 * 3600 + 15 * 60  # 1815
    world.weather = {
        "wind": {"x": 2.0, "z": -2.0},
        "pressure": 29.92,
        "temperature_c": 21,
    }
    msg = eng.build_atis(world, station_callsign="Batumi Information", callsign="Colt 11")
    text = msg.text.lower()
    assert "information" in text
    assert "g" in text  # default letter
    assert "13" in msg.text or "runway 13" in text
    assert "1815" in msg.text
    assert msg.facts and msg.facts.get("template_key") == "atis"
    assert "13" in msg.facts.get("must_include", [])


def _clear_jet_radios() -> None:
    """Drop telemetry radio feed so manual COM tune is authoritative in tests."""
    p = SESSION._ensure_platform()
    p.world.radios = {}
    if p.world.ownship is not None:
        p.world.ownship.radio1_mhz = None
        p.world.ownship.radio2_mhz = None
        p.world.ownship.freq_mhz = None
    SESSION.radio1_mhz = None
    SESSION.radio2_mhz = None


def test_atis_api_and_snapshot_tuned():
    client = TestClient(app)
    _clear_jet_radios()
    SESSION.configure(
        {
            "aircraft": "A-10C_2",
            "callsign": "Colt 11",
            "freq_mhz": 131.825,
            "kneeboard": False,
            "asr_enabled": False,
            "tts_enabled": False,
        }
    )
    st = client.get("/api/state").json()
    assert st["atis"] is not None
    assert st["atis"]["tuned"] is True
    assert st["atis"]["callsign"] == "Batumi Information"
    assert st["atis"]["icao"] == "UGSB"
    assert st["atis"]["letter"]

    r = client.get("/api/atis", params={"freq_mhz": 131.825})
    assert r.status_code == 200
    body = r.json()
    assert "information" in body["text"].lower()
    assert "runway" in body["text"].lower() or "13" in body["text"]
    assert "audio_wav_b64" in body
    assert body["audio_sample_rate"] > 0
    assert body["station"]["callsign"] == "Batumi Information"

    miss = client.get("/api/atis", params={"freq_mhz": 249.5})
    assert miss.status_code == 404

    _clear_jet_radios()
    SESSION.configure({"freq_mhz": 249.5})
    st2 = client.get("/api/state").json()
    assert st2["atis"] is None


def test_atis_for_freq_none_when_not_atis():
    _clear_jet_radios()
    SESSION.configure({"freq_mhz": 249.5, "tts_enabled": False})
    assert SESSION.atis_for_freq(249.5) is None
    assert SESSION.atis_for_freq(131.825) is not None


def test_handle_atis_uses_world_weather():
    p = Platform(kneeboard=False, callsign="Colt 11")
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 3600,
                "ownship": {
                    "name": "Colt_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 100,
                    "heading_deg": 90,
                    "coalition_id": 2,
                    "on_ground": True,
                },
                "units": [],
                "weather": {"wind": {"x": 0, "z": 5}, "pressure": 29.85, "temperature_c": 16},
            }
        )
    )
    msg = p.atc.build_atis(p.world, station_callsign="Batumi Information", callsign="Colt 11")
    assert "16" in msg.text or "temperature" in msg.text.lower() or "wind" in msg.text.lower()
    assert msg.facts["slots"]["zulu"]
