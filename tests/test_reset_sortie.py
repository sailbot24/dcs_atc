from fastapi.testclient import TestClient

from app.control import SESSION
from app.platform import Platform
from app.web_server import app
from bridge.ingest import TelemetryFrame


def test_reset_clears_atc_and_awacs_task():
    p = Platform(theater="caucasus", callsign="Colt 11", aircraft_id="A-10C_2", kneeboard=False)
    tower = next(s for s in p.router.stations if s.facility.upper() == "TOWER" and s.airport_icao == "UGSB")
    p.speech.handle_text("Colt 11 ready for takeoff", freq_mhz=tower.frequency_mhz)
    assert p.atc.states
    phase = next(iter(p.atc.states.values())).phase
    assert phase in {"airborne", "airborne_handoff"}

    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1,
                "ownship": {
                    "name": "Colt_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 2000,
                    "heading_deg": 90,
                    "type": "A-10C_2",
                    "coalition_id": 2,
                },
                "fuel": {"fuel_kg": 2500},
                "payload": {"stations": [{"name": "GBU-12"}]},
                "units": [
                    {
                        "id": "obs1",
                        "name": "Scout_1",
                        "lat": 41.648,
                        "lon": 41.71,
                        "alt": 40,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 2,
                    },
                    {
                        "id": "tgt1",
                        "name": "T72_1",
                        "lat": 41.65,
                        "lon": 41.72,
                        "alt": 85,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 1,
                    },
                ],
            }
        )
    )
    p.speech.handle_text("Overlord, Colt 11 checking in", freq_mhz=251.0)
    assert p.awacs.director.active_task is not None

    p.reset_sortie(keep_picture=True)
    assert p.atc.states == {}
    assert p.awacs.director.active_task is None
    assert p.jtac.pilots == {}
    assert p.world.ownship is not None  # picture kept
    assert p.world.active_cas_site is None


def test_reset_clears_strip_so_home_ground_accepts_taxi():
    """IFR arrival arms a dest-field strip. Reset must not keep blocking origin Ground."""
    p = Platform(theater="caucasus", callsign="Viper 11", kneeboard=False)
    p.speech.handle_text(
        "Batumi Clearance, Viper 11, request IFR to Kutaisi",
        freq_mhz=129.75,
    )
    p.speech.handle_text("Kutaisi Approach, Viper 11, field in sight", freq_mhz=133.0)
    assert p.world.flight_strip is not None
    assert p.world.pending_handoff is not None

    p.reset_sortie(keep_picture=True)
    assert p.world.flight_strip is None
    assert p.world.pending_handoff is None
    assert p.world.control_lane is None

    gnd = p.speech.handle_text("Batumi Ground, Viper 11, request taxi", freq_mhz=130.0)
    text = gnd.message.text.lower()
    assert "unable" not in text
    assert "hold short" in text


def _ramp_frame(*, seq: int, model_time: float, mission_name: str) -> TelemetryFrame:
    return TelemetryFrame.from_dict(
        {
            "seq": seq,
            "model_time": model_time,
            "mission_name": mission_name,
            "ownship": {
                "name": "Colt_11",
                "lat": 41.61,
                "lon": 41.60,
                "alt": 15,
                "heading_deg": 130,
                "on_ground": True,
                "coalition_id": 2,
                "type": "A-10C_2",
            },
        }
    )


def test_new_mission_clears_airborne_phase_so_ground_taxis():
    """Loading another sortie must not keep the previous takeoff phase."""
    p = Platform(theater="caucasus", callsign="Colt 11", aircraft_id="A-10C_2", kneeboard=False)
    tower = next(s for s in p.router.stations if s.facility.upper() == "TOWER" and s.airport_icao == "UGSB")
    p.speech.handle_text("Colt 11 ready for takeoff", freq_mhz=tower.frequency_mhz)
    assert next(iter(p.atc.states.values())).phase in {"airborne", "airborne_handoff"}

    assert p.ingest_frame(_ramp_frame(seq=1, model_time=400, mission_name="Morning Range")) is False
    assert p.atc.states, "clock advancing inside one mission must keep the sortie"

    assert p.ingest_frame(_ramp_frame(seq=2, model_time=12, mission_name="Evening Range")) is True
    assert p.atc.states == {}
    assert p.world.ownship is not None

    gnd = p.speech.handle_text("Batumi Ground, Colt 11, request taxi", freq_mhz=130.0)
    text = gnd.message.text.lower()
    assert "say intentions" not in text
    assert "unable" not in text
    assert "hold short" in text


def test_mission_retry_rewinds_clock_and_releases_strip():
    """Retry keeps the mission name but rewinds LoGetModelTime. Strip must drop."""
    p = Platform(theater="caucasus", callsign="Viper 11", kneeboard=False)
    p.speech.handle_text("Batumi Clearance, Viper 11, request IFR to Kutaisi", freq_mhz=129.75)
    p.speech.handle_text("Kutaisi Approach, Viper 11, field in sight", freq_mhz=133.0)
    assert p.world.flight_strip is not None

    assert p.ingest_frame(_ramp_frame(seq=1, model_time=500, mission_name="Caucasus IFR")) is False
    assert p.world.flight_strip is not None

    assert p.ingest_frame(_ramp_frame(seq=2, model_time=3, mission_name="Caucasus IFR")) is True
    assert p.world.flight_strip is None
    assert p.world.pending_handoff is None

    gnd = p.speech.handle_text("Batumi Ground, Viper 11, request taxi", freq_mhz=130.0)
    text = gnd.message.text.lower()
    assert "unable" not in text
    assert "hold short" in text


def test_api_reset():
    client = TestClient(app)
    SESSION._log("pilot", "temp history")
    r = client.post("/api/reset", json={"keep_picture": True, "clear_log": True})
    assert r.status_code == 200
    body = r.json()
    assert body["active_task"] is None
    # Fresh system line after clear
    kinds = [e["kind"] for e in body.get("log") or []]
    assert "system" in kinds
