from __future__ import annotations

from typing import Any

import numpy as np

from speech.metrics import Timer


class LocalASR:
    """faster-whisper local ASR with lazy model load."""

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
        if audio is None or len(audio) == 0:
            return "", t.ms()
        self._ensure_model()
        # Ensure float32 mono
        if audio.dtype != np.float32:
            audio = audio.astype(np.float32)
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        segments, _info = self._model.transcribe(
            audio,
            language="en",
            beam_size=1,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        text = " ".join(seg.text.strip() for seg in segments).strip()
        return text, t.ms()


def trim_silence(audio: np.ndarray, threshold: float = 0.01) -> np.ndarray:
    if audio is None or len(audio) == 0:
        return audio
    abs_a = np.abs(audio)
    mask = abs_a > threshold
    if not np.any(mask):
        return audio[:0]
    idx = np.where(mask)[0]
    return audio[idx[0] : idx[-1] + 1]