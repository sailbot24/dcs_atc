from __future__ import annotations

import time
from dataclasses import dataclass


@dataclass
class LatencyStats:
    asr_ms: float = 0.0
    nlu_ms: float = 0.0
    engine_ms: float = 0.0
    tts_ttfb_ms: float = 0.0
    total_ms: float = 0.0

    def as_dict(self) -> dict[str, float]:
        return {
            "asr_ms": self.asr_ms,
            "nlu_ms": self.nlu_ms,
            "engine_ms": self.engine_ms,
            "tts_ttfb_ms": self.tts_ttfb_ms,
            "total_ms": self.total_ms,
        }


class Timer:
    def __init__(self) -> None:
        self.t0 = time.perf_counter()

    def ms(self) -> float:
        return (time.perf_counter() - self.t0) * 1000.0