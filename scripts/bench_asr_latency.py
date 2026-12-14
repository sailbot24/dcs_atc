#!/usr/bin/env python3
"""CPU ASR latency / numeric-token WER bench for short ATC PTT phrases.

Does not change app behavior. Synthesizes fixtures with Pocket TTS when no
real recordings are present (stated in the report).

Usage (from repo root):
  uv run --with useful-moonshine-onnx python scripts/bench_asr_latency.py
  # optional Parakeet (large download):
  uv run --with useful-moonshine-onnx --with sherpa-onnx \\
    python scripts/bench_asr_latency.py --parakeet-dir /path/to/parakeet-int8
"""

from __future__ import annotations

import argparse
import json
import re
import time
import wave
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

PHRASES: list[dict[str, str]] = [
    {
        "id": "taxi_31",
        "text": "Ground, Enfield 1-1, ready to taxi, runway 3-1",
        "numeric": "1 1 3 1",
    },
    {
        "id": "tower_27",
        "text": "Tower, Viper 1-1, holding short runway 2-7",
        "numeric": "1 1 2 7",
    },
    {
        "id": "freq_2515",
        "text": "Batumi Approach, Colt 1-1, check in, two five one decimal five",
        "numeric": "1 1 2 5 1 5",
    },
    {
        "id": "depart_09",
        "text": "Tower, Hawk 2-1, ready for departure runway 0-9",
        "numeric": "2 1 0 9",
    },
    {
        "id": "overlord",
        "text": "Overlord, Devil 1-1, checking in as fragged",
        "numeric": "1 1",
    },
    {
        "id": "land_22",
        "text": "Tower, Enfield 1-1, inbound for landing runway 2-2",
        "numeric": "1 1 2 2",
    },
    {
        "id": "ifr_clear",
        "text": "Clearance, Viper 1-1, request IFR to Batumi",
        "numeric": "1 1",
    },
    {
        "id": "freq_2495",
        "text": "Pointer, Colt 1-1, on two four nine decimal five",
        "numeric": "1 1 2 4 9 5",
    },
]

_WORD_DIGIT = {
    "zero": "0",
    "oh": "0",
    "o": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "niner": "9",
}


def _resample_mono(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr:
        return audio.astype(np.float32)
    if audio.size == 0:
        return audio.astype(np.float32)
    duration = audio.size / float(src_sr)
    n = max(1, int(round(duration * dst_sr)))
    x_old = np.linspace(0.0, 1.0, num=audio.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n, endpoint=False)
    return np.interp(x_new, x_old, audio.astype(np.float32)).astype(np.float32)


def _write_wav(path: Path, audio: np.ndarray, sample_rate: int) -> None:
    pcm = np.clip(audio, -1.0, 1.0)
    pcm16 = (pcm * 32767.0).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        n = wf.getnframes()
        raw = wf.readframes(n)
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
    if sw == 2:
        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    else:
        raise ValueError(f"unsupported sample width {sw} in {path}")
    if ch > 1:
        pcm = pcm.reshape(-1, ch).mean(axis=1)
    return pcm, int(sr)


def synthesize_fixtures(out_dir: Path) -> list[dict]:
    """Generate ATC WAVs with Pocket TTS. No real mic recordings used."""
    from pocket_tts import TTSModel
    from pocket_tts.default_parameters import (
        DEFAULT_LANGUAGE,
        get_default_voice_for_language,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    print("Loading Pocket TTS to synthesize fixtures (not real recordings)...")
    model = TTSModel.load_model()
    voice = get_default_voice_for_language(DEFAULT_LANGUAGE)
    state = model.get_state_for_audio_prompt(voice)
    fixtures: list[dict] = []
    for item in PHRASES:
        wav_path = out_dir / f"{item['id']}.wav"
        if not wav_path.exists():
            chunks = []
            # Speak with hyphens expanded for TTS clarity.
            spoken = item["text"].replace("-", " ")
            max_tokens = max(80, min(400, int(len(spoken.split()) * 10) + 60))
            for chunk in model.generate_audio_stream(
                state, spoken, max_tokens=max_tokens, copy_state=True
            ):
                chunks.append(chunk.detach().cpu().numpy().reshape(-1))
            audio = np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(0, np.float32)
            audio_16k = _resample_mono(audio, int(model.sample_rate), 16000)
            _write_wav(wav_path, audio_16k, 16000)
            print(f"  wrote {wav_path.name} ({len(audio_16k)/16000:.2f}s)")
        else:
            print(f"  reuse {wav_path.name}")
        pcm, sr = _read_wav(wav_path)
        fixtures.append(
            {
                **item,
                "path": str(wav_path),
                "duration_s": float(len(pcm) / sr),
                "audio": pcm.astype(np.float32),
                "sample_rate": sr,
            }
        )
    return fixtures


def extract_digits(text: str) -> list[str]:
    """Normalize spoken/written digits for runway/freq/callsign scoring."""
    lower = (text or "").lower()
    lower = lower.replace("-", " ").replace(".", " ")
    toks = re.findall(r"[a-z0-9]+", lower)
    out: list[str] = []
    for tok in toks:
        if tok.isdigit():
            out.extend(list(tok))
        elif tok in _WORD_DIGIT:
            out.append(_WORD_DIGIT[tok])
        else:
            # glued forms like "devil11" / "colt11"
            digits = re.findall(r"\d", tok)
            if digits:
                out.extend(digits)
            else:
                for part in re.findall(r"[a-z]+", tok):
                    if part in _WORD_DIGIT:
                        out.append(_WORD_DIGIT[part])
    return out


def digit_wer(ref_digits: str, hyp_text: str) -> tuple[float, list[str], list[str]]:
    ref = ref_digits.split()
    hyp = extract_digits(hyp_text)
    # Classic word error rate on digit tokens (Levenshtein).
    n = len(ref)
    m = len(hyp)
    if n == 0:
        return (0.0 if m == 0 else 1.0), ref, hyp
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        dp[i][0] = i
    for j in range(m + 1):
        dp[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost = 0 if ref[i - 1] == hyp[j - 1] else 1
            dp[i][j] = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost)
    return dp[n][m] / n, ref, hyp


@dataclass
class ClipResult:
    engine: str
    clip_id: str
    duration_s: float
    decode_ms: float
    transcript: str
    digit_wer: float
    ref_digits: str
    hyp_digits: str


def bench_faster_whisper(
    model_size: str, fixtures: list[dict], repeats: int
) -> tuple[float, list[ClipResult]]:
    from faster_whisper import WhisperModel

    label = f"faster-whisper {model_size} int8 cpu"
    t0 = time.perf_counter()
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    load_ms = (time.perf_counter() - t0) * 1000.0
    # Warm
    warm = fixtures[0]["audio"]
    list(model.transcribe(warm, language="en", beam_size=1, vad_filter=True, condition_on_previous_text=False)[0])
    results: list[ClipResult] = []
    for fix in fixtures:
        times: list[float] = []
        text = ""
        for _ in range(repeats):
            t1 = time.perf_counter()
            segments, _info = model.transcribe(
                fix["audio"],
                language="en",
                beam_size=1,
                vad_filter=True,
                condition_on_previous_text=False,
            )
            text = " ".join(seg.text.strip() for seg in segments).strip()
            times.append((time.perf_counter() - t1) * 1000.0)
        wer, ref, hyp = digit_wer(fix["numeric"], text)
        results.append(
            ClipResult(
                engine=label,
                clip_id=fix["id"],
                duration_s=fix["duration_s"],
                decode_ms=float(np.median(times)),
                transcript=text,
                digit_wer=wer,
                ref_digits=" ".join(ref),
                hyp_digits=" ".join(hyp),
            )
        )
    return load_ms, results


def bench_moonshine(fixtures: list[dict], repeats: int) -> tuple[float, list[ClipResult]]:
    import moonshine_onnx

    label = "moonshine/tiny onnx cpu"
    # Keep the ONNX model resident — passing a string to transcribe() reloads every call.
    t0 = time.perf_counter()
    model = moonshine_onnx.MoonshineOnnxModel(model_name="moonshine/tiny")
    load_ms = (time.perf_counter() - t0) * 1000.0

    def decode(audio: np.ndarray) -> str:
        # In-memory float32 mono @ 16 kHz; avoid per-call path/librosa reload cost.
        out = moonshine_onnx.transcribe(audio.astype(np.float32), model)
        if isinstance(out, (list, tuple)):
            return str(out[0]) if out else ""
        return str(out)

    decode(fixtures[0]["audio"])  # warm
    results: list[ClipResult] = []
    for fix in fixtures:
        times: list[float] = []
        text = ""
        for _ in range(repeats):
            t1 = time.perf_counter()
            text = decode(fix["audio"])
            times.append((time.perf_counter() - t1) * 1000.0)
        wer, ref, hyp = digit_wer(fix["numeric"], text)
        results.append(
            ClipResult(
                engine=label,
                clip_id=fix["id"],
                duration_s=fix["duration_s"],
                decode_ms=float(np.median(times)),
                transcript=text,
                digit_wer=wer,
                ref_digits=" ".join(ref),
                hyp_digits=" ".join(hyp),
            )
        )
    return load_ms, results


def bench_parakeet(
    model_dir: Path, fixtures: list[dict], repeats: int
) -> tuple[float, list[ClipResult]]:
    import sherpa_onnx

    label = "parakeet-tdt-0.6b-v3 int8 sherpa-onnx cpu"
    enc = model_dir / "encoder.int8.onnx"
    dec = model_dir / "decoder.int8.onnx"
    join = model_dir / "joiner.int8.onnx"
    tokens = model_dir / "tokens.txt"
    for p in (enc, dec, join, tokens):
        if not p.exists():
            raise FileNotFoundError(p)
    t0 = time.perf_counter()
    recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(enc),
        decoder=str(dec),
        joiner=str(join),
        tokens=str(tokens),
        model_type="nemo_transducer",
        num_threads=4,
    )
    load_ms = (time.perf_counter() - t0) * 1000.0

    def decode(audio: np.ndarray) -> str:
        stream = recognizer.create_stream()
        stream.accept_waveform(16000, audio)
        recognizer.decode_stream(stream)
        return (stream.result.text or "").strip()

    decode(fixtures[0]["audio"])  # warm
    results: list[ClipResult] = []
    for fix in fixtures:
        times: list[float] = []
        text = ""
        for _ in range(repeats):
            t1 = time.perf_counter()
            text = decode(fix["audio"])
            times.append((time.perf_counter() - t1) * 1000.0)
        wer, ref, hyp = digit_wer(fix["numeric"], text)
        results.append(
            ClipResult(
                engine=label,
                clip_id=fix["id"],
                duration_s=fix["duration_s"],
                decode_ms=float(np.median(times)),
                transcript=text,
                digit_wer=wer,
                ref_digits=" ".join(ref),
                hyp_digits=" ".join(hyp),
            )
        )
    return load_ms, results


def summarize(engine: str, load_ms: float, clips: list[ClipResult], baseline_med: float | None) -> dict:
    decode = [c.decode_ms for c in clips]
    wers = [c.digit_wer for c in clips]
    med = float(np.median(decode))
    mean = float(np.mean(decode))
    rtf = [c.decode_ms / 1000.0 / max(c.duration_s, 1e-6) for c in clips]
    return {
        "engine": engine,
        "load_ms": round(load_ms, 1),
        "decode_ms_median": round(med, 1),
        "decode_ms_mean": round(mean, 1),
        "decode_ms_p90": round(float(np.percentile(decode, 90)), 1),
        "rtf_median": round(float(np.median(rtf)), 3),
        "digit_wer_mean": round(float(np.mean(wers)), 3),
        "digit_wer_median": round(float(np.median(wers)), 3),
        "vs_base_en_ratio": None if baseline_med is None else round(med / baseline_med, 3),
        "clips": [asdict(c) for c in clips],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--fixture-dir",
        type=Path,
        default=Path("data/samples/asr_bench"),
        help="Directory for synthesized 16 kHz WAV fixtures",
    )
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--parakeet-dir", type=Path, default=None)
    ap.add_argument("--skip-moonshine", action="store_true")
    ap.add_argument(
        "--out",
        type=Path,
        default=Path("data/samples/asr_bench/results.json"),
    )
    args = ap.parse_args()

    fixtures = synthesize_fixtures(args.fixture_dir)
    print(f"\nCPU bench on {len(fixtures)} synthesized ATC clips, repeats={args.repeats}")
    print("Host is a cloud VM (not a gaming PC); prefer ratios vs base.en.\n")

    summaries: list[dict] = []
    all_clip_rows: list[ClipResult] = []

    load_base, clips_base = bench_faster_whisper("base.en", fixtures, args.repeats)
    base_med = float(np.median([c.decode_ms for c in clips_base]))
    summaries.append(summarize(clips_base[0].engine, load_base, clips_base, baseline_med=base_med))
    all_clip_rows.extend(clips_base)
    print(f"base.en load={load_base:.0f}ms median_decode={base_med:.0f}ms")

    load_tiny, clips_tiny = bench_faster_whisper("tiny.en", fixtures, args.repeats)
    summaries.append(summarize(clips_tiny[0].engine, load_tiny, clips_tiny, baseline_med=base_med))
    all_clip_rows.extend(clips_tiny)
    tiny_med = float(np.median([c.decode_ms for c in clips_tiny]))
    print(f"tiny.en load={load_tiny:.0f}ms median_decode={tiny_med:.0f}ms ratio={tiny_med/base_med:.2f}x")

    if not args.skip_moonshine:
        try:
            load_m, clips_m = bench_moonshine(fixtures, args.repeats)
            summaries.append(summarize(clips_m[0].engine, load_m, clips_m, baseline_med=base_med))
            all_clip_rows.extend(clips_m)
            m_med = float(np.median([c.decode_ms for c in clips_m]))
            print(f"moonshine tiny load={load_m:.0f}ms median_decode={m_med:.0f}ms ratio={m_med/base_med:.2f}x")
        except Exception as exc:  # noqa: BLE001 — bench continues
            print(f"Moonshine skipped/failed: {exc}")

    if args.parakeet_dir is not None:
        try:
            load_p, clips_p = bench_parakeet(args.parakeet_dir, fixtures, args.repeats)
            summaries.append(summarize(clips_p[0].engine, load_p, clips_p, baseline_med=base_med))
            all_clip_rows.extend(clips_p)
            p_med = float(np.median([c.decode_ms for c in clips_p]))
            print(f"parakeet load={load_p:.0f}ms median_decode={p_med:.0f}ms ratio={p_med/base_med:.2f}x")
        except Exception as exc:  # noqa: BLE001
            print(f"Parakeet skipped/failed: {exc}")

    payload = {
        "note": "Audio synthesized with Pocket TTS (not real pilot recordings). VM CPU, not a gaming PC.",
        "phrases": [{"id": p["id"], "text": p["text"], "numeric": p["numeric"]} for p in PHRASES],
        "repeats": args.repeats,
        "engines": summaries,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2))
    print(f"\nWrote {args.out}")

    print("\n=== Summary ===")
    print(f"{'engine':<45} {'load_ms':>8} {'dec_med':>8} {'ratio':>7} {'digitWER':>8} {'RTF':>7}")
    for s in summaries:
        ratio = s["vs_base_en_ratio"] if s["vs_base_en_ratio"] is not None else 1.0
        print(
            f"{s['engine']:<45} {s['load_ms']:8.0f} {s['decode_ms_median']:8.0f} "
            f"{ratio:7.2f} {s['digit_wer_mean']:8.3f} {s['rtf_median']:7.3f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
