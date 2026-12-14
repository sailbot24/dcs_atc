"""ASR engine selection: faster-whisper default + optional Moonshine Tiny."""

from __future__ import annotations

import numpy as np
import pytest

from speech.asr import (
    ASR_FASTER_WHISPER,
    ASR_MOONSHINE_TINY,
    DEFAULT_ASR_ENGINE,
    LocalASR,
    MoonshineASR,
    asr_backend_label,
    build_asr,
    normalize_asr_engine,
    trim_silence,
)


def test_default_engine_is_faster_whisper() -> None:
    assert DEFAULT_ASR_ENGINE == ASR_FASTER_WHISPER
    asr = build_asr(enabled=False)
    assert isinstance(asr, LocalASR)
    assert asr.engine == ASR_FASTER_WHISPER
    assert asr.enabled is False


def test_normalize_asr_engine_aliases() -> None:
    assert normalize_asr_engine(None) == ASR_FASTER_WHISPER
    assert normalize_asr_engine("moonshine") == ASR_MOONSHINE_TINY
    assert normalize_asr_engine("Moonshine_Tiny") == ASR_MOONSHINE_TINY
    with pytest.raises(ValueError):
        normalize_asr_engine("parakeet")


def test_backend_label() -> None:
    assert asr_backend_label(ASR_FASTER_WHISPER, enabled=False) == "off"
    assert "faster-whisper" in asr_backend_label(ASR_FASTER_WHISPER, enabled=True)
    assert "moonshine" in asr_backend_label(ASR_MOONSHINE_TINY, enabled=True)


def test_disabled_transcribe_is_fast_empty() -> None:
    asr = build_asr(engine=ASR_MOONSHINE_TINY, enabled=False)
    audio = np.zeros(16000, dtype=np.float32)
    text, ms = asr.transcribe(audio, sample_rate=16000)
    assert text == ""
    assert ms >= 0.0


def test_trim_silence() -> None:
    silent = np.zeros(1000, dtype=np.float32)
    assert len(trim_silence(silent)) == 0
    speech = np.zeros(1000, dtype=np.float32)
    speech[200:400] = 0.5
    trimmed = trim_silence(speech)
    assert len(trimmed) == 200


class _FakeMoonshineModel:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs


def test_moonshine_resident_model_not_string(monkeypatch: pytest.MonkeyPatch) -> None:
    """Passing the model object (not name string) keeps weights resident."""
    calls: list[tuple] = []

    class FakeMod:
        MoonshineOnnxModel = _FakeMoonshineModel

        @staticmethod
        def transcribe(audio, model="moonshine/base"):
            calls.append((audio, model))
            return ["tower viper one one holding short runway two seven"]

    monkeypatch.setitem(__import__("sys").modules, "moonshine_onnx", FakeMod)

    asr = MoonshineASR(enabled=True)
    pcm = (np.random.randn(8000).astype(np.float32) * 0.1)
    text1, _ = asr.transcribe(pcm, sample_rate=16000)
    text2, _ = asr.transcribe(pcm, sample_rate=16000)
    assert "tower" in text1.lower()
    assert text2 == text1
    assert len(calls) == 2
    assert calls[0][1] is asr._model
    assert calls[1][1] is asr._model
    assert not isinstance(calls[0][1], str)


def test_moonshine_resamples_to_16k(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[np.ndarray] = []

    class FakeMod:
        MoonshineOnnxModel = _FakeMoonshineModel

        @staticmethod
        def transcribe(audio, model="moonshine/base"):
            captured.append(np.asarray(audio))
            return "ok"

    monkeypatch.setitem(__import__("sys").modules, "moonshine_onnx", FakeMod)
    asr = MoonshineASR(enabled=True)
    # 0.5 s at 8 kHz → 4000 samples → should become 8000 at 16 kHz
    pcm = np.ones(4000, dtype=np.float32) * 0.2
    text, _ = asr.transcribe(pcm, sample_rate=8000)
    assert text == "ok"
    assert len(captured) == 1
    assert len(captured[0]) == 8000


def test_platform_keeps_default_engine() -> None:
    from app.platform import Platform

    p = Platform(enable_asr=False)
    assert p.asr_engine == ASR_FASTER_WHISPER
    assert isinstance(p.speech.asr, LocalASR)
    p.configure_speech(asr_engine=ASR_MOONSHINE_TINY, enable_asr=False)
    assert p.asr_engine == ASR_MOONSHINE_TINY
    assert isinstance(p.speech.asr, MoonshineASR)


def test_configure_api_asr_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from app.control import SESSION
    from app.web_server import app

    # Avoid bridge filesystem work in unit tests when platform rebuilds.
    monkeypatch.setattr(SESSION, "_ensure_bridge", lambda: {"bridge_ok": True, "bridge_version": "test"})

    client = TestClient(app)
    st = client.get("/api/state").json()
    assert st["voice"]["asr_engine"] == ASR_FASTER_WHISPER
    assert st["voice"]["asr_enabled"] is False

    cfg = client.post(
        "/api/configure",
        json={"asr_engine": "moonshine-tiny", "asr_enabled": False, "tts_enabled": False},
    )
    assert cfg.status_code == 200
    body = cfg.json()
    assert body["voice"]["asr_engine"] == ASR_MOONSHINE_TINY
    assert body["voice"]["asr_backend"] == "off"  # ASR still disarmed
    assert SESSION.asr_engine == ASR_MOONSHINE_TINY
    assert isinstance(SESSION.platform.speech.asr, MoonshineASR)

    armed = client.post(
        "/api/configure",
        json={"asr_engine": "moonshine-tiny", "asr_enabled": True, "tts_enabled": False},
    )
    assert armed.status_code == 200
    assert "moonshine" in armed.json()["voice"]["asr_backend"]

    # Restore default so other web tests stay isolated if order varies.
    client.post(
        "/api/configure",
        json={"asr_engine": "faster-whisper", "asr_enabled": False, "tts_enabled": False},
    )
