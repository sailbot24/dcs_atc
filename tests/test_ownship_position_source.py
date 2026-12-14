"""Sticky Batumi after Replay / radio-only frames must not look like a live fix."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app.control import SESSION, _OWNSHIP_STALE_HIDE_S
from app.web_server import app
from bridge.ingest import TelemetryFrame
from world.state import WorldState


_BATUMI = {"lat": 41.6103, "lon": 41.5997, "alt": 10, "heading_deg": 130}
_UGTB = {"lat": 41.6695, "lon": 44.9548, "alt": 480, "heading_deg": 130}


def _frame(
    *,
    seq: int,
    ownship: dict | None,
    units: list | None = None,
    radios: dict | None = None,
    model_time: float = 1.0,
) -> TelemetryFrame:
    return TelemetryFrame.from_dict(
        {
            "seq": seq,
            "model_time": model_time,
            "mission_name": "pos-source fixture",
            "ownship": ownship,
            "units": units or [],
            "airdromes": [],
            "weather": {},
            "radios": radios or {"freq_mhz": 130.0},
        }
    )


def _reset() -> None:
    p = SESSION._ensure_platform()
    p.world.clear_ownship_position()
    p.world.tracks.clear()
    p.world.airdromes = []
    p.world.updated_at = 0.0
    p.world.mission_name = None
    SESSION.telemetry_mode = "idle"


def test_idle_position_source_says_listen_not_started():
    client = TestClient(app)
    SESSION.configure(
        {
            "aircraft": "A-10C_2",
            "callsign": "Viper 11",
            "kneeboard": False,
            "asr_enabled": False,
            "tts_enabled": False,
        }
    )
    _reset()
    SESSION.telemetry_mode = "idle"
    st = client.get("/api/state").json()
    assert st["telemetry_mode"] == "idle"
    assert st["ownship"] is None
    assert st["position"]["source"] == "idle"
    assert "Listen not started" in st["position"]["label"]
    assert st["position"]["nearest_icao"] is None

    mp = client.get("/api/map").json()
    assert mp["ownship"] is None
    assert mp["nearest_airport"] is None
    assert mp["position"]["source"] == "idle"
    assert mp["live"]["position_source"] == "idle"


def test_radio_only_frames_do_not_refresh_ownship_age():
    """Replay Batumi, then Export ticks with no lat/lon — position age must stall."""
    world = WorldState()
    world.apply_frame(
        _frame(
            seq=1,
            ownship={
                "name": "Viper_11",
                "lat": _BATUMI["lat"],
                "lon": _BATUMI["lon"],
                "alt": _BATUMI["alt"],
                "heading_deg": 130,
                "on_ground": True,
                "coalition_id": 2,
            },
        )
    )
    assert world.ownship is not None
    assert world.ownship_source == "export"
    pos_at = world.ownship_updated_at
    assert pos_at > 0

    time.sleep(0.05)
    world.apply_frame(
        _frame(
            seq=2,
            ownship=None,
            radios={"radio1_mhz": 137.7, "radio2_mhz": 138.2},
            model_time=2.0,
        )
    )
    # Still holding Batumi coords in world (engines may use last known),
    # but the position timestamp must NOT advance with the radio tick.
    assert world.ownship is not None
    assert abs(world.ownship.lat - _BATUMI["lat"]) < 1e-4
    assert world.ownship_updated_at == pos_at
    assert world.updated_at > pos_at
    assert world.ownship.radio1_mhz == 137.7


def test_human_flag_integer_one_is_ownship_fallback():
    world = WorldState()
    world.apply_frame(
        _frame(
            seq=1,
            ownship=None,
            units=[
                {
                    "id": "p1",
                    "name": "Colt_11",
                    "lat": _UGTB["lat"],
                    "lon": _UGTB["lon"],
                    "alt": _UGTB["alt"],
                    "heading_deg": 90,
                    "human": 1,
                    "coalition_id": 2,
                }
            ],
        )
    )
    assert world.ownship is not None
    assert world.ownship_source == "human_unit"
    assert abs(world.ownship.lat - _UGTB["lat"]) < 1e-4


def test_map_hides_batumi_when_listen_gets_radio_only_frames():
    """After Batumi Replay, Listen + radio-only Export must not keep Batumi LIVE."""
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
    _reset()
    p = SESSION._ensure_platform()

    # Simulate Replay sample at Batumi (idle).
    p.ingest_frame(
        _frame(
            seq=1,
            ownship={
                "name": "Viper_11",
                "lat": _BATUMI["lat"],
                "lon": _BATUMI["lon"],
                "alt": 10,
                "heading_deg": 130,
                "on_ground": True,
                "coalition_id": 2,
            },
        )
    )
    SESSION.telemetry_mode = "idle"
    cold = client.get("/api/map").json()
    assert cold["ownship"] is not None
    assert cold["nearest_airport"]["icao"] == "UGSB"
    assert cold["position"]["source"] == "export"

    # Arm Listen — must clear the held Replay fix immediately.
    p.world.clear_ownship_position()
    SESSION.telemetry_mode = "listening"
    after_listen = client.get("/api/map").json()
    assert after_listen["ownship"] is None
    assert after_listen["nearest_airport"] is None
    assert after_listen["position"]["source"] == "none"

    # Radio-only frames keep telemetry "fresh" but must not resurrect Batumi.
    p.ingest_frame(
        _frame(
            seq=2,
            ownship=None,
            radios={"radio1_mhz": 137.7},
            model_time=5.0,
        )
    )
    mid = client.get("/api/map").json()
    assert mid["ownship"] is None
    assert mid["position"]["source"] == "none"
    assert mid["live"]["fresh"] is True or mid["live"]["age_s"] is not None

    # Real UGTB Export fix.
    p.ingest_frame(
        _frame(
            seq=3,
            ownship={
                "name": "Viper_11",
                "lat": _UGTB["lat"],
                "lon": _UGTB["lon"],
                "alt": _UGTB["alt"],
                "heading_deg": 130,
                "on_ground": True,
                "coalition_id": 2,
            },
            radios={"radio1_mhz": 137.7},
            model_time=6.0,
        )
    )
    live = client.get("/api/map").json()
    assert live["ownship"] is not None
    assert live["nearest_airport"]["icao"] == "UGTB"
    assert live["position"]["source"] == "export"
    assert live["position"]["nearest_icao"] == "UGTB"
    assert live["live"]["position_source"] == "export"


def test_map_hides_when_ownship_age_exceeds_threshold_even_if_frames_fresh():
    client = TestClient(app)
    SESSION.configure(
        {
            "aircraft": "A-10C_2",
            "callsign": "Viper 11",
            "kneeboard": False,
            "asr_enabled": False,
            "tts_enabled": False,
        }
    )
    _reset()
    p = SESSION._ensure_platform()
    p.ingest_frame(
        _frame(
            seq=1,
            ownship={
                "name": "Viper_11",
                "lat": _BATUMI["lat"],
                "lon": _BATUMI["lon"],
                "alt": 10,
                "on_ground": True,
            },
        )
    )
    # Frames keep arriving (radio), position clock is old.
    p.world.ownship_updated_at = time.time() - (_OWNSHIP_STALE_HIDE_S + 5.0)
    p.world.updated_at = time.time()
    SESSION.telemetry_mode = "listening"

    mp = client.get("/api/map").json()
    assert mp["ownship"] is None
    assert mp["live"]["ownship_stale_hidden"] is True
    assert mp["position"]["source"] == "held_stale"
    assert mp["position"]["nearest_icao"] == "UGSB"
