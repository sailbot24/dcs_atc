"""DAP-38: RTB → Approach (or Tower) → land fixtures for Caucasus majors.

Also covers Slice I deferred Approach-as-outbound phraseology (radar contact
must not speak inbound expect-approach when the strip is still outbound).
"""

from __future__ import annotations

import pytest

from app.platform import Platform
from bridge.ingest import TelemetryFrame
from radio import handoff as handoff_seq
from radio import strip as flight_strip
from world.state import Ownship


_MAJOR_ICAOS = ("UGSB", "UGTB", "UGKO", "UGKS", "URSS", "URKK")


def _tower_for(p: Platform, icao: str):
    return next(
        s
        for s in p.router.stations
        if s.facility.upper() == "TOWER" and s.airport_icao == icao
    )


def _ground_for(p: Platform, icao: str):
    return next(
        s
        for s in p.router.stations
        if s.facility.upper() == "GROUND" and s.airport_icao == icao
    )


def _approach_for(p: Platform, icao: str):
    return next(
        (
            s
            for s in p.router.stations
            if s.facility.upper() == "APPROACH" and s.airport_icao == icao
        ),
        None,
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


def _inject_bingo(p: Platform, *, callsign: str, aircraft_type: str) -> None:
    """Fuel below MissionDirector bingo → RTB on check-in."""
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 10.0,
                "ownship": {
                    "name": callsign.replace(" ", "_"),
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 8000,
                    "heading_deg": 90,
                    "type": aircraft_type,
                    "coalition_id": 2,
                    "on_ground": False,
                },
                "fuel": {"fuel_kg": 400},
                "payload": {"stations": [{"name": "AIM-120C"}]},
                "units": [],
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
    assert "cleared for takeoff" in out.message.text.lower()
    assert "unable" not in out.message.text.lower()
    return eng, twr, handoff_seq.get_pending(p.world)


def _rtb_to_land(icao: str) -> Platform:
    callsign = "Viper 11"
    p = Platform(kneeboard=False, callsign=callsign, aircraft_id="F-16C_50")
    eng, twr, _pending_dep = _takeoff(p, icao, callsign)

    _inject_bingo(p, callsign=callsign, aircraft_type="F-16C_50")
    p.set_tuned_freq(251.0)
    chk = p.speech.handle_text(f"Overlord, {callsign} checking in", freq_mhz=251.0)
    lower = chk.message.text.lower()
    assert "unable" not in lower
    assert "rtb" in lower or "bingo" in lower
    task = p.awacs.director.active_task
    assert task is not None and task.kind == "rtb"

    pending = handoff_seq.get_pending(p.world)
    assert pending is not None
    app = _approach_for(p, icao)
    if app is not None:
        assert pending.facility == "APPROACH"
        assert pending.airport_icao == icao
        assert app.callsign.lower() in lower
    else:
        assert pending.facility == "TOWER"
        assert pending.airport_icao == icao
        assert twr.callsign.lower() in lower

    strip = flight_strip.get_strip(p.world)
    assert strip is not None
    assert strip.origin_icao == icao
    assert strip.dest_icao == icao
    assert strip.leg == "tactical"

    # Approach (or Tower when theater has no APP) → land → Ground
    mhz = float(pending.frequency_mhz)
    p.set_tuned_freq(mhz)
    if pending.facility == "APPROACH":
        app_msg = p.speech.handle_text(
            f"{pending.callsign}, {callsign}, field in sight",
            freq_mhz=mhz,
        )
        app_txt = app_msg.message.text.lower()
        assert "unable" not in app_txt
        assert "expect" in app_txt and "approach" in app_txt
        assert "radar contact" not in app_txt or "expect" in app_txt
        # Inbound Approach must not sound like a departure substitute.
        assert "proceed as cleared" not in app_txt
        assert "continue as cleared" not in app_txt
        strip_in = flight_strip.get_strip(p.world)
        assert strip_in is not None and strip_in.leg == "inbound"
        twr_pending = handoff_seq.get_pending(p.world)
        assert twr_pending is not None and twr_pending.facility == "TOWER"
        assert twr_pending.airport_icao == icao
        assert twr.callsign.lower() in app_txt
        mhz = float(twr_pending.frequency_mhz)
        p.set_tuned_freq(mhz)
        land = p.speech.handle_text(
            f"{twr_pending.callsign}, {callsign}, request landing",
            freq_mhz=mhz,
        )
    else:
        land = p.speech.handle_text(
            f"{pending.callsign}, {callsign}, request landing",
            freq_mhz=mhz,
        )

    land_txt = land.message.text.lower()
    assert "unable" not in land_txt
    assert "cleared to land" in land_txt
    assert "takeoff" not in land_txt
    gnd = _ground_for(p, icao)
    assert gnd.callsign.lower() in land_txt
    gnd_pending = handoff_seq.get_pending(p.world)
    assert gnd_pending is not None and gnd_pending.facility == "GROUND"
    assert gnd_pending.airport_icao == icao

    gnd_mhz = float(gnd.frequency_mhz)
    p.set_tuned_freq(gnd_mhz)
    park = p.speech.handle_text(
        f"{gnd.callsign}, {callsign}, taxi to parking",
        freq_mhz=gnd_mhz,
    )
    assert "unable" not in park.message.text.lower()
    assert "parking" in park.message.text.lower()
    assert eng._state(callsign).phase == "taxi_in"
    return p


@pytest.mark.parametrize("icao", _MAJOR_ICAOS)
def test_major_field_rtb_approach_land(icao: str):
    _rtb_to_land(icao)


def test_ugsb_rtb_uses_approach_not_tower_skip():
    """UGSB has a real Approach station — RTB must not fall through to Tower."""
    p = Platform(kneeboard=False, callsign="Viper 11", aircraft_id="F-16C_50")
    app = _approach_for(p, "UGSB")
    assert app is not None
    assert app.callsign == "Batumi Approach"
    assert abs(float(app.frequency_mhz) - 124.425) < 1e-6
    _rtb_to_land("UGSB")
    # After park, strip dest stayed home; Approach was exercised inside helper.


def test_rtb_recovery_follows_strip_origin_not_platform_default():
    """Hardcoded Platform recovery_icao=UGSB must not steal home from UGTB."""
    p = _rtb_to_land("UGTB")
    strip = flight_strip.get_strip(p.world)
    assert strip is not None
    assert strip.origin_icao == "UGTB"
    assert strip.dest_icao == "UGTB"
    pending = handoff_seq.get_pending(p.world)
    assert pending is not None
    assert pending.airport_icao == "UGTB"
    assert pending.facility == "GROUND"


def test_approach_outbound_speaks_departure_not_inbound():
    """Approach as DEPARTURE substitute: outbound radar contact ≠ inbound expect-approach.

    Theater now has DEPARTURE for CLASS_D_FULL; force the substitute path by
    binding an outbound strip and contacting Approach directly (ladder unit
    test still covers Tower→APP when DEP is absent).
    """
    icao = "UGSS"
    callsign = "Viper 11"
    p = Platform(kneeboard=False, callsign=callsign)
    app = _approach_for(p, icao)
    assert app is not None

    eng = p.atc_by_icao[icao]
    _place_near(p, eng, callsign)
    flight_strip.set_strip(
        p.world,
        flight_strip.FlightStrip(origin_icao=icao, leg="outbound"),
    )
    handoff_seq.set_control_lane(p.world, "civil")
    handoff_seq.arm_pending(
        p.world,
        handoff_seq.HandoffTarget(
            facility="APPROACH",
            callsign=app.callsign,
            frequency_mhz=float(app.frequency_mhz),
            airport_icao=icao,
        ),
        from_facility="TOWER",
    )

    mhz = float(app.frequency_mhz)
    p.set_tuned_freq(mhz)
    out = p.speech.handle_text(
        f"{app.callsign}, {callsign}, radar contact",
        freq_mhz=mhz,
    )
    text = out.message.text.lower()
    assert "unable" not in text
    assert "radar contact" in text
    assert "proceed as cleared" in text or "continue as cleared" in text
    assert "expect" not in text
    assert "field in sight" not in text
    assert "contact tower when established" not in text

    strip = flight_strip.get_strip(p.world)
    assert strip is not None
    assert strip.leg == "outbound"
    assert strip.origin_icao == icao
    # Outbound Approach hands to Center like Departure.
    nxt = handoff_seq.get_pending(p.world)
    assert nxt is not None
    assert nxt.facility == "CENTER"
