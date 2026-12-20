"""RTB recovery follows flight-strip origin, not hardcoded Batumi."""

from app.platform import Platform
from bridge.ingest import TelemetryFrame
from radio import handoff as handoff_seq
from world.state import Ownship


def _depart_to_overlord(icao: str, callsign: str = "Viper 11") -> Platform:
    p = Platform(kneeboard=False, callsign=callsign, aircraft_id="F-16C_50")
    eng = p.atc_by_icao[icao]
    gnd = next(
        s
        for s in p.router.stations
        if s.facility.upper() == "GROUND" and s.airport_icao == icao
    )
    twr = next(
        s
        for s in p.router.stations
        if s.facility.upper() == "TOWER" and s.airport_icao == icao
    )
    p.world.ownship = Ownship(
        unit_key="u1",
        callsign=callsign,
        lat=float(eng.airport_lat) + 0.001,
        lon=float(eng.airport_lon),
        on_ground=True,
    )
    p.set_tuned_freq(float(gnd.frequency_mhz))
    p.speech.handle_text(
        f"{gnd.callsign}, {callsign}, request taxi",
        freq_mhz=float(gnd.frequency_mhz),
    )
    p.speech.handle_text(
        f"{gnd.callsign}, {callsign}, holding short",
        freq_mhz=float(gnd.frequency_mhz),
    )
    p.set_tuned_freq(float(twr.frequency_mhz))
    p.speech.handle_text(
        f"{twr.callsign}, {callsign}, ready for takeoff",
        freq_mhz=float(twr.frequency_mhz),
    )
    pending = handoff_seq.get_pending(p.world)
    assert pending is not None and pending.facility == "DEPARTURE"
    p.set_tuned_freq(float(pending.frequency_mhz))
    p.speech.handle_text(
        f"{pending.callsign}, {callsign}, radar contact",
        freq_mhz=float(pending.frequency_mhz),
    )
    return p


def test_rtb_from_ugtB_recovers_to_tbilisi_not_batumi():
    p = _depart_to_overlord("UGTB")
    assert p.awacs.recovery_icao == "UGSB"  # theater default still set
    eng = p.atc_by_icao["UGTB"]
    own = {
        "name": "Viper_11",
        "lat": float(eng.airport_lat) + 0.1,
        "lon": float(eng.airport_lon) + 0.1,
        "alt": 6000,
        "heading_deg": 90,
        "type": "F-16C_50",
        "coalition_id": 2,
        "on_ground": False,
    }
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 10.0,
                "ownship": own,
                "fuel": {"fuel_kg": 400},
                "payload": {"stations": [{"name": "AIM-120C"}]},
                "units": [],
            }
        )
    )
    p.set_tuned_freq(251.0)
    out = p.speech.handle_text("Overlord, Viper 11 checking in", freq_mhz=251.0)
    assert p.awacs.director.active_task is not None
    assert p.awacs.director.active_task.kind == "rtb"
    assert "rtb" in out.message.text.lower() or "bingo" in out.message.text.lower()
    pending = handoff_seq.get_pending(p.world)
    assert pending is not None
    assert pending.airport_icao == "UGTB"
    assert pending.facility == "APPROACH"
    assert "Tbilisi" in pending.callsign
    assert "Batumi" not in pending.callsign
