# DCS AI ATC / Radio Platform

Fly Solo–first local AI radio for DCS World: ATC (VFR→IFR), flight planning, AWACS, and JTAC.

**Design rules**
- Procedure engines authorize clearances; speech models only transcribe, map intent, and speak.
- Local ASR/TTS on the hot path (faster-whisper by default, optional Moonshine Tiny ONNX; template phraseology + streaming TTS).
- Latency budget: ≤800 ms PTT-release → first audio on short calls.

This project uses **[uv](https://docs.astral.sh/uv/)** for the Python toolchain (not pip).

## Packages

| Package | Role |
|---------|------|
| `bridge` | DCS Export/Hooks Lua + UDP telemetry ingest |
| `world` | Live tracks, airbases, weather, clearance lifecycle |
| `radio` | Frequency routing, callsigns, RadioMessage/Clearance |
| `speech` | VAD, ASR, constrained NLU, TTS, latency metrics |
| `atc` | VFR/IFR procedure engines |
| `ifr` | Route planner + clearance builder |
| `awacs` | Picture / BRAA / bogey dope |
| `jtac` | CAS tasking + 9-line / talk-on |
| `data` | Theater packs (Caucasus first) |
| `app` | CLI entrypoint |

## Quick start

Install uv once if needed: https://docs.astral.sh/uv/getting-started/installation/

```bash
uv sync --extra dev
uv run python -m app.main web
```

That opens the **web control app** at http://127.0.0.1:8765 — jet selection, radio, JTAC/DTC export, live kneeboard, and DCS telemetry.

Install the Lua bridge into your DCS Saved Games profile:

```bash
uv run python -m app.main install-bridge --profile DCS
```

Run with live DCS telemetry:

```bash
uv run python -m app.main run
```

Dry-run / replay without DCS:

```bash
uv run python -m app.main run --replay data/samples/telemetry_sample.jsonl
```

Text radio (no mic/models):

```bash
uv run python -m app.main radio-cli --callsign "Viper 11"
```

JTAC mission planner GUI — **select your jet first**, then JTAC package/target; exports and cockpit steps follow that aircraft (Hornet/Viper `.dtc`, A-10 TheWay+SPI card, Apache/Strike Eagle TheWay):

```bash
uv run python -m app.main jtac-gui
```

Exports land in `Saved Games\\DCS\\DTC` and `exports/`.

### Live kneeboard 9-line
When Pointer passes a 9-line on the radio, a pilot-copy PNG is overwritten in place:

`Saved Games\DCS\Kneeboard\<your-jet>\01_DCS-ATC_CAS_9LINE.png`

Each new brief bumps “Brief #N” and rewrites that page (like you copied it again). In DCS, flip the kneeboard page away and back to refresh.

```bash
uv run python -m app.main radio-cli --aircraft A-10C_2 --callsign "Colt 11" --freq 249.5
```

### Tests / deps

```bash
uv sync --extra dev
uv run pytest tests
uv add <package>          # runtime dep
uv add --optional dev <package>
uv sync --extra moonshine # optional Moonshine Tiny ONNX ASR (Settings → ASR engine)
```

## License

Original code in this repository. Do not copy proprietary Atlas binaries or theater packs.
