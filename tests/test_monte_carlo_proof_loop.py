"""Monte Carlo proof-loop harness regression (fixtures; no live DCS)."""

from __future__ import annotations

import pytest

from tests.harness.proof_loop import (
    MAJOR_ICAOS,
    Scenario,
    _mentions_runway,
    generate_scenarios,
    run_monte_carlo,
    run_scenario,
)


def test_mentions_runway_rejects_freq_substring():
    """UGSB Tower 131.000 must not satisfy an expected runway 31 token."""
    taxi = (
        "Colt 11, Batumi Ground, taxi via Bravo, Charlie, hold short runway 13. "
        "Contact Batumi Tower 131.000 when ready."
    )
    assert _mentions_runway(taxi, "13")
    assert not _mentions_runway(taxi, "31")
    assert _mentions_runway("hold short runway 31L", "31L")


@pytest.mark.parametrize("icao", MAJOR_ICAOS)
@pytest.mark.parametrize("task", ("cap", "cas"))
def test_proof_loop_smoke_per_major(icao: str, task: str):
    sc = Scenario(
        seed=0,
        icao=icao,
        callsign="Viper 11" if task == "cap" else "Colt 11",
        aircraft_id="F-16C_50" if task == "cap" else "A-10C_2",
        task=task,  # type: ignore[arg-type]
        flip_runway=False,
    )
    res = run_scenario(sc)
    assert res.passed, (
        f"{icao}/{task}: {[ (l.leg, l.status, l.detail, l.text[:80]) for l in res.legs ]}"
    )


def test_ugsb_approach_leg_passes_not_skipped():
    """UGSB now has Batumi Approach — RTB→APP→land must not skip Approach."""
    sc = Scenario(
        seed=0,
        icao="UGSB",
        callsign="Viper 11",
        aircraft_id="F-16C_50",
        task="cap",
        flip_runway=False,
    )
    res = run_scenario(sc)
    approach = res.leg_map()["approach"]
    assert approach.status == "pass", (approach.detail, approach.text[:120])
    assert "Batumi Approach" in approach.text or "approach" in approach.text.lower()


@pytest.mark.parametrize("icao", MAJOR_ICAOS)
def test_proof_loop_runway_flip_keeps_reciprocal(icao: str):
    """Flip must align ATIS wind so #34 sync_runway_from_weather keeps recip.

    Naive ``rw in text`` false-passes UGSB (\"31\" ⊂ Tower 131.000) when wind
    snaps the active runway back — require an explicit runway token.
    """
    from tests.harness.proof_loop import _RECIPROCAL, _mentions_runway

    # Default ATIS runway → reciprocal after flip (majors seed 13/13R/07/06).
    defaults = {"UGTB": "13R", "UGSB": "13", "UGKO": "07", "URSS": "06"}
    expected = _RECIPROCAL[icao][defaults[icao]]
    sc = Scenario(
        seed=1,
        icao=icao,
        callsign="Hawk 11",
        aircraft_id="F-16C_50",
        task="cap",
        flip_runway=True,
    )
    res = run_scenario(sc)
    ground = res.leg_map()["ground"]
    assert ground.status == "pass", (ground.detail, ground.text[:140])
    assert _mentions_runway(ground.text, expected), ground.text[:140]
    assert res.passed


def test_monte_carlo_batch_pass_rate():
    """Seeded batch across majors — every scenario must pass (skips OK)."""
    _results, summary = run_monte_carlo(n=32, seed=42)
    assert summary.n_scenarios == 32
    assert summary.n_passed == 32, summary.format_report()
    # Approach passes when theater has APP (incl. UGSB after #38).
    # JTAC passes on CAS (real nine-line); skips on CAP.
    assert summary.per_leg["jtac"]["fail"] == 0
    assert summary.per_leg["jtac"]["pass"] > 0
    assert summary.per_leg["jtac"]["skip"] > 0
    assert summary.per_leg["approach"]["fail"] == 0
    assert summary.per_leg["approach"]["skip"] == 0  # majors all have APP now
    assert summary.per_leg["rtb"]["fail"] == 0
    assert summary.per_leg["land"]["fail"] == 0


def test_proof_loop_cas_jtac_cleared_hot():
    """CAS scenarios exercise real Pointer nine-line → cleared hot (not stub)."""
    sc = Scenario(
        seed=2,
        icao="UGSB",
        callsign="Colt 11",
        aircraft_id="A-10C_2",
        task="cas",
        flip_runway=False,
    )
    res = run_scenario(sc)
    jtac = res.leg_map()["jtac"]
    assert jtac.status == "pass", (jtac.detail, jtac.text[:120])
    assert "cleared_hot" in jtac.detail
    assert res.passed


def test_proof_loop_cap_skips_jtac():
    sc = Scenario(
        seed=3,
        icao="UGTB",
        callsign="Viper 11",
        aircraft_id="F-16C_50",
        task="cap",
        flip_runway=False,
    )
    res = run_scenario(sc)
    assert res.leg_map()["jtac"].status == "skip"
    assert res.passed


def test_generate_scenarios_covers_majors():
    scenarios = generate_scenarios(n=16, seed=7)
    icaos = {s.icao for s in scenarios}
    assert icaos == set(MAJOR_ICAOS)
    assert any(s.task == "cap" for s in scenarios)
    assert any(s.task == "cas" for s in scenarios)
