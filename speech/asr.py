from __future__ import annotations

from typing import Any, Protocol

import numpy as np

from speech.audio_io import resample_mono
from speech.metrics import Timer

# Selectable ASR backends. Default stays faster-whisper base.en.
ASR_FASTER_WHISPER = "faster-whisper"
ASR_MOONSHINE_TINY = "moonshine-tiny"
DEFAULT_ASR_ENGINE = ASR_FASTER_WHISPER
ASR_ENGINES = (ASR_FASTER_WHISPER, ASR_MOONSHINE_TINY)

_ASR_LABELS = {
    ASR_FASTER_WHISPER: "faster-whisper base.en int8 (local)",
    ASR_MOONSHINE_TINY: "moonshine/tiny onnx (local)",
}


def normalize_asr_engine(engine: str | None) -> str:
    raw = (engine or DEFAULT_ASR_ENGINE).strip().lower().replace("_", "-")
    aliases = {
        "whisper": ASR_FASTER_WHISPER,
        "fasterwhisper": ASR_FASTER_WHISPER,
        "faster-whisper": ASR_FASTER_WHISPER,
        "moonshine": ASR_MOONSHINE_TINY,
        "moonshine-tiny": ASR_MOONSHINE_TINY,
        "moonshine/tiny": ASR_MOONSHINE_TINY,
    }
    key = aliases.get(raw, raw)
    if key not in ASR_ENGINES:
        raise ValueError(f"unknown ASR engine {engine!r}; expected one of {list(ASR_ENGINES)}")
    return key


def asr_backend_label(engine: str | None, *, enabled: bool) -> str:
    if not enabled:
        return "off"
    try:
        key = normalize_asr_engine(engine)
    except ValueError:
        return f"unknown ({engine})"
    return _ASR_LABELS.get(key, key)


class ASREngine(Protocol):
    """Local end-of-PTT ASR: lazy load, warm once, stay resident."""

    enabled: bool
    engine: str

    def warm(self) -> None: ...

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> tuple[str, float]: ...


def _prep_mono_f32(audio: np.ndarray) -> np.ndarray:
    if audio is None or len(audio) == 0:
        return np.zeros(0, dtype=np.float32)
    out = audio.astype(np.float32, copy=False) if audio.dtype != np.float32 else audio
    if out.ndim > 1:
        out = out.mean(axis=1).astype(np.float32)
    return out


class LocalASR:
    """faster-whisper local ASR with lazy model load (default engine)."""

    engine = ASR_FASTER_WHISPER

    def __init__(
        self,
        model_size: str = "base.en",
        device: str = "cpu",
        compute_type: str = "int8",
        enabled: bool = True,
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.enabled = enabled
        self._model: Any = None

    def warm(self) -> None:
        if not self.enabled:
            return
        self._ensure_model()

    def _ensure_model(self) -> None:
        if self._model is not None:
            return
        from faster_whisper import WhisperModel

        self._model = WhisperModel(
            self.model_size,
            device=self.device,
            compute_type=self.compute_type,
        )

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> tuple[str, float]:
        """Return (transcript, asr_ms)."""
        t = Timer()
        if not self.enabled:
            return "", t.ms()
        audio = _prep_mono_f32(audio)
        if len(audio) == 0:
            return "", t.ms()
        if sample_rate != 16000:
            audio = resample_mono(audio, sample_rate, 16000)
        self._ensure_model()
        segments, _info = self._model.transcribe(
            audio,
            language="en",
            beam_size=1,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        text = " ".join(seg.text.strip() for seg in segments).strip()
        return text, t.ms()


class MoonshineASR:
    """Moonshine Tiny ONNX ASR — optional extra ``moonshine`` (useful-moonshine-onnx).

    Keep the ``MoonshineOnnxModel`` resident: passing a model-name string to
    ``moonshine_onnx.transcribe`` reloads weights on every call.
    """

    engine = ASR_MOONSHINE_TINY

    def __init__(
        self,
        model_name: str = "moonshine/tiny",
        enabled: bool = True,
    ) -> None:
        self.model_name = model_name
        self.enabled = enabled
        self._model: Any = None

    def warm(self) -> None:
        if not self.enabled:
            return
        self._ensure_model()

    def _ensure_model(self) -> None:
        if self._model is not None:
            return
        try:
            import moonshine_onnx
        except ImportError as exc:  # pragma: no cover - exercised via tests with monkeypatch
            raise RuntimeError(
                "Moonshine ASR requires optional extra: uv sync --extra moonshine "
                "(package useful-moonshine-onnx)"
            ) from exc
        self._model = moonshine_onnx.MoonshineOnnxModel(model_name=self.model_name)
        self._moonshine = moonshine_onnx

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> tuple[str, float]:
        """Return (transcript, asr_ms)."""
        t = Timer()
        if not self.enabled:
            return "", t.ms()
        audio = _prep_mono_f32(audio)
        if len(audio) == 0:
            return "", t.ms()
        if sample_rate != 16000:
            audio = resample_mono(audio, sample_rate, 16000)
        self._ensure_model()
        # Pass the resident model object — never the name string.
        out = self._moonshine.transcribe(audio, self._model)
        if isinstance(out, (list, tuple)):
            text = str(out[0]).strip() if out else ""
        else:
            text = str(out or "").strip()
        return text, t.ms()


def build_asr(
    *,
    engine: str | None = None,
    enabled: bool = True,
    model_size: str = "base.en",
    device: str = "cpu",
    compute_type: str = "int8",
) -> LocalASR | MoonshineASR:
    """Construct the selected local ASR engine (default: faster-whisper)."""
    key = normalize_asr_engine(engine)
    if key == ASR_MOONSHINE_TINY:
        return MoonshineASR(enabled=enabled)
    return LocalASR(
        model_size=model_size,
        device=device,
        compute_type=compute_type,
        enabled=enabled,
    )


def trim_silence(audio: np.ndarray, threshold: float = 0.01) -> np.ndarray:
    if audio is None or len(audio) == 0:
        return audio
    abs_a = np.abs(audio)
    mask = abs_a > threshold
    if not np.any(mask):
        return audio[:0]
    idx = np.where(mask)[0]
    return audio[idx[0] : idx[-1] + 1]
