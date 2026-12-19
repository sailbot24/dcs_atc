"""Nearest-airport selection + no sticky Batumi ownship without Export."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app.control import SESSION, _OWNSHIP_STALE_HIDE_S
from app.platform import Platform
from app.web_server import app
from bridge.ingest import TelemetryFrame
from world.state import nearest_airport


# Tbilisi-Lochini ramp / apron (near airport reference in airports.json).
_UGTB_RAMP = {"lat": 41.6695, "lon": 44.9548, "alt": 480, "heading_deg": 130}


def _ugtB_frame(seq: int = 1, *, model_time: float = 10.0) -> TelemetryFrame:
    return TelemetryFrame.from_dict(
        {
            "seq": seq,
            "model_time": model_time,
            "mission_name": "UGTB ramp fixture",
            "ownship": {
                "name": "Viper_11",
                "group": "Aerial-1",
                "lat": _UGTB_RAMP["lat"],
                "lon": _UGTB_RAMP["lon"],
                "alt": _UGTB_RAMP["alt"],
                "heading_deg": _UGTB_RAMP["heading_deg"],
                "on_ground": True,
                "coalition_id": 2,
            },
            "units": [],
            "airdromes": [
                {
                    "id": 1,
                    "name": "Tbilisi-Lochini",
                    "lat": 41.667,
                    "lon": 44.9563,
                    "alt": 480,
                    "heading_deg": 130,
                }
            ],
            "weather": {"temperature_c": 12},
            "radios": {"freq_mhz": 137.7},
        }
    )


def test_nearest_airport_ugtB_ramp_not_batumi():
    p = Platform(kneeboard=False)
    airports = p.theater["airports"]["airports"]
    hit = nearest_airport(_UGTB_RAMP["lat"], _UGTB_RAMP["lon"], airports)
    assert hit is not None
    assert hit["icao"] == "UGTB"
    assert hit["name"] == "Tbilisi-Lochini"
    assert hit["range_nm"] < 2.0

    batumi = next(a for a in airports if a["icao"] == "UGSB")
    # Sanity: Batumi is hundreds of nm away — must never win.
    from world.state import _haversine_nm

    assert _haversine_nm(_UGTB_RAMP["lat"], _UGTB_RAMP["lon"], batumi["lat"], batumi["lon"]) > 100


def test_set_tuned_freq_does_not_plant_batumi_ownship():
    p = Platform(kneeboard=False, callsign="Viper 11")
    assert p.world.ownship is None
    p.set_tuned_freq(130.0)
    assert p.world.ownship is None


def _reset_session_picture() -> None:
    """SESSION is process-global across tests — drop leftover Export picture."""
    p = SESSION._ensure_platform()
    p.world.clear_ownship_position()
    p.world.tracks.clear()
    p.world.airdromes = []
    p.world.updated_at = 0.0
    p.world.mission_name = None
    SESSION.telemetry_mode = "idle"


def test_map_ugtB_ramp_fixture_selects_tbilisi():
    client = TestClient(app)
    SESSION.configure(
        {
            "aircraft": "A-10C_2",
            "callsign": "Viper 11",
            "freq_mhz": 137.7,
            "kneeboard": False,
            "asr_enabled": False,
            "tts_enabled": False,
        }
    )
    _reset_session_picture()
    # Configure used to plant a fake Batumi ownship via set_tuned_freq.
    cold = client.get("/api/map").json()
    assert cold.get("ownship") is None
    assert cold.get("nearest_airport") is None

    p = SESSION._ensure_platform()
    p.ingest_frame(_ugtB_frame())
    SESSION.telemetry_mode = "idle"

    mp = client.get("/api/map").json()
    assert mp["ownship"] is not None
    assert abs(mp["ownship"]["lat"] - _UGTB_RAMP["lat"]) < 1e-4
    assert abs(mp["ownship"]["lon"] - _UGTB_RAMP["lon"]) < 1e-4
    assert mp["nearest_airport"] is not None
    assert mp["nearest_airport"]["icao"] == "UGTB"
    assert mp["nearest_airport"]["name"] == "Tbilisi-Lochini"


def test_map_hides_stale_ownship_while_listening():
    client = TestClient(app)
    SESSION.configure(
        {
            "aircraft": "A-10C_2",
            "callsign": "Viper 11",
            "freq_mhz": 130.0,
            "kneeboard": False,
            "asr_enabled": False,
            "tts_enabled": False,
        }
    )
    _reset_session_picture()
    p = SESSION._ensure_platform()
    p.ingest_frame(_ugtB_frame())
    # Age the *position* past the hide threshold while Listen is armed.
    # Frame updated_at can stay fresh (radio ticks) — that used to keep Batumi LIVE.
    p.world.ownship_updated_at = time.time() - (_OWNSHIP_STALE_HIDE_S + 5.0)
    p.world.updated_at = time.time()
    SESSION.telemetry_mode = "listening"

    mp = client.get("/api/map").json()
    assert mp["ownship"] is None
    assert mp["nearest_airport"] is None
    assert mp["live"]["ownship_stale_hidden"] is True
    assert mp["live"]["telemetry_mode"] == "listening"
    assert mp["position"]["source"] == "held_stale"

    st = client.get("/api/state").json()
    assert st["ownship"] is None
    assert st["position"]["source"] == "held_stale"
