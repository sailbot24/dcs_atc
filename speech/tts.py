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
    def __init__(self, voice: str) -> None:
        # Import may fail if pocket-tts not installed — caller handles.
        import pocket_tts  # type: ignore

        self._mod = pocket_tts
        self.voice = voice
        self.sample_rate = getattr(pocket_tts, "SAMPLE_RATE", 24000)
        # Best-effort warm API variants
        if hasattr(pocket_tts, "load"):
            pocket_tts.load()

    def speak_stream(self, text: str) -> tuple[Iterator[np.ndarray], float]:
        t = Timer()
        q: queue.Queue[np.ndarray | None] = queue.Queue()
        ttfb_box = {"ms": None}

        def worker() -> None:
            try:
                if hasattr(self._mod, "stream"):
                    first = True
                    for chunk in self._mod.stream(text, voice=self.voice):
                        arr = np.asarray(chunk, dtype=np.float32)
                        if first:
                            ttfb_box["ms"] = t.ms()
                            first = False
                        q.put(arr)
                elif hasattr(self._mod, "generate"):
                    audio = self._mod.generate(text, voice=self.voice)
                    ttfb_box["ms"] = t.ms()
                    q.put(np.asarray(audio, dtype=np.float32))
                else:
                    ttfb_box["ms"] = t.ms()
                    q.put(np.zeros(int(self.sample_rate * 0.05), dtype=np.float32))
            except Exception:
                if ttfb_box["ms"] is None:
                    ttfb_box["ms"] = t.ms()
                q.put(np.zeros(int(self.sample_rate * 0.05), dtype=np.float32))
            finally:
                q.put(None)

        threading.Thread(target=worker, daemon=True).start()

        def gen() -> Iterator[np.ndarray]:
            while True:
                item = q.get()
                if item is None:
                    break
                yield item

        # Wait briefly for first chunk to set TTFB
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