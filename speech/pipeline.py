from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

import numpy as np

from radio.contracts import Intent, RadioMessage
from radio.discipline import RadioDiscipline
from radio.facts import RadioFacts
from radio.router import RadioRouter
from speech.asr import ASREngine, LocalASR, trim_silence
from speech.metrics import LatencyStats, Timer
from speech.nlu import IntentParser
from speech.tts import LocalTTS
from speech.voice_render import VoiceRenderer, build_voice_renderer
from world.state import WorldState

log = logging.getLogger("dcs_atc.speech")


PlayFn = Callable[[np.ndarray, int], None]


@dataclass
class SpeechResult:
    transcript: str
    intent: Intent
    message: RadioMessage
    latency: LatencyStats
    audio: np.ndarray | None = None
    sample_rate: int = 24000


class SpeechPipeline:
    """PTT audio → ASR → NLU → router/engine → voice render → TTS."""

    def __init__(
        self,
        router: RadioRouter,
        world: WorldState,
        asr: ASREngine | None = None,
        tts: LocalTTS | None = None,
        nlu: IntentParser | None = None,
        play: PlayFn | None = None,
        voice: VoiceRenderer | None = None,
        discipline: RadioDiscipline | None = None,
    ) -> None:
        self.router = router
        self.world = world
        self.discipline = discipline or RadioDiscipline.from_env()
        self.asr = asr or LocalASR(enabled=False)
        self.tts = tts or LocalTTS(prefer_pocket=False)
        self.nlu = nlu or IntentParser(discipline=self.discipline)
        self.voice = voice or build_voice_renderer()
        self.play = play
        self.last_latency = LatencyStats()

    def warm(self) -> None:
        self.asr.warm()
        self.tts.warm()

    def _render(self, message: RadioMessage) -> RadioMessage:
        if message.facts:
            try:
                facts = RadioFacts.model_validate(message.facts)
                before = message.text
                message.text = self.voice.render(facts)
                if message.text != before:
                    log.debug(
                        "voice render template=%s style=%s → %r",
                        facts.template_key,
                        facts.style,
                        (message.text or "")[:200],
                    )
            except Exception:
                log.exception("voice render failed; keeping fallback text")
        return message

    def handle_text(self, text: str, freq_mhz: float | None = None) -> SpeechResult:
        total = Timer()
        intent, nlu_ms = self.nlu.parse(text, default_callsign=self.router.pilot_callsign)
        eng = Timer()
        message = self._render(self.router.route(intent, self.world, freq_mhz=freq_mhz))
        engine_ms = eng.ms()
        audio, ttfb = self.tts.speak(message.text)
        if self.play is not None and audio is not None and len(audio):
            self.play(audio, self.tts.sample_rate)
        latency = LatencyStats(
            asr_ms=0.0,
            nlu_ms=nlu_ms,
            engine_ms=engine_ms,
            tts_ttfb_ms=ttfb,
            total_ms=total.ms(),
        )
        self.last_latency = latency
        return SpeechResult(
            transcript=text,
            intent=intent,
            message=message,
            latency=latency,
            audio=audio,
            sample_rate=self.tts.sample_rate,
        )

    def handle_audio(
        self,
        audio: np.ndarray,
        sample_rate: int = 16000,
        freq_mhz: float | None = None,
    ) -> SpeechResult:
        total = Timer()
        trimmed = trim_silence(audio)
        transcript, asr_ms = self.asr.transcribe(trimmed, sample_rate=sample_rate)
        intent, nlu_ms = self.nlu.parse(transcript, default_callsign=self.router.pilot_callsign)
        eng = Timer()
        message = self._render(self.router.route(intent, self.world, freq_mhz=freq_mhz))
        engine_ms = eng.ms()

        stream, ttfb = self.tts.speak_stream(message.text)
        chunks: list[np.ndarray] = []
        for chunk in stream:
            chunks.append(chunk)
            if self.play is not None:
                self.play(chunk, self.tts.sample_rate)
        audio_out = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
        latency = LatencyStats(
            asr_ms=asr_ms,
            nlu_ms=nlu_ms,
            engine_ms=engine_ms,
            tts_ttfb_ms=ttfb,
            total_ms=total.ms(),
        )
        self.last_latency = latency
        return SpeechResult(
            transcript=transcript,
            intent=intent,
            message=message,
            latency=latency,
            audio=audio_out,
            sample_rate=self.tts.sample_rate,
        )