"""DAP-31 Slice I: Platform Tower → departure → Overlord → CAP/CAS smoke.

Parametrized across major Caucasus fields (fixtures only; no live DCS).
"""

from __future__ import annotations

import pytest

from app.platform import Platform
from bridge.ingest import TelemetryFrame
from radio import handoff as handoff_seq
from radio import strip as flight_strip
from world.state import Ownship


# Same major set as tests/test_caucasus_gate_to_gate.py
_MAJOR_ICAOS = ("UGSB", "UGTB", "UGKO", "UGKS", "URSS", "URKK")

_CIVIL_NEXT = frozenset({"DEPARTURE", "APPROACH"})
_AWACS = "AWACS"


def _tower_for(p: Platform, icao: str):
    return next(
        s
        for s in p.router.stations
        if s.facility.upper() == "TOWER" and s.airport_icao == icao
    )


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


def _inject_cap_picture(p: Platform, *, callsign: str, aircraft_type: str) -> None:
    """Air threat + AA jet → MissionDirector prefers CAP."""
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 10.0,
                "ownship": {
                    "name": callsign.replace(" ", "_"),
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 6000,
                    "heading_deg": 90,
                    "type": aircraft_type,
                    "coalition_id": 2,
                    "on_ground": False,
                },
                "fuel": {"fuel_kg": 3000},
                "payload": {"stations": [{"name": "AIM-120C"}]},
                "units": [
                    {
                        "id": "bandit",
                        "name": "MiG_1",
                        "lat": 41.80,
                        "lon": 41.90,
                        "alt": 7000,
                        "heading_deg": 180,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 1,
                    }
                ],
            }
        )
    )


def _inject_cas_picture(p: Platform, *, callsign: str) -> None:
    """Friendly observer + ground armor + AG jet → MissionDirector prefers CAS."""
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 10.0,
                "ownship": {
                    "name": callsign.replace(" ", "_"),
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
                ],
            }
        )
    )


def _takeoff(p: Platform, icao: str, callsign: str):
    eng = p.atc_by_icao[icao]
    twr = _tower_for(p, icao)
    _place_near(p, eng, callsign)
    twr_mhz = float(twr.frequency_mhz)
    p.set_tuned_freq(twr_mhz)
    out = p.speech.handle_text(
        f"{twr.callsign}, {callsign}, ready for takeoff",
        freq_mhz=twr_mhz,
    )
    text = out.message.text.lower()
    assert "cleared for takeoff" in text
    assert "unable" not in text
    pending = handoff_seq.get_pending(p.world)
    assert pending is not None
    assert flight_strip.get_strip(p.world) is not None
    return eng, twr, pending, out


def _civil_departure_leg(p: Platform, pending) -> None:
    """Contact the armed civil next (Departure, or Approach if no DEP station)."""
    assert pending.facility in _CIVIL_NEXT, pending
    # Approach after takeoff still answers radar contact; Departure is preferred.
    mhz = float(pending.frequency_mhz)
    p.set_tuned_freq(mhz)
    dep = p.speech.handle_text(
        f"{pending.callsign}, {p.router.pilot_callsign}, radar contact",
        freq_mhz=mhz,
    )
    assert "unable" not in dep.message.text.lower()
    assert "radar contact" in dep.message.text.lower() or pending.facility == "APPROACH"


def _overlord_checkin(p: Platform, callsign: str):
    p.set_tuned_freq(251.0)
    return p.speech.handle_text(
        f"Overlord, {callsign} checking in",
        freq_mhz=251.0,
    )


def _tower_to_overlord_task(
    icao: str,
    *,
    callsign: str,
    aircraft_id: str,
    expect_task: str,
) -> Platform:
    p = Platform(
        kneeboard=False,
        callsign=callsign,
        aircraft_id=aircraft_id,
    )
    eng, _twr, pending, to = _takeoff(p, icao, callsign)
    text = to.message.text

    if eng.kind == "military":
        assert pending.facility == _AWACS
        assert "Overlord" in text
        assert "Switch" in text or "switch" in text.lower()
        assert p.world.control_lane == "tactical"
    else:
        # Civil: Departure (or Approach when theater has no DEP for that ICAO).
        # Missing DEP must not silently invent a product path — assert what theater arms.
        if eng.dep_name and eng.dep_freq:
            assert pending.facility == "DEPARTURE"
            assert eng.dep_name in text
            assert "Contact" in text or "contact" in text.lower()
            assert p.world.control_lane == "civil"
            _civil_departure_leg(p, pending)
        else:
            # Documented gap until theater adds DEPARTURE (or ladder falls back to APPROACH).
            assert pending.facility in {_AWACS, "APPROACH"}

    if expect_task == "cap":
        _inject_cap_picture(p, callsign=callsign, aircraft_type=aircraft_id)
    else:
        _inject_cas_picture(p, callsign=callsign)

    chk = _overlord_checkin(p, callsign)
    lower = chk.message.text.lower()
    assert "unable" not in lower
    task = p.awacs.director.active_task
    assert task is not None
    assert task.kind == expect_task
    if expect_task == "cap":
        assert "cap" in lower or "braa" in lower
    else:
        assert "cas" in lower or "tasking" in lower
        # CAS arms JTAC terminal when Pointer is present
        jtac_pending = handoff_seq.get_pending(p.world)
        assert jtac_pending is not None
        assert jtac_pending.facility in {"JTAC_TERMINAL", "JTAC_TASKING"}

    assert p.world.control_lane == "tactical"
    strip = flight_strip.get_strip(p.world)
    assert strip is not None
    assert strip.leg == "tactical"
    assert strip.origin_icao == icao
    # Cross-ladder: civil Center/Departure pending must not stick after Overlord owns the leg.
    pending_after = handoff_seq.get_pending(p.world)
    if expect_task == "cap":
        assert pending_after is None or pending_after.facility.upper() not in {
            "DEPARTURE",
            "CENTER",
            "APPROACH",
            "CLEARANCE",
        }
    return p


@pytest.mark.parametrize("icao", _MAJOR_ICAOS)
def test_major_field_tower_to_overlord_cap(icao: str):
    _tower_to_overlord_task(
        icao,
        callsign="Viper 11",
        aircraft_id="F-16C_50",
        expect_task="cap",
    )


@pytest.mark.parametrize("icao", _MAJOR_ICAOS)
def test_major_field_tower_to_overlord_cas(icao: str):
    _tower_to_overlord_task(
        icao,
        callsign="Colt 11",
        aircraft_id="A-10C_2",
        expect_task="cas",
    )


def test_ugko_takeoff_hands_to_departure_when_present():
    """UGKO is CLASS_D_FULL; without DEPARTURE, Tower used to fall back to Overlord."""
    p = Platform(kneeboard=False, callsign="Viper 11")
    eng = p.atc_by_icao["UGKO"]
    _eng, _twr, pending, to = _takeoff(p, "UGKO", "Viper 11")
    if eng.dep_name and eng.dep_freq:
        assert pending.facility == "DEPARTURE"
        assert eng.dep_name in to.message.text
        assert "Overlord" not in to.message.text
    else:
        pytest.xfail(
            "UGKO has no DEPARTURE station — Tower falls back to AWACS; "
            "add Kutaisi Departure in frequencies.json or handoff to APPROACH for outbound."
        )


def test_civil_overlord_clears_stale_center_pending():
    """After Departure arms Center, Overlord check-in must not leave Center pending."""
    p = Platform(kneeboard=False, callsign="Viper 11", aircraft_id="F-16C_50")
    _takeoff(p, "UGSB", "Viper 11")
    pending = handoff_seq.get_pending(p.world)
    assert pending is not None and pending.facility == "DEPARTURE"
    _civil_departure_leg(p, pending)
    after_dep = handoff_seq.get_pending(p.world)
    assert after_dep is not None and after_dep.facility == "CENTER"

    _inject_cap_picture(p, callsign="Viper 11", aircraft_type="F-16C_50")
    _overlord_checkin(p, "Viper 11")
    assert p.world.control_lane == "tactical"
    leftover = handoff_seq.get_pending(p.world)
    assert leftover is None or leftover.facility.upper() not in {"CENTER", "DEPARTURE"}
    strip = flight_strip.get_strip(p.world)
    assert strip is not None
    assert strip.leg == "tactical"
    assert strip.expected_facility is None or strip.expected_facility not in {
        "CENTER",
        "DEPARTURE",
    }
