"""VFR taxi networks, ground handoff, charts API, kneeboard taxi PNG."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.control import SESSION
from app.platform import Platform
from app.web_server import app
from charts.taxi_render import load_taxi_networks, render_taxi_png, taxi_chart_filename
from data.loader import load_theater
from kneeboard.publisher import KneeboardPublisher


def test_taxi_networks_cover_all_21():
    theater = load_theater("caucasus")
    icaos = {a["icao"] for a in theater["airports"]["airports"]}
    nets = (theater.get("taxi_networks") or {}).get("airports") or {}
    assert icaos == set(nets)
    assert len(nets) == 21
    for icao, net in nets.items():
        assert net.get("routes")
        assert any(k.startswith("to_runway_") for k in net["routes"])
        assert "to_parking" in net["routes"]
        assert net.get("sign_source") in {"in_game", "derived"}


def test_airports_taxi_synced_with_networks():
    theater = load_theater("caucasus")
    nets = theater["taxi_networks"]["airports"]
    for a in theater["airports"]["airports"]:
        assert a["taxi"]["to_parking"] == nets[a["icao"]]["routes"]["to_parking"]


def test_batumi_taxi_handoff_includes_tower_freq():
    p = Platform(kneeboard=False, callsign="Viper 11")
    p.set_tuned_freq(130.0)
    out = p.speech.handle_text("Batumi Ground, Viper 11, request taxi", freq_mhz=130.0)
    text = out.message.text.lower()
    assert "hold short" in text
    assert "13" in out.message.text or "runway" in text
    assert "bravo" in text or "charlie" in text
    assert "131.000" in out.message.text or "131" in out.message.text
    assert "tower" in text
    assert out.message.facts and out.message.facts.get("template_key") == "taxi"


def test_charts_api():
    client = TestClient(app)
    idx = client.get("/api/charts")
    assert idx.status_code == 200
    body = idx.json()
    assert len(body["charts"]) == 21
    r = client.get("/api/charts/UGSB")
    assert r.status_code == 200
    chart = r.json()
    assert chart["icao"] == "UGSB"
    assert "<svg" in chart["svg"]
    assert chart["route_active"]
    assert any(f["facility"] == "TOWER" for f in chart["frequencies"])
    miss = client.get("/api/charts/XXXX")
    assert miss.status_code == 404


def test_charts_api_highlights_live_taxi_path():
    """Engine graph path is painted onto the existing Caucasus SVG chart."""
    # Isolate from other tests that leave ownship on the shared SESSION platform.
    SESSION.platform = None
    client = TestClient(app)
    chart = client.get("/api/charts/UGSB").json()
    path = chart["path"]
    assert path["source"] == "graph"
    assert path["runway"] == "13"
    assert len(path["node_path"]) >= 2
    assert path["node_path"][0] == "apron"
    assert path["node_path"][-1] == path["hold_short_node"] == "hs_13"
    assert "Bravo" in path["taxiway_names"] or "Charlie" in path["taxiway_names"]
    assert 'id="dcs-atc-taxi-path"' in chart["svg"]
    assert 'data-source="graph"' in chart["svg"]
    assert chart["route_active"] == path["taxiway_names"]


def test_inject_path_highlight_idempotent():
    from charts.taxi_render import apply_path_highlight, load_taxi_networks

    net = load_taxi_networks()["airports"]["UGSB"]
    raw = (Path("data/theaters/caucasus/charts/UGSB.svg")).read_text(encoding="utf-8")
    path = {
        "runway": "13",
        "node_path": ["apron", "mid", "exita", "hs_13"],
        "taxiway_names": ["Bravo", "Charlie"],
        "source": "graph",
    }
    once = apply_path_highlight(raw, net, path)
    twice = apply_path_highlight(once, net, path)
    assert once.count('id="dcs-atc-taxi-path"') == 1
    assert twice.count('id="dcs-atc-taxi-path"') == 1
    assert "7dffa0" in once


def test_kneeboard_taxi_png(tmp_path, monkeypatch):
    import kneeboard.render as kr

    monkeypatch.setattr(kr, "default_kneeboard_root", lambda profile="DCS": tmp_path / profile / "Kneeboard")
    nets = load_taxi_networks()["airports"]
    pub = KneeboardPublisher(aircraft_id="A-10C_2", profile="DCS", also_local=tmp_path / "local")
    paths = pub.publish_taxi_chart(nets["UGSB"])
    assert paths
    assert all(p.exists() for p in paths)
    assert any(p.name == taxi_chart_filename("UGSB") for p in paths)
    # 9-line filename unchanged helper still present
    assert kr.LIVE_FILENAME.startswith("01_")


def test_svg_files_exist():
    root = Path("data/theaters/caucasus/charts")
    nets = load_taxi_networks()["airports"]
    for icao in nets:
        assert (root / f"{icao}.svg").exists()


def test_render_taxi_png_size():
    net = load_taxi_networks()["airports"]["UGKO"]
    img = render_taxi_png(net)
    assert img.size == (1024, 1536)
