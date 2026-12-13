from fastapi.testclient import TestClient

from app.control import SESSION
from app.web_server import app
from bridge.ingest import TelemetryFrame
from world.state import Ownship, WorldState


def test_radio_pair_from_jet_payload():
    r1, r2 = WorldState._radio_pair(
        {"radio1_mhz": 251.0, "radio2_mhz": 138.05, "source": "map:A-10C_2"}
    )
    assert r1 == 251.0
    assert r2 == 138.05


def test_radio_pair_from_cockpit_file_blob():
    import json

    blob = json.dumps({"comm1_mhz": 249.5, "comm2_mhz": 124.0})
    r1, r2 = WorldState._radio_pair({"file": blob})
    assert r1 == 249.5
    assert r2 == 124.0


def test_ownship_gets_both_radios():
    world = WorldState()
    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1,
                "ownship": {
                    "name": "Colt_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 100,
                    "heading_deg": 90,
                    "type": "A-10C_2",
                    "coalition_id": 2,
                },
                "radios": {"radio1_mhz": 251.0, "radio2_mhz": 138.05},
                "units": [],
            }
        )
    )
    assert world.ownship is not None
    assert world.ownship.radio1_mhz == 251.0
    assert world.ownship.radio2_mhz == 138.05
    assert world.ownship.freq_mhz == 251.0


def test_control_syncs_active_com():
    client = TestClient(app)
    p = SESSION._ensure_platform()
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 2,
                "model_time": 2,
                "ownship": {
                    "name": "Colt_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 100,
                    "heading_deg": 90,
                    "coalition_id": 2,
                },
                "radios": {"radio1_mhz": 251.0, "radio2_mhz": 138.05},
                "units": [],
            }
        )
    )
    st = client.get("/api/state").json()
    assert st["radio1_mhz"] == 251.0
    assert st["radio2_mhz"] == 138.05
    assert st["active_radio"] == 1
    assert abs(st["freq_mhz"] - 251.0) < 0.001
    assert st["radios_source"] == "jet"

    cfg = client.post("/api/configure", json={"active_radio": 2})
    assert cfg.status_code == 200
    body = cfg.json()
    assert body["active_radio"] == 2
    assert abs(body["freq_mhz"] - 138.05) < 0.001


def test_state_autoswitch_writes_cockpit_hint(monkeypatch, tmp_path):
    """Detecting a different TypeName must not 500 /api/state, and must stamp the cockpit hint."""
    written: dict = {}

    def fake_hint(aircraft_id, profile="DCS", saved_games=None):
        written["aircraft_id"] = aircraft_id
        written["profile"] = profile
        path = tmp_path / "cockpit-hint.json"
        path.write_text(aircraft_id, encoding="utf-8")
        return path

    monkeypatch.setattr("bridge.install.write_cockpit_hint", fake_hint)
    p = SESSION._ensure_platform()
    monkeypatch.setattr(p, "set_aircraft", lambda *args, **kwargs: written.setdefault("set", args))

    prev_id = SESSION.aircraft_id
    prev_detected = SESSION.aircraft_detected
    prev_own = p.world.ownship
    try:
        SESSION.aircraft_id = "A-10C_2"
        SESSION.aircraft_detected = None
        p.world.ownship = Ownship(
            unit_key="sync#1",
            callsign="Colt 11",
            type_name="F-16C_50",
            lat=41.61,
            lon=41.60,
        )
        st = TestClient(app).get("/api/state")
        assert st.status_code == 200
        body = st.json()
        assert body["aircraft"]["id"] == "F-16C_50"
        assert written["aircraft_id"] == "F-16C_50"
        assert written["profile"] == SESSION.profile
        assert written["set"][0] == "F-16C_50"
    finally:
        SESSION.aircraft_id = prev_id
        SESSION.aircraft_detected = prev_detected
        p.world.ownship = prev_own


def test_resolve_aircraft_id_ignores_wstype_level():
    from dtc.aircraft import A10, HORNET, VIPER, resolve_aircraft_id

    assert resolve_aircraft_id("1") is None
    assert resolve_aircraft_id("2") is None
    assert resolve_aircraft_id("4") is None
    assert resolve_aircraft_id("A-10C_2") == A10
    assert resolve_aircraft_id("F-16C_50") == VIPER
    assert resolve_aircraft_id("FA-18C_hornet") == HORNET
    assert resolve_aircraft_id("A-10C") == A10
    assert resolve_aircraft_id("Hornet") == HORNET


def test_state_autoswitch_ignores_wstype_level(monkeypatch, tmp_path):
    """A live frame whose type is wsType level 1 must not retarget the session at the Hornet."""
    written: dict = {}

    def fake_hint(aircraft_id, profile="DCS", saved_games=None):
        written["aircraft_id"] = aircraft_id
        return tmp_path / "cockpit-hint.json"

    monkeypatch.setattr("bridge.install.write_cockpit_hint", fake_hint)
    p = SESSION._ensure_platform()
    monkeypatch.setattr(p, "set_aircraft", lambda *args, **kwargs: written.setdefault("set", args))

    prev_id = SESSION.aircraft_id
    prev_detected = SESSION.aircraft_detected
    prev_own = p.world.ownship
    try:
        SESSION.aircraft_id = "A-10C_2"
        SESSION.aircraft_detected = None
        p.world.ownship = Ownship(
            unit_key="sync#wstype",
            callsign="Colt 11",
            type_name="1",
            lat=41.61,
            lon=41.60,
        )
        st = TestClient(app).get("/api/state")
        assert st.status_code == 200
        body = st.json()
        assert body["aircraft"]["id"] == "A-10C_2"
        assert "set" not in written
    finally:
        SESSION.aircraft_id = prev_id
        SESSION.aircraft_detected = prev_detected
        p.world.ownship = prev_own


def test_dashboard_has_com2():
    client = TestClient(app)
    html = client.get("/").text
    assert "COM 2" in html
    assert "radio2Disp" in html
    assert "com2Btn" in html
