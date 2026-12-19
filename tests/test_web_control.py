import numpy as np
from fastapi.testclient import TestClient

from app.control import SESSION
from app.web_server import app
from bridge.ingest import TelemetryFrame
from radio.contracts import Intent, IntentName, RadioMessage
from speech.audio_io import float_to_wav_bytes, wav_bytes_to_float
from speech.metrics import LatencyStats
from speech.pipeline import SpeechResult


def test_web_dashboard_and_radio():
    client = TestClient(app)
    r = client.get("/")
    assert r.status_code == 200
    assert "DCS-ATC" in r.text
    assert "Voice stack" in r.text
    assert 'id="asrEngine"' in r.text
    assert "moonshine-tiny" in r.text
    assert "Mission map" in r.text
    assert 'data-tab="map"' in r.text
    assert 'data-tab="settings"' in r.text
    assert 'id="panel-settings"' in r.text
    assert "Hold PTT" in r.text
    assert "Bind HOTAS" in r.text
    assert "COM1 PTT" in r.text
    assert "COM2 PTT" in r.text
    assert 'id="atisStrip"' in r.text
    assert "ATIS_DEBOUNCE_MS" in r.text
    assert "stopAtisAudio" in r.text
    assert "ATIS_GAP_MS" in r.text
    assert "unlockAtisAudio" in r.text
    assert "atisNeedsGesture" in r.text
    assert "atisImmediateOnce" in r.text
    assert "armAtisImmediate" in r.text
    assert "atisImmediateFreq" in r.text
    assert 'data-tab="charts"' in r.text
    assert 'id="chartSvgHost"' in r.text
    assert 'id="radio1Disp"' in r.text
    assert 'id="radio2Disp"' in r.text
    assert 'id="com1Role"' in r.text
    assert 'id="com2Role"' in r.text
    assert 'data-bind-hotas="1"' in r.text
    assert 'data-bind-hotas="2"' in r.text
    assert "tiles.openfreemap.org/styles/dark" in r.text
    assert "maplibre-gl" in r.text

    st = client.get("/api/state")
    assert st.status_code == 200
    body = st.json()
    assert "aircraft" in body
    assert "voice" in body
    assert "sortie" in body
    assert body["sortie"]["phase"] is None
    assert body["sortie"]["last_clearance"] is None
    assert body["sortie"]["flight_strip"] is None
    assert body["voice"]["mode"] == "ptt+text"
    assert body["voice"]["asr_engine"] == "faster-whisper"

    mp = client.get("/api/map")
    assert mp.status_code == 200
    map_body = mp.json()
    assert map_body["theater"] == "caucasus"
    assert map_body["map"]["bounds"]["south"] < map_body["map"]["bounds"]["north"]
    assert any(a["icao"] == "UGSB" for a in map_body["airports"])
    assert len(map_body.get("stations") or []) >= 20
    assert any(abs(float(s["frequency_mhz"]) - 131.0) < 0.001 for s in map_body["stations"])
    assert 'id="mapFreqList"' in r.text
    assert 'id="mapFreqClear"' in r.text
    assert "freq-rail" in r.text
    # Freq rail is Map-only (inside map-body), not a persistent every-tab chrome.
    assert "Map only" in r.text
    assert "stays on every tab" not in r.text
    assert "Arm local ASR" not in r.text
    assert "Arm local TTS" not in r.text
    assert 'id="asr"' not in r.text
    assert 'id="tts"' not in r.text
    assert 'id="heard"' in r.text
    assert 'id="stripPhase"' in r.text
    assert 'id="stripClearance"' in r.text
    assert 'id="stripExpected"' in r.text
    assert 'id="tuneExpected"' in r.text
    assert "Tune expected" in r.text
    assert 'id="stationTuneList"' in r.text
    assert "tuneActiveCom" in r.text
    assert "click to tune active COM" in r.text
    assert "Station list (reference)" not in r.text
    # Charts fit remaining viewport height (Map-only freq rail); keep route sidebar.
    assert "#chartSvgHost svg" in r.text
    assert "max-height: 100%" in r.text
    assert 'id="chartRoute"' in r.text
    assert 'class="chart-side"' in r.text
    # Diagnostics demoted to Settings (not a default Control column).
    assert r.text.index('id="panel-settings"') < r.text.index('id="diagLog"')
    assert r.text.index('id="panel-control"') < r.text.index('id="panel-settings"')
    assert "File log for debug" in r.text
    assert "setPttPhase" in r.text
    assert "LISTENING" in r.text
    assert 'id="chartPathMeta"' in r.text
    assert 'id="chartFreqs"' in r.text
    assert "selectMapAirport" in r.text
    assert "maybeAutoSelectNearestAirport" in r.text
    assert "updatePositionDebug" in r.text
    assert 'id="posSourceLabel"' in r.text
    assert 'id="telBanner"' in r.text
    assert "No telemetry: Listen not started" in r.text
    assert "ensureTelemetryListening" in r.text
    assert "airportsWithFrequencies" in r.text
    assert "bindAirportMarker" in r.text
    assert "natoSvg" in r.text
    assert "natoIcon" in r.text
    assert "box-shadow: inset 0 0 0 1px #fff" in r.text
    assert map_body["bullseye"] is not None
    assert "live" in map_body
    assert "mission" in map_body
    assert "mission_airdromes" in map_body
    assert "tracks" in map_body
    assert "nearest_airport" in map_body
    assert "position" in map_body
    assert map_body["position"]["source"] in {"none", "export", "human_unit", "held_stale", "idle"}
    assert map_body.get("show_package_default") is False

    cfg = client.post(
        "/api/configure",
        json={
            "aircraft": "A-10C_2",
            "callsign": "Colt 11",
            "freq_mhz": 249.5,
            "kneeboard": False,
            "asr_enabled": False,
            "tts_enabled": False,
        },
    )
    assert cfg.status_code == 200
    assert cfg.json()["voice"]["asr_enabled"] is False

    # Seed a hostile ground track so JTAC has something to brief
    p = SESSION._ensure_platform()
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
                    "coalition_id": 2,
                    "on_ground": False,
                },
                "units": [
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
                    {
                        "id": "f1",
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
                ],
                "radios": {"freq_mhz": 249.5},
            }
        )
    )

    tx = client.post(
        "/api/radio",
        json={"text": "Pointer, Colt 11, IP inbound", "freq_mhz": 249.5},
    )
    assert tx.status_code == 200
    body = tx.json()
    assert "ready to copy" in body["reply"].lower()
    assert body["intent"]
    assert "audio_wav_b64" in body
    assert body["audio_wav_b64"]
    assert body.get("audio_sample_rate", 0) > 0
    assert body["state"]["voice"]["tts_enabled"] is True


def test_state_exposes_sortie_strip_after_ground():
    """Clearance/strip card reads phase + last clearance + expected next from engines."""
    client = TestClient(app)
    client.post(
        "/api/configure",
        json={"callsign": "Viper 11", "freq_mhz": 130.0, "asr_enabled": False, "tts_enabled": False},
    )
    client.post("/api/reset", json={"keep_picture": True, "clear_log": True})
    tx = client.post(
        "/api/radio",
        json={"text": "Batumi Ground, Viper 11, request taxi", "freq_mhz": 130.0},
    )
    assert tx.status_code == 200
    assert "taxi" in tx.json()["reply"].lower()

    st = client.get("/api/state").json()
    sortie = st["sortie"]
    assert sortie["phase"] == "holding"
    assert sortie["last_clearance"] is not None
    assert sortie["last_clearance"]["kind"] == "taxi"
    assert "taxi" in (sortie["last_clearance"].get("text") or "").lower()
    strip = sortie["flight_strip"]
    assert strip is not None
    assert strip["origin_icao"] == "UGSB"
    assert strip["last_facility"] == "GROUND"
    assert strip["expected_facility"] == "TOWER"
    assert strip["expected_callsign"] == "Batumi Tower"
    assert abs(float(strip["expected_freq_mhz"]) - 131.0) < 0.001
    # UI "Tune expected" posts this strip freq via /api/configure (display/engine facts only).
    tuned = client.post(
        "/api/configure",
        json={"freq_mhz": float(strip["expected_freq_mhz"]), "asr_enabled": False, "tts_enabled": False},
    )
    assert tuned.status_code == 200
    assert abs(float(tuned.json()["freq_mhz"]) - 131.0) < 0.001


def test_wav_roundtrip():
    tone = (np.sin(np.linspace(0, 40, 16000)) * 0.2).astype(np.float32)
    wav = float_to_wav_bytes(tone, 16000)
    pcm, sr = wav_bytes_to_float(wav)
    assert sr == 16000
    assert len(pcm) == 16000
    assert float(np.max(np.abs(pcm))) > 0.05


def test_radio_audio_ptt(monkeypatch):
    client = TestClient(app)
    p = SESSION._ensure_platform()

    def fake_handle_audio(audio, sample_rate=16000, freq_mhz=None):
        return SpeechResult(
            transcript="Pointer, Colt 11, IP inbound",
            intent=Intent(name=IntentName.REQUEST_NINE_LINE, callsign="Colt 11", transcript="Pointer, Colt 11, IP inbound"),
            message=RadioMessage(
                facility="JTAC_TERMINAL",
                callsign="Pointer",
                text="Colt 11, Pointer, ready to copy",
                expect_readback=True,
            ),
            latency=LatencyStats(asr_ms=12, nlu_ms=2, engine_ms=1, tts_ttfb_ms=5, total_ms=20),
            audio=(np.sin(np.linspace(0, 30, 4800)) * 0.3).astype(np.float32),
            sample_rate=24000,
        )

    monkeypatch.setattr(p.speech, "handle_audio", fake_handle_audio)
    monkeypatch.setattr(p, "configure_speech", lambda **kwargs: None)

    tone = (np.sin(np.linspace(0, 40, 16000)) * 0.25).astype(np.float32)
    wav = float_to_wav_bytes(tone, 16000)
    resp = client.post(
        "/api/radio/audio",
        files={"audio": ("ptt.wav", wav, "audio/wav")},
        data={"freq_mhz": "249.5"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "ready to copy" in body["reply"].lower()
    assert body["transcript"].startswith("Pointer")
    assert body["audio_wav_b64"]

    empty = client.post(
        "/api/radio/audio",
        files={"audio": ("ptt.wav", b"", "audio/wav")},
        data={"freq_mhz": "249.5"},
    )
    assert empty.status_code == 400
