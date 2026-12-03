"""Platform Ground taxi → ATIS hold-short for priority Caucasus fields (fixtures)."""

import pytest

from app.platform import Platform


# icao, ground_mhz, expected active runway token, expected taxiway names (active path)
_PRIORITY = [
    ("UGKO", 129.0, "07", ("charlie", "delta")),
    ("UGKS", 138.0, "09", ("bravo", "echo")),
    ("UGSK", 136.0, "07", ("alpha", "bravo")),
    ("UG27", 139.7, "13", ("foxtrot", "bravo")),
    ("UGSS", 127.7, "12", ("alpha", "bravo")),
]


@pytest.mark.parametrize("icao,gnd_mhz,runway,taxi_parts", _PRIORITY)
def test_priority_field_ground_taxi_to_hold_short(icao, gnd_mhz, runway, taxi_parts):
    p = Platform(kneeboard=False, callsign="Viper 11")
    eng = p.atc_by_icao[icao]
    assert eng.taxi_net is not None
    route = eng._route_for_runway(eng.active_runway)
    assert route
    assert eng.active_runway == runway or eng.active_runway.startswith(runway)

    p.set_tuned_freq(gnd_mhz)
    name = eng.airport_name.split("-")[0] if "-" in eng.airport_name else eng.airport_name
    # Use station callsign style: "{Airport} Ground"
    out = p.speech.handle_text(
        f"{name} Ground, Viper 11, request taxi",
        freq_mhz=gnd_mhz,
    )
    text = out.message.text.lower()
    assert "hold short" in text
    for part in taxi_parts:
        assert part in text, f"{icao}: missing taxiway {part} in {out.message.text}"
    assert runway.lower() in text or eng.active_runway.lower() in text
    assert "tower" in text
    assert out.message.clearance and out.message.clearance.hold_short
    assert out.message.facts and out.message.facts.get("template_key") == "taxi"
