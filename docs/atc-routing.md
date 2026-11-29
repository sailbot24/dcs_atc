# ATC routing architecture

**Decision:** Keep ATC as **in-process frequency routing** to Station logical endpoints. Do **not** run a separate network service or process per Center / facility.

## Who answers a transmission?

```text
Pilot TX + tuned COM freq
  → RadioRouter.station_for_freq
  → Station { callsign, facility, frequency_mhz, agency, airport_icao? }
  → agency handler (atc | ifr | awacs | jtac)
  → engine authorizes Clearance / Tasking
  → phraseology / templates → TTS
```

Implementation: [`radio/router.py`](../radio/router.py). Station table: theater `frequencies.json`. Handlers registered in [`app/platform.py`](../app/platform.py).

| Agency | Engines | Facilities (examples) |
|--------|---------|------------------------|
| `atc` | One `ATCEngine` per airport ICAO | ATIS, GROUND, TOWER |
| `ifr` | Shared `IFREngine` | CLEARANCE, DEPARTURE, CENTER, APPROACH |
| `awacs` | Shared `AWACSEngine` | AWACS (theater-wide) |
| `jtac` | Shared `JTACEngine` | JTAC_TASKING, JTAC_TERMINAL |

Theater-wide rows use `icao: null` (CENTER, AWACS, JTAC). Scale another Center by **adding a Station row**, not a new process.

## Why not HTTP endpoints per Center?

- Hot path must stay local and low-latency (ASR → NLU → engine → TTS on the DCS machine).
- Engines authorize; speech only phrases — no LLM inventing clearances on a remote “Center service.”
- One process shares `WorldState`, handoff pending, and (when present) flight-strip ownership.

## Layers (do not confuse)

| Layer | Responsibility |
|-------|----------------|
| **Routing** (this doc) | Tuned freq → Station → who *answers this TX* |
| **Handoff** | Contact/Switch arms `pending_handoff`; next facility listens for first call |
| **Ownership** | [`radio/strip.py`](../radio/strip.py) flight strip: bind origin/dest so Ground@A cannot continue at Tower@B |

Routing alone is necessary but not sufficient for sortie continuity; ownership validates *after* Station resolve and *before* mutating ATC/IFR state (wrong airport always blocked; skip-the-line via `RadioDiscipline`).

## Non-goals

- Per-facility network microservices on the voice hot path.
- Facility-level handler registration refactor unless a later task needs it (agency + `station.facility` branching is enough today).
- Changing Lua / `BRIDGE_VERSION` for routing (Python-only).
