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


def _ownship_frame(
    *,
    seq: int,
    model_time: float,
    lat: float,
    lon: float,
    alt_m: float,
    on_ground: bool,
    mission_name: str = "Caucasus CAP",
) -> TelemetryFrame:
    return TelemetryFrame.from_dict(
        {
            "seq": seq,
            "model_time": model_time,
            "mission_name": mission_name,
            "ownship": {
                "name": "Viper_11",
                "group": "Viper",
                "lat": lat,
                "lon": lon,
                "alt": alt_m,
                "heading_deg": 130,
                "on_ground": on_ground,
                "coalition_id": 2,
                "type": "F-16C_50",
            },
        }
    )


def test_in_mission_respawn_other_field_releases_strip():
    """Slotting to another field in the same mission must not keep the old origin."""
    p = Platform(theater="caucasus", callsign="Viper 11", aircraft_id="F-16C_50", kneeboard=False)
    assert p.ingest_frame(
        _ownship_frame(seq=1, model_time=30, lat=41.6096, lon=41.6002, alt_m=10, on_ground=True)
    ) is False
    taxi = p.speech.handle_text("Batumi Ground, Viper 11, request taxi", freq_mhz=130.0)
    assert "hold short" in taxi.message.text.lower()
    assert p.world.flight_strip is not None

    # Same mission, later clock, same unit name — DCS respawn / slot change to Tbilisi.
    assert p.ingest_frame(
        _ownship_frame(seq=2, model_time=90, lat=41.667, lon=44.9563, alt_m=480, on_ground=True)
    ) is True
    assert p.world.flight_strip is None
    assert p.atc_by_icao["UGSB"].states == {}

    gnd = p.speech.handle_text("Tbilisi Ground, Viper 11, request taxi", freq_mhz=137.7)
    text = gnd.message.text.lower()
    assert "unable" not in text
    assert "hold short" in text


def test_in_mission_respawn_same_field_after_takeoff_allows_taxi():
    """Crash then respawn on the departure ramp must clear the airborne phase."""
    p = Platform(theater="caucasus", callsign="Viper 11", aircraft_id="F-16C_50", kneeboard=False)
    p.ingest_frame(
        _ownship_frame(seq=1, model_time=30, lat=41.6096, lon=41.6002, alt_m=10, on_ground=True)
    )
    p.speech.handle_text("Batumi Ground, Viper 11, request taxi", freq_mhz=130.0)
    p.speech.handle_text("Batumi Tower, Viper 11, ready for takeoff", freq_mhz=131.0)
    assert p.atc.states["Viper 11"].phase in {"airborne", "airborne_handoff"}

    p.ingest_frame(
        _ownship_frame(seq=2, model_time=80, lat=41.72, lon=41.75, alt_m=1800, on_ground=False)
    )
    # Respawn back on the Batumi ramp after dying ~12 nm out.
    assert p.ingest_frame(
        _ownship_frame(seq=3, model_time=95, lat=41.6096, lon=41.6002, alt_m=10, on_ground=True)
    ) is True
    assert p.atc.states == {}

    gnd = p.speech.handle_text("Batumi Ground, Viper 11, request taxi", freq_mhz=130.0)
    text = gnd.message.text.lower()
    assert "say intentions" not in text
    assert "unable" not in text
    assert "hold short" in text


def test_normal_flight_and_landing_do_not_reset_sortie():
    """A 0.2 s position step and a touchdown must keep the live strip."""
    p = Platform(theater="caucasus", callsign="Viper 11", aircraft_id="F-16C_50", kneeboard=False)
    p.ingest_frame(
        _ownship_frame(seq=1, model_time=30, lat=41.6096, lon=41.6002, alt_m=10, on_ground=True)
    )
    p.speech.handle_text("Batumi Ground, Viper 11, request taxi", freq_mhz=130.0)
    strip = dict(p.world.flight_strip or {})
    assert strip.get("origin_icao") == "UGSB"

    assert p.ingest_frame(
        _ownship_frame(seq=2, model_time=30.2, lat=41.6100, lon=41.6005, alt_m=10, on_ground=True)
    ) is False
    assert p.world.flight_strip is not None

    p.ingest_frame(
        _ownship_frame(seq=3, model_time=200, lat=41.62, lon=41.58, alt_m=40, on_ground=False)
    )
    # Touchdown a few meters along the runway.
    assert p.ingest_frame(
        _ownship_frame(seq=4, model_time=200.2, lat=41.6202, lon=41.5798, alt_m=12, on_ground=True)
    ) is False
    assert p.world.flight_strip is not None
    assert p.atc.states["Viper 11"].phase in {"holding", "taxi"}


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
