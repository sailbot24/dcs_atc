# Agent notes — DCS ATC

Immersive ATC / AWACS / JTAC for DCS: **realism** and **low latency**.  
Engines authorize; speech only phrases. Not an Atlas fork.

Proof loop: Ground/Tower → Overlord check-in → CAP/CAS → JTAC if CAS → RTB/land.  
Voice/HOTAS first; web UI is control/debug.

## Restart DCS — say this explicitly when required

**Restart DCS** if you changed `bridge/lua/**`, bridge install/`BRIDGE_VERSION`/`ensure_bridge`, or Export-only sampling (radios, fuel, weapons).

**No DCS restart** for Python/UI/phraseology/tests — restart `uv run python -m app.main web` only; keep DCS flying; re-Listen `:19090` if needed.

## Hard rules

- Engines (`atc/`, `awacs/`, `jtac/`, `ifr/`) decide; `VoiceRenderer` + phraseology templates speak. No LLM inventing clearances/freqs/tasks.
- Voice path stays local and light: ASR → constrained NLU → engine → templates → TTS. Do not add a heavy local model server on the DCS machine.
- Jet telemetry wins for fuel/weapons over spoken check-in. Lenient radio must not block on bad wording (`RadioDiscipline`, default `lenient`).
- Dual COM from the jet; TX on active COM. JTAC targets from observers when possible.
- Bump `BRIDGE_VERSION` when Lua contracts change. Prefer small diffs; keep `pytest tests` green. Prefer fixtures over live DCS for tests.

## How we code

- Small, focused diffs. Match existing style. No drive-by refactors or unrelated files.
- Keep layers clean: Lua samples → `world` → engines authorize → `RadioFacts` → voice → TTS. Don’t smear procedure logic into the UI or ASR.
- New forgiveness/readback/slot gates go through `RadioDiscipline`, not one-off `if`s in engines.
- Hot path stays deterministic (constrained NLU). Templates for outbound phraseology; optional remote LLM only if explicitly enabled later — never invent clearances.
- Use **uv** for the Python toolchain: `uv sync` / `uv add` for deps, `uv run …` for app and tests (e.g. `uv run pytest tests`). Don’t use bare `pip` / global Python for project work.
- Add/adjust tests next to behavior changes. Run `uv run pytest tests` before calling it done.
- After a sprint or big change set: **commit** checkpoints with clear messages, then **open/update a PR** into main (don’t leave large batches uncommitted on a long-lived branch). Commit when asked; ask to PR when the batch is ready to land.
- Windows/PowerShell: prefer file writes and simple commands over brittle `&&` / heredocs.
