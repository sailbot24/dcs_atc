"""Caucasus proof-loop Monte Carlo harness (fixtures only; no live DCS).

Legs: Ground → Tower → Departure → Overlord check-in → CAP|CAS →
JTAC (CAS nine-line / talk-on) → RTB → Approach → Land.

Engines authorize; templates speak. Reuses Platform + TelemetryFrame patterns
from ``test_caucasus_tower_to_overlord`` / gate-to-gate / CAS→JTAC fixtures.
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from app.platform import Platform
from bridge.ingest import TelemetryFrame
from radio import handoff as handoff_seq
from radio import strip as flight_strip
from world.state import Ownship

MAJOR_ICAOS = ("UGTB", "UGSB", "UGKO", "URSS")

LEGS = (
    "ground",
    "tower",
    "departure",
    "overlord",
    "task",
    "jtac",
    "rtb",
    "approach",
    "land",
)

LegStatus = Literal["pass", "fail", "skip"]
TaskKind = Literal["cap", "cas"]

_CALLSIGNS_CAP = ("Viper 11", "Viper 21", "Hawk 11", "Devil 11", "Enfield 11")
_CALLSIGNS_CAS = ("Colt 11", "Colt 21", "Pig 11", "Hog 11", "Sandy 11")

# Opposite runway ids when theater data has a reciprocal (seeded flip).
_RECIPROCAL: dict[str, dict[str, str]] = {
    "UGSB": {"13": "31", "31": "13"},
    "UGTB": {"13R": "31L", "31L": "13R", "13L": "31R", "31R": "13L"},
    "UGKO": {"07": "25", "25": "07"},
    "URSS": {"06": "24", "24": "06"},
}


@dataclass(frozen=True)
class Scenario:
    seed: int
    icao: str
    callsign: str
    aircraft_id: str
    task: TaskKind
    flip_runway: bool


@dataclass
class LegResult:
    leg: str
    status: LegStatus
    detail: str = ""
    text: str = ""

    @property
    def ok(self) -> bool:
        return self.status != "fail"


@dataclass
class ScenarioResult:
    scenario: Scenario
    legs: list[LegResult] = field(default_factory=list)
    error: str | None = None

    @property
    def passed(self) -> bool:
        return self.error is None and all(leg.ok for leg in self.legs)

    def leg_map(self) -> dict[str, LegResult]:
        return {leg.leg: leg for leg in self.legs}


@dataclass
class ScoreSummary:
    n_scenarios: int
    n_passed: int
    per_leg: dict[str, dict[str, int]]
    failures: list[dict[str, Any]] = field(default_factory=list)

    @property
    def pass_rate(self) -> float:
        return 0.0 if self.n_scenarios == 0 else self.n_passed / self.n_scenarios

    def as_dict(self) -> dict[str, Any]:
        return {
            "n_scenarios": self.n_scenarios,
            "n_passed": self.n_passed,
            "pass_rate": round(self.pass_rate, 4),
            "per_leg": self.per_leg,
            "failures": self.failures,
        }

    def format_report(self) -> str:
        lines = [
            f"scenarios={self.n_scenarios} passed={self.n_passed} "
            f"pass_rate={self.pass_rate:.1%}",
            "per_leg:",
        ]
        for leg in LEGS:
            counts = self.per_leg.get(leg, {})
            lines.append(
                f"  {leg:10s} pass={counts.get('pass', 0):3d} "
                f"fail={counts.get('fail', 0):3d} skip={counts.get('skip', 0):3d}"
            )
        if self.failures:
            lines.append("failures:")
            for fail in self.failures[:40]:
                lines.append(
                    f"  seed={fail['seed']} {fail['icao']} {fail['task']} "
                    f"{fail['leg']}: {fail['detail']}"
                )
            if len(self.failures) > 40:
                lines.append(f"  ... +{len(self.failures) - 40} more")
        return "\n".join(lines)


def generate_scenarios(
    *,
    n: int,
    seed: int = 42,
    icaos: tuple[str, ...] = MAJOR_ICAOS,
) -> list[Scenario]:
    rng = random.Random(seed)
    out: list[Scenario] = []
    for i in range(n):
        icao = icaos[i % len(icaos)]
        task: TaskKind = "cap" if rng.random() < 0.55 else "cas"
        if task == "cap":
            callsign = rng.choice(_CALLSIGNS_CAP)
            aircraft_id = rng.choice(("F-16C_50", "F/A-18C", "F-15C"))
        else:
            callsign = rng.choice(_CALLSIGNS_CAS)
            aircraft_id = rng.choice(("A-10C_2", "A-10C", "AV8BNA"))
        flip = rng.random() < 0.45
        out.append(
            Scenario(
                seed=seed + i,
                icao=icao,
                callsign=callsign,
                aircraft_id=aircraft_id,
                task=task,
                flip_runway=flip,
            )
        )
    return out


def _station(p: Platform, facility: str, icao: str | None = None):
    fac = facility.upper()
    for s in p.router.stations:
        if s.facility.upper() != fac:
            continue
        if icao is None or (s.airport_icao or "").upper() == icao.upper():
            return s
    return None


def _place_near(p: Platform, eng, callsign: str) -> None:
    lat = float(eng.airport_lat or 0.0)
    lon = float(eng.airport_lon or 0.0)
    p.world.ownship = Ownship(
        unit_key="u1",
        callsign=callsign,
        lat=lat + 0.001,
        lon=lon,
        on_ground=True,
    )


def _fail(leg: str, detail: str, text: str = "") -> LegResult:
    return LegResult(leg=leg, status="fail", detail=detail, text=text)


def _pass(leg: str, detail: str = "", text: str = "") -> LegResult:
    return LegResult(leg=leg, status="pass", detail=detail, text=text)


def _skip(leg: str, detail: str) -> LegResult:
    return LegResult(leg=leg, status="skip", detail=detail)


def _unable(text: str) -> bool:
    return "unable" in text.lower()


def _mentions_runway(text: str, runway: str) -> bool:
    """True when clearance names the runway (not a substring of e.g. 131.000)."""
    rw = (runway or "").strip().lower()
    if not rw:
        return False
    t = text.lower()
    return f"runway {rw}" in t or f"rw {rw}" in t


def _inject_task_picture(p: Platform, scenario: Scenario, eng) -> None:
    lat = float(eng.airport_lat or 41.6)
    lon = float(eng.airport_lon or 41.6)
    cs = scenario.callsign
    own = {
        "name": cs.replace(" ", "_"),
        "lat": lat + 0.05,
        "lon": lon + 0.05,
        "alt": 6000 if scenario.task == "cap" else 2000,
        "heading_deg": 90,
        "type": scenario.aircraft_id,
        "coalition_id": 2,
        "on_ground": False,
    }
    if scenario.task == "cap":
        units = [
            {
                "id": "bandit",
                "name": "MiG_1",
                "lat": lat + 0.30,
                "lon": lon + 0.30,
                "alt": 7000,
                "heading_deg": 180,
                "human": False,
                "ai": True,
                "born": True,
                "coalition_id": 1,
            }
        ]
        fuel, payload = 3000.0, [{"name": "AIM-120C"}]
    else:
        units = [
            {
                "id": "obs1",
                "name": "Scout_1",
                "lat": lat + 0.05,
                "lon": lon + 0.08,
                "alt": 40,
                "heading_deg": 0,
                "human": False,
                "ai": True,
                "born": True,
                "coalition_id": 2,
            },
            {
                "id": "tgt1",
                "name": "T72_1",
                "lat": lat + 0.06,
                "lon": lon + 0.09,
                "alt": 85,
                "heading_deg": 0,
                "human": False,
                "ai": True,
                "born": True,
                "coalition_id": 1,
            },
        ]
        fuel, payload = 2500.0, [{"name": "GBU-12"}]
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 10.0,
                "ownship": own,
                "fuel": {"fuel_kg": fuel},
                "payload": {"stations": payload},
                "units": units,
            }
        )
    )


def _run_jtac_cas_terminal(p: Platform, *, callsign: str) -> LegResult:
    """Drive Pointer nine-line / talk-on → cleared hot (CAS→JTAC fixture path).

    Mirrors ``test_caucasus_cas_jtac._pointer_nine_line_to_hot`` but scores
    pass/fail instead of asserting.
    """
    pending = handoff_seq.get_pending(p.world)
    if pending is None or pending.facility.upper() not in {
        "JTAC_TERMINAL",
        "JTAC_TASKING",
        "JTAC",
    }:
        return _fail("jtac", "CAS did not arm JTAC pending", "")

    mhz = float(pending.frequency_mhz)
    jtac_cs = pending.callsign
    p.set_tuned_freq(mhz)

    inbound = p.speech.handle_text(
        f"{jtac_cs}, {callsign}, IP inbound",
        freq_mhz=mhz,
    )
    t = inbound.message.text
    lower = t.lower()
    if _unable(t):
        return _fail("jtac", "unable on IP inbound", t)
    if "ready to copy" not in lower and "9-line" not in lower:
        return _fail("jtac", "nine-line prompt missing", t)

    nine = p.speech.handle_text(
        f"{jtac_cs}, {callsign}, ready to copy",
        freq_mhz=mhz,
    )
    t = nine.message.text
    lower = t.lower()
    if _unable(t):
        return _fail("jtac", "unable on ready to copy", t)
    if "line 1" not in lower or "line 9" not in lower:
        return _fail("jtac", "nine-line body incomplete", t)
    if "remarks" not in lower or "restrictions" not in lower:
        return _fail("jtac", "remarks/restrictions missing", t)
    if "read back" not in lower:
        return _fail("jtac", "readback prompt missing", t)
    if nine.message.tasking is None:
        return _fail("jtac", "tasking/nine_line missing on message", t)
    nl = nine.message.tasking.nine_line
    line7 = str(nl.get("line7", "")).lower()
    if line7 not in {"no mark", "talk-on"}:
        return _fail("jtac", f"expected talk-on mark, got line7={line7!r}", t)
    remarks = " ".join(nl.get("remarks") or []).lower()
    if "talking" not in remarks or "observer" not in remarks:
        return _fail("jtac", "talk-on observer remarks missing", t)

    readback = (
        f"{callsign}, line 4 {nl['line4']}, line 6 {nl['line6']}, "
        f"restrictions {' '.join(nl['restrictions'])}"
    )
    rb = p.speech.handle_text(readback, freq_mhz=mhz)
    t = rb.message.text
    if "readback correct" not in t.lower():
        return _fail("jtac", "readback not accepted", t)

    eyes = p.speech.handle_text(
        f"{jtac_cs}, {callsign}, eyes on",
        freq_mhz=mhz,
    )
    t = eyes.message.text
    eyes_lower = t.lower()
    if "copy eyes on" not in eyes_lower:
        return _fail("jtac", "eyes-on ack missing", t)
    # Phrase may say "request cleared hot when ready" — only reject premature grant.
    if f"{jtac_cs.lower()}, cleared hot" in eyes_lower or eyes_lower.startswith(
        "cleared hot"
    ):
        return _fail("jtac", "cleared hot before request", t)

    hot = p.speech.handle_text(
        f"{jtac_cs}, {callsign}, request cleared hot",
        freq_mhz=mhz,
    )
    t = hot.message.text
    if "cleared hot" not in t.lower():
        return _fail("jtac", "cleared hot missing", t)

    st = p.jtac.pilots.get(callsign)
    phase = st.phase if st is not None else None
    observer = (
        st.site.observer.name
        if st is not None and st.site is not None
        else None
    )
    if phase != "cleared_hot":
        return _fail("jtac", f"pilot phase={phase!r}, expected cleared_hot", t)

    return _pass(
        "jtac",
        f"cleared_hot via {jtac_cs} obs={observer}",
        t,
    )


def _inject_bingo(p: Platform, scenario: Scenario, eng) -> None:
    lat = float(eng.airport_lat or 41.6)
    lon = float(eng.airport_lon or 41.6)
    own = {
        "name": scenario.callsign.replace(" ", "_"),
        "lat": lat + 0.08,
        "lon": lon + 0.08,
        "alt": 5000,
        "heading_deg": 270,
        "type": scenario.aircraft_id,
        "coalition_id": 2,
        "on_ground": False,
    }
    payload = (
        [{"name": "AIM-120C"}] if scenario.task == "cap" else [{"name": "GBU-12"}]
    )
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 2,
                "model_time": 20.0,
                "ownship": own,
                "fuel": {"fuel_kg": 500},
                "payload": {"stations": payload},
                "units": [],
            }
        )
    )


def run_scenario(scenario: Scenario) -> ScenarioResult:
    """Drive one seeded proof-loop scenario; score each leg."""
    result = ScenarioResult(scenario=scenario)
    try:
        p = Platform(
            kneeboard=False,
            callsign=scenario.callsign,
            aircraft_id=scenario.aircraft_id,
        )
        eng = p.atc_by_icao[scenario.icao]
        gnd = _station(p, "GROUND", scenario.icao)
        twr = _station(p, "TOWER", scenario.icao)
        if gnd is None or twr is None:
            result.error = f"missing GROUND/TOWER for {scenario.icao}"
            result.legs.append(_fail("ground", result.error))
            return result

        if scenario.flip_runway:
            recip = _RECIPROCAL.get(scenario.icao, {}).get(eng.active_runway)
            if recip:
                # Align ATIS wind so sync_runway_from_weather keeps the flip
                # (#34 re-picks from wind on every Ground call).
                hdg = eng.runway_headings.get(recip)
                if hdg is not None:
                    eng.wind = f"{int(round(float(hdg)))} at 12"
                eng.set_active_runway(recip, bump_atis=True)

        _place_near(p, eng, scenario.callsign)
        cs = scenario.callsign
        rw = eng.active_runway

        # --- ground ---
        p.set_tuned_freq(float(gnd.frequency_mhz))
        taxi = p.speech.handle_text(
            f"{gnd.callsign}, {cs}, request taxi",
            freq_mhz=float(gnd.frequency_mhz),
        )
        t = taxi.message.text
        if _unable(t) or "hold short" not in t.lower():
            result.legs.append(_fail("ground", "taxi/hold-short missing", t))
            return result
        if not _mentions_runway(t, rw):
            result.legs.append(_fail("ground", f"runway {rw} missing from taxi", t))
            return result
        result.legs.append(_pass("ground", f"rw={rw}", t))
        p.speech.handle_text(
            f"{gnd.callsign}, {cs}, holding short",
            freq_mhz=float(gnd.frequency_mhz),
        )

        # --- tower ---
        p.set_tuned_freq(float(twr.frequency_mhz))
        to = p.speech.handle_text(
            f"{twr.callsign}, {cs}, ready for takeoff",
            freq_mhz=float(twr.frequency_mhz),
        )
        t = to.message.text
        if _unable(t) or "cleared for takeoff" not in t.lower():
            result.legs.append(_fail("tower", "takeoff clearance missing", t))
            return result
        result.legs.append(_pass("tower", "", t))
        pending = handoff_seq.get_pending(p.world)

        # --- departure (civil ladder) ---
        if pending is not None and pending.facility == "DEPARTURE":
            mhz = float(pending.frequency_mhz)
            p.set_tuned_freq(mhz)
            dep = p.speech.handle_text(
                f"{pending.callsign}, {cs}, radar contact",
                freq_mhz=mhz,
            )
            t = dep.message.text
            if _unable(t):
                result.legs.append(_fail("departure", "unable on departure", t))
                return result
            if "radar contact" not in t.lower():
                result.legs.append(_fail("departure", "no radar contact phrase", t))
                return result
            result.legs.append(_pass("departure", "", t))
        elif pending is not None and pending.facility == "AWACS":
            result.legs.append(_skip("departure", "military takeoff → AWACS"))
        elif pending is not None and pending.facility == "APPROACH":
            # Documented theater gap: no DEPARTURE station.
            result.legs.append(
                _skip("departure", f"takeoff next={pending.facility} (no DEP)")
            )
        else:
            result.legs.append(
                _fail(
                    "departure",
                    f"unexpected pending after takeoff: {pending}",
                )
            )
            return result

        # --- overlord + task ---
        _inject_task_picture(p, scenario, eng)
        p.set_tuned_freq(251.0)
        chk = p.speech.handle_text(
            f"Overlord, {cs} checking in",
            freq_mhz=251.0,
        )
        t = chk.message.text
        if _unable(t):
            result.legs.append(_fail("overlord", "unable on check-in", t))
            return result
        if p.world.control_lane != "tactical":
            result.legs.append(_fail("overlord", f"lane={p.world.control_lane}", t))
            return result
        result.legs.append(_pass("overlord", "", t))

        task = p.awacs.director.active_task
        if task is None or task.kind != scenario.task:
            got = task.kind if task else None
            result.legs.append(
                _fail("task", f"expected {scenario.task}, got {got}", t)
            )
            return result
        lower = t.lower()
        if scenario.task == "cap" and "cap" not in lower and "braa" not in lower:
            result.legs.append(_fail("task", "CAP phrase missing", t))
            return result
        if scenario.task == "cas" and "cas" not in lower and "tasking" not in lower:
            result.legs.append(_fail("task", "CAS phrase missing", t))
            return result
        result.legs.append(_pass("task", scenario.task, t))

        # --- jtac (CAS: real nine-line / talk-on; CAP: N/A) ---
        if scenario.task == "cas":
            jtac_leg = _run_jtac_cas_terminal(p, callsign=cs)
            result.legs.append(jtac_leg)
            if jtac_leg.status == "fail":
                return result
        else:
            result.legs.append(_skip("jtac", "N/A for CAP"))

        # --- rtb ---
        _inject_bingo(p, scenario, eng)
        rtb = p.speech.handle_text(
            f"Overlord, {cs} checking in",
            freq_mhz=251.0,
        )
        t = rtb.message.text
        active = p.awacs.director.active_task
        if active is None or active.kind != "rtb":
            got = active.kind if active else None
            result.legs.append(_fail("rtb", f"expected rtb task, got {got}", t))
            return result
        if "rtb" not in t.lower() and "bingo" not in t.lower():
            result.legs.append(_fail("rtb", "RTB/bingo phrase missing", t))
            return result
        pending = handoff_seq.get_pending(p.world)
        if pending is None:
            result.legs.append(_fail("rtb", "no recovery handoff armed", t))
            return result
        if (pending.airport_icao or "").upper() not in {scenario.icao, ""}:
            # Must recover to origin field (strip), not hardcoded Batumi.
            if (pending.airport_icao or "").upper() != scenario.icao:
                result.legs.append(
                    _fail(
                        "rtb",
                        f"recovery icao {pending.airport_icao} != {scenario.icao}",
                        t,
                    )
                )
                return result
        result.legs.append(
            _pass(
                "rtb",
                f"next={pending.facility}/{pending.airport_icao}",
                t,
            )
        )

        # --- approach ---
        if pending.facility == "APPROACH":
            mhz = float(pending.frequency_mhz)
            p.set_tuned_freq(mhz)
            app = p.speech.handle_text(
                f"{pending.callsign}, {cs}, field in sight",
                freq_mhz=mhz,
            )
            t = app.message.text
            if _unable(t) or "approach" not in t.lower():
                result.legs.append(_fail("approach", "approach phrase missing", t))
                return result
            result.legs.append(_pass("approach", "", t))
            pending = handoff_seq.get_pending(p.world)
        elif pending.facility == "TOWER":
            # Theater with no APPROACH: RTB → Tower is correct (skip, not fail).
            result.legs.append(
                _skip(
                    "approach",
                    f"no APPROACH at {scenario.icao}; RTB→TOWER",
                )
            )
        else:
            result.legs.append(
                _fail("approach", f"unexpected recovery pending {pending}", "")
            )
            return result

        # --- land ---
        p.set_tuned_freq(float(twr.frequency_mhz))
        land = p.speech.handle_text(
            f"{twr.callsign}, {cs}, request landing",
            freq_mhz=float(twr.frequency_mhz),
        )
        t = land.message.text
        if _unable(t) or "cleared to land" not in t.lower():
            result.legs.append(_fail("land", "landing clearance missing", t))
            return result
        strip = flight_strip.get_strip(p.world)
        if strip is not None and strip.origin_icao and strip.origin_icao != scenario.icao:
            result.legs.append(
                _fail(
                    "land",
                    f"strip origin {strip.origin_icao} != {scenario.icao}",
                    t,
                )
            )
            return result
        result.legs.append(_pass("land", "", t))
        return result
    except Exception as exc:  # noqa: BLE001 — harness scores exceptions as fails
        result.error = f"{type(exc).__name__}: {exc}"
        if not result.legs:
            result.legs.append(_fail("ground", result.error))
        else:
            # Mark the next unscored leg as failed.
            done = {leg.leg for leg in result.legs}
            for name in LEGS:
                if name not in done:
                    result.legs.append(_fail(name, result.error))
                    break
        return result


def run_monte_carlo(
    *,
    n: int = 48,
    seed: int = 42,
    icaos: tuple[str, ...] = MAJOR_ICAOS,
) -> tuple[list[ScenarioResult], ScoreSummary]:
    scenarios = generate_scenarios(n=n, seed=seed, icaos=icaos)
    results = [run_scenario(s) for s in scenarios]
    per_leg: dict[str, dict[str, int]] = {
        leg: {"pass": 0, "fail": 0, "skip": 0} for leg in LEGS
    }
    failures: list[dict[str, Any]] = []
    n_passed = 0
    for res in results:
        if res.passed:
            n_passed += 1
        for leg in res.legs:
            per_leg.setdefault(leg.leg, {"pass": 0, "fail": 0, "skip": 0})
            per_leg[leg.leg][leg.status] = per_leg[leg.leg].get(leg.status, 0) + 1
            if leg.status == "fail":
                failures.append(
                    {
                        "seed": res.scenario.seed,
                        "icao": res.scenario.icao,
                        "task": res.scenario.task,
                        "callsign": res.scenario.callsign,
                        "leg": leg.leg,
                        "detail": leg.detail,
                        "text": leg.text[:160],
                        "scenario": asdict(res.scenario),
                    }
                )
        if res.error and not any(leg.status == "fail" for leg in res.legs):
            failures.append(
                {
                    "seed": res.scenario.seed,
                    "icao": res.scenario.icao,
                    "task": res.scenario.task,
                    "callsign": res.scenario.callsign,
                    "leg": "scenario",
                    "detail": res.error,
                    "text": "",
                    "scenario": asdict(res.scenario),
                }
            )
    summary = ScoreSummary(
        n_scenarios=len(results),
        n_passed=n_passed,
        per_leg=per_leg,
        failures=failures,
    )
    return results, summary
