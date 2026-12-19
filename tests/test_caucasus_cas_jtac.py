"""DAP-36: Caucasus CAS → JTAC (nine-line / talk-on) fixture smoke.

Continues Overlord CAS handoff through Pointer terminal control using
observer-sourced targets. Fixtures only; no live DCS.
"""

from __future__ import annotations

import pytest

from app.platform import Platform
from bridge.ingest import TelemetryFrame
from radio import handoff as handoff_seq
from tests.test_caucasus_tower_to_overlord import (
    _inject_cas_picture,
    _tower_to_overlord_task,
)


def _cas_world_two_sites(p: Platform) -> None:
    """Scout/T72 (farther) + Ranger/BMP (closer) — pick alone prefers Ranger."""
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 10.0,
                "ownship": {
                    "name": "Colt_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 2000,
                    "heading_deg": 90,
                    "type": "A-10C_2",
                    "coalition_id": 2,
                    "on_ground": False,
                },
                "fuel": {"fuel_kg": 2500},
                "payload": {"stations": [{"name": "GBU-12"}]},
                "units": [
                    {
                        "id": "obs1",
                        "name": "Scout_1",
                        "lat": 41.648,
                        "lon": 41.71,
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
                        "lat": 41.65,
                        "lon": 41.72,
                        "alt": 85,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 1,
                    },
                    {
                        "id": "obs2",
                        "name": "Ranger_1",
                        "lat": 41.640,
                        "lon": 41.700,
                        "alt": 40,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 2,
                    },
                    {
                        "id": "tgt2",
                        "name": "BMP_1",
                        "lat": 41.641,
                        "lon": 41.701,
                        "alt": 50,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 1,
                    },
                ],
            }
        )
    )


def _pointer_nine_line_to_hot(p: Platform, *, callsign: str = "Colt 11") -> None:
    pending = handoff_seq.get_pending(p.world)
    assert pending is not None
    assert pending.facility in {"JTAC_TERMINAL", "JTAC_TASKING"}
    mhz = float(pending.frequency_mhz)
    cs = pending.callsign
    p.set_tuned_freq(mhz)

    inbound = p.speech.handle_text(f"{cs}, {callsign}, IP inbound", freq_mhz=mhz)
    lower = inbound.message.text.lower()
    assert "unable" not in lower
    assert "ready to copy" in lower or "9-line" in lower

    nine = p.speech.handle_text(f"{cs}, {callsign}, ready to copy", freq_mhz=mhz)
    text = nine.message.text.lower()
    assert "line 1" in text and "line 9" in text
    assert "remarks" in text and "restrictions" in text
    assert "read back" in text
    # Talk-on: theater agencies use no laser mark; observer remarks name talking.
    assert nine.message.tasking is not None
    nl = nine.message.tasking.nine_line
    assert str(nl.get("line7", "")).lower() in {"no mark", "talk-on"}
    remarks = " ".join(nl.get("remarks") or []).lower()
    assert "talking" in remarks
    assert "observer" in remarks

    readback = (
        f"{callsign}, line 4 {nl['line4']}, line 6 {nl['line6']}, "
        f"restrictions {' '.join(nl['restrictions'])}"
    )
    rb = p.speech.handle_text(readback, freq_mhz=mhz)
    assert "readback correct" in rb.message.text.lower()

    eyes = p.speech.handle_text(f"{cs}, {callsign}, eyes on", freq_mhz=mhz)
    eyes_txt = eyes.message.text.lower()
    assert "copy eyes on" in eyes_txt
    assert "pointer, cleared hot" not in eyes_txt

    hot = p.speech.handle_text(
        f"{cs}, {callsign}, request cleared hot",
        freq_mhz=mhz,
    )
    assert "cleared hot" in hot.message.text.lower()


def test_overlord_cas_to_pointer_nine_line_talk_on():
    """Overlord CAS → Pointer type-2 nine-line (talk-on) → cleared hot."""
    p = Platform(kneeboard=False, callsign="Colt 11", aircraft_id="A-10C_2")
    _inject_cas_picture(p, callsign="Colt 11")
    p.set_tuned_freq(251.0)
    chk = p.speech.handle_text("Overlord, Colt 11 checking in", freq_mhz=251.0)
    lower = chk.message.text.lower()
    assert "cas" in lower
    assert "pointer" in lower
    task = p.awacs.director.active_task
    assert task is not None and task.kind == "cas"
    assert task.observer_site is not None
    assert task.observer_site.observer.name == "Scout_1"
    assert task.observer_site.target.name == "T72_1"
    assert p.world.active_cas_site is not None
    assert p.world.active_cas_site.observer.name == "Scout_1"

    _pointer_nine_line_to_hot(p)

    st = p.jtac.pilots.get("Colt 11")
    assert st is not None and st.site is not None
    assert st.site.observer.name == "Scout_1"
    assert st.site.target.name == "T72_1"
    assert st.phase == "cleared_hot"


def test_tower_ugsb_cas_through_jtac_cleared_hot():
    """One major-field proof: Tower → Overlord CAS → Pointer cleared hot."""
    p = _tower_to_overlord_task(
        "UGSB",
        callsign="Colt 11",
        aircraft_id="A-10C_2",
        expect_task="cas",
    )
    _pointer_nine_line_to_hot(p)
    st = p.jtac.pilots.get("Colt 11")
    assert st is not None
    assert st.phase == "cleared_hot"
    assert st.site is not None
    assert st.site.observer.name == "Scout_1"


def test_jtac_prefers_awacs_bound_observer_site():
    """When AWACS binds a site, Pointer must not silently re-pick a closer pair."""
    p = Platform(kneeboard=False, callsign="Colt 11", aircraft_id="A-10C_2")
    _cas_world_two_sites(p)
    p.set_tuned_freq(251.0)
    chk = p.speech.handle_text("Overlord, Colt 11 checking in", freq_mhz=251.0)
    assert "cas" in chk.message.text.lower()
    bound = p.world.active_cas_site
    assert bound is not None
    # Closest pair is Ranger/BMP; director may bind either — pin Scout if needed.
    from jtac.observer import find_observer_sites

    sites = find_observer_sites(p.world, friendly_coalition=2, radius_nm=3.0)
    scout = next(s for s in sites if s.observer.name == "Scout_1")
    p.world.active_cas_site = scout
    if p.awacs.director.active_task is not None:
        p.awacs.director.active_task.observer_site = scout
        p.awacs.director.active_task.detail["target_name"] = scout.target.name
        p.awacs.director.active_task.detail["observer_name"] = scout.observer.name

    # Re-arm Pointer pending the same way Overlord CAS does
    handoff_seq.arm_pending(
        p.world,
        handoff_seq.HandoffTarget(
            facility="JTAC_TERMINAL",
            callsign="Pointer",
            frequency_mhz=249.5,
        ),
        from_facility="AWACS",
    )
    p.set_tuned_freq(249.5)
    p.speech.handle_text("Pointer, Colt 11, IP inbound", freq_mhz=249.5)
    nine = p.speech.handle_text("Pointer, Colt 11, ready to copy", freq_mhz=249.5)
    assert nine.message.tasking is not None
    remarks = " ".join(nine.message.tasking.nine_line.get("remarks") or []).lower()
    assert "scout" in remarks
    assert "ranger" not in remarks
    st = p.jtac.pilots["Colt 11"]
    assert st.site is not None
    assert st.site.observer.name == "Scout_1"
    assert st.site.target.name == "T72_1"


@pytest.mark.parametrize("via_facet", [False, True])
def test_talk_on_nine_line_has_observer_remarks(via_facet: bool):
    """Caucasus theater mark is talk-on (no laser); remarks name the observer."""
    p = Platform(kneeboard=False, callsign="Colt 11", aircraft_id="A-10C_2")
    _inject_cas_picture(p, callsign="Colt 11")
    if via_facet:
        p.set_tuned_freq(249.0)
        plan = p.speech.handle_text(
            "Facet, Colt 11, available for CAS",
            freq_mhz=249.0,
        )
        assert "game plan" in plan.message.text.lower()
        assert "scout" in plan.message.text.lower()
        assert "pointer" in plan.message.text.lower()
        handoff_seq.arm_pending(
            p.world,
            handoff_seq.HandoffTarget(
                facility="JTAC_TERMINAL",
                callsign="Pointer",
                frequency_mhz=249.5,
            ),
            from_facility="JTAC_TASKING",
        )
    else:
        p.set_tuned_freq(251.0)
        p.speech.handle_text("Overlord, Colt 11 checking in", freq_mhz=251.0)

    _pointer_nine_line_to_hot(p)
