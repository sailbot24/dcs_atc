from __future__ import annotations

import queue
import threading
from typing import Callable, Iterator

import numpy as np

from speech.metrics import Timer


AudioChunkHandler = Callable[[np.ndarray, int], None]


class LocalTTS:
    """
    Streaming TTS. Prefers Pocket TTS when installed; falls back to silent/template.
    """

    def __init__(self, voice: str = "default", prefer_pocket: bool = True) -> None:
        self.voice = voice
        self.prefer_pocket = prefer_pocket
        self._backend: AnyBackend | None = None
        self.sample_rate = 24000

    def warm(self) -> None:
        self._ensure()

    def _ensure(self) -> None:
        if self._backend is not None:
            return
        if self.prefer_pocket:
            try:
                self._backend = PocketBackend(self.voice)
                self.sample_rate = self._backend.sample_rate
                return
            except Exception:
                pass
        self._backend = SilentBackend()
        self.sample_rate = self._backend.sample_rate

    def speak_stream(self, text: str) -> tuple[Iterator[np.ndarray], float]:
        self._ensure()
        assert self._backend is not None
        return self._backend.speak_stream(text)

    def speak(self, text: str) -> tuple[np.ndarray, float]:
        stream, ttfb = self.speak_stream(text)
        chunks = list(stream)
        audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
        return audio, ttfb


class AnyBackend:
    sample_rate: int

    def speak_stream(self, text: str) -> tuple[Iterator[np.ndarray], float]:
        raise NotImplementedError


class SilentBackend(AnyBackend):
    sample_rate = 24000

    def speak_stream(self, text: str) -> tuple[Iterator[np.ndarray], float]:
        t = Timer()
        ttfb = t.ms()

        def gen() -> Iterator[np.ndarray]:
            yield np.zeros(int(self.sample_rate * 0.05), dtype=np.float32)

        return gen(), ttfb


class PocketBackend(AnyBackend):
    """Pocket TTS ≥4.x (Kyutai) — TTSModel.load_model + generate_audio_stream."""

    def __init__(self, voice: str) -> None:
        from pocket_tts import TTSModel
        from pocket_tts.default_parameters import (
            DEFAULT_LANGUAGE,
            get_default_voice_for_language,
        )

        self._model = TTSModel.load_model()
        self.sample_rate = int(self._model.sample_rate)
        voice_id = voice if voice and voice != "default" else get_default_voice_for_language(DEFAULT_LANGUAGE)
        self.voice = str(voice_id)
        self._state = self._model.get_state_for_audio_prompt(self.voice)

    def speak_stream(self, text: str) -> tuple[Iterator[np.ndarray], float]:
        t = Timer()
        q: queue.Queue[np.ndarray | None] = queue.Queue()
        ttfb_box = {"ms": None}
        spoken = (text or "").strip() or " "

        def worker() -> None:
            try:
                # Rough token budget from text length; pocket-tts defaults max_tokens=50.
                max_tokens = max(50, min(400, int(len(spoken.split()) * 8) + 40))
                first = True
                for chunk in self._model.generate_audio_stream(
                    self._state,
                    spoken,
                    max_tokens=max_tokens,
                    copy_state=True,
                ):
                    arr = np.asarray(chunk.detach().cpu().numpy(), dtype=np.float32).reshape(-1)
                    if first:
                        ttfb_box["ms"] = t.ms()
                        first = False
                    if arr.size:
                        q.put(arr)
                if first:
                    ttfb_box["ms"] = t.ms()
                    q.put(np.zeros(int(self.sample_rate * 0.05), dtype=np.float32))
            except Exception:
                if ttfb_box["ms"] is None:
                    ttfb_box["ms"] = t.ms()
                q.put(np.zeros(int(self.sample_rate * 0.05), dtype=np.float32))
            finally:
                q.put(None)

        threading.Thread(target=worker, daemon=True).start()

        first = q.get()
        ttfb = ttfb_box["ms"] if ttfb_box["ms"] is not None else t.ms()

        def gen2() -> Iterator[np.ndarray]:
            if first is not None:
                yield first
            while True:
                item = q.get()
                if item is None:
                    break
                yield item

        return gen2(), float(ttfb)
