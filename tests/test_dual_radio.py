from fastapi.testclient import TestClient

from app.control import SESSION
from app.web_server import app
from bridge.ingest import TelemetryFrame
from world.state import WorldState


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


def test_dashboard_has_com2():
    client = TestClient(app)
    html = client.get("/").text
    assert "COM 2" in html
    assert "radio2Disp" in html
    assert "com2Btn" in html
