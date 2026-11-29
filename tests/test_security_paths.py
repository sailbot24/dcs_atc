"""Path / input hardening for theater, ICAO, and telemetry replay."""

import pytest
from fastapi.testclient import TestClient

from app.control import SESSION, ControlSession
from app.web_server import app
from data.loader import load_theater, safe_icao, safe_theater_name, theater_path


def test_safe_theater_name_rejects_traversal():
    with pytest.raises(ValueError):
        safe_theater_name("../etc")
    with pytest.raises(ValueError):
        safe_theater_name("caucasus/../../etc")
    with pytest.raises(ValueError):
        theater_path("..")
    assert safe_theater_name("caucasus") == "caucasus"
    assert load_theater("caucasus")["name"] == "caucasus"


def test_safe_icao_rejects_path_bits():
    assert safe_icao("UGSB") == "UGSB"
    assert safe_icao("ugsb") == "UGSB"
    assert safe_icao("../x") is None
    assert safe_icao("UGSB.svg") is None
    assert safe_icao("") is None


def test_replay_path_must_stay_under_data(tmp_path):
    outside = tmp_path / "evil.jsonl"
    outside.write_text("{}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="data/"):
        ControlSession._safe_replay_path(str(outside))

    ok = ControlSession._safe_replay_path("data/samples/telemetry_sample.jsonl")
    assert ok.name == "telemetry_sample.jsonl"
    assert "data" in ok.parts


def test_api_rejects_bad_theater_and_replay_escape():
    import os

    client = TestClient(app)
    bad = client.post("/api/configure", json={"theater": "../etc"})
    assert bad.status_code == 400

    outside = r"C:\Windows\win.ini" if os.name == "nt" else "/etc/passwd"
    escape = client.post("/api/telemetry/replay", json={"path": outside})
    assert escape.status_code == 400


def test_api_charts_rejects_traversal_icao():
    client = TestClient(app)
    r = client.get("/api/charts/../UGSB")
    assert r.status_code == 404


def test_chart_get_does_not_require_kneeboard_publish():
    client = TestClient(app)
    r = client.get("/api/charts/UGSB")
    assert r.status_code == 200
    body = r.json()
    assert "svg" in body
    # Default GET should not claim kneeboard writes
    assert body.get("kneeboard_paths") == []


def test_telemetry_port_clamped():
    with pytest.raises(ValueError):
        SESSION.start_telemetry(port=80)
    with pytest.raises(ValueError):
        SESSION.start_telemetry(port=70000)


def test_safe_profile_name_rejects_traversal():
    from bridge.install import safe_profile_name

    assert safe_profile_name("DCS.openbeta") == "DCS.openbeta"
    with pytest.raises(ValueError):
        safe_profile_name("../evil")
    with pytest.raises(ValueError):
        safe_profile_name("DCS/../../evil")


def test_export_filename_rejects_traversal():
    from dtc.export import _safe_export_filename

    assert _safe_export_filename("pkg.dtc") == "pkg.dtc"
    # Directory components are stripped to the basename (still cannot escape folder).
    assert _safe_export_filename("../evil.dtc") == "evil.dtc"
    assert _safe_export_filename("..\\evil.dtc") == "evil.dtc"
    with pytest.raises(ValueError):
        _safe_export_filename("..")
    with pytest.raises(ValueError):
        _safe_export_filename("")
