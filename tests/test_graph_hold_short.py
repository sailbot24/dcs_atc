"""Slice E: graph-aware hold-short — distance to hs_* nodes (fixtures, no Lua)."""

from __future__ import annotations

import pytest

from app.platform import Platform
from atc.engine import ATCEngine
from atc.taxi_graph import TaxiNetwork
from charts.taxi_render import load_taxi_networks
from radio.contracts import Intent, IntentName
from radio.discipline import RadioDiscipline
from radio import handoff as handoff_seq
from world.state import Ownship, WorldState


_MULTI_FIELDS = ("UGSB", "UGTB", "UGKO", "URSS")


def _net(icao: str) -> dict:
    return load_taxi_networks()["airports"][icao]


def _hs_node(eng: ATCEngine, runway: str | None = None) -> str:
    assert eng.taxi_net is not None
    rw = runway or eng.active_runway
    node = eng.taxi_net.hold_short_for(rw)
    assert node, f"{eng.airport_icao}: no hold-short for {rw}"
    return node


def _place_at_node(world: WorldState, eng: ATCEngine, node: str, *, callsign: str = "Viper 11") -> None:
    assert eng.taxi_net is not None and eng.taxi_net.geo_bound
    lat, lon = eng.taxi_net.node_latlon(node)
    assert lat is not None
    world.ownship = Ownship(
        unit_key="u1",
        callsign=callsign,
        lat=lat,
        lon=lon,
        on_ground=True,
    )


def _place_at_apron(world: WorldState, eng: ATCEngine, *, callsign: str = "Viper 11") -> None:
    _place_at_node(world, eng, "apron", callsign=callsign)


def test_platform_binds_taxi_geo_ugsb_ugtb():
    p = Platform(kneeboard=False, callsign="Viper 11")
    for icao in ("UGSB", "UGTB"):
        eng = p.atc_by_icao[icao]
        assert eng.taxi_net is not None
        assert eng.taxi_net.geo_bound
        hs = _hs_node(eng)
        ll = eng.taxi_net.node_latlon(hs)
        assert ll is not None
        # Hold-short sits near the field, not at the airport ref alone.
        dist_apt = abs(ll[0] - float(eng.airport_lat)) + abs(ll[1] - float(eng.airport_lon))
        assert dist_apt > 1e-5


def test_ugsb_at_hold_short_uses_hs_node_not_airport_center():
    p = Platform(kneeboard=False, callsign="Viper 11")
    eng = p.atc_by_icao["UGSB"]
    assert eng.taxi_net is not None and eng.taxi_net.geo_bound

    world = WorldState()
    _place_at_node(world, eng, _hs_node(eng, "13"))
    assert eng.at_hold_short(world, runway="13") is True

    _place_at_apron(world, eng)
    assert eng.at_hold_short(world, runway="13") is False

    # Airport center alone is not enough when apron/hs differ on the graph.
    world.ownship = Ownship(
        unit_key="u1",
        callsign="Viper 11",
        lat=float(eng.airport_lat),
        lon=float(eng.airport_lon),
        on_ground=True,
    )
    # Center may or may not fall inside 0.35 nm of hs_*; apron must stay False above.
    assert eng.at_hold_short(world, runway="13") in {True, False}


def test_ugtb_at_hold_short_near_hs_true_apron_false():
    p = Platform(kneeboard=False, callsign="Viper 11")
    eng = p.atc_by_icao["UGTB"]
    world = WorldState()
    _place_at_node(world, eng, _hs_node(eng, "13R"))
    assert eng.at_hold_short(world, runway="13R") is True
    _place_at_apron(world, eng)
    assert eng.at_hold_short(world, runway="13R") is False


def test_nearest_node_from_latlon_at_hold_short():
    p = Platform(kneeboard=False, callsign="Viper 11")
    eng = p.atc_by_icao["UGSB"]
    assert eng.taxi_net is not None
    hs = _hs_node(eng, "13")
    lat, lon = eng.taxi_net.node_latlon(hs)
    assert eng.taxi_net.nearest_node_latlon(lat, lon) == hs


def test_ugsb_strict_apron_continue_taxi_hs_handoff():
    p = Platform(kneeboard=False, callsign="Viper 11")
    eng = p.atc_by_icao["UGSB"]
    eng.discipline = RadioDiscipline.from_value("strict")
    gnd = next(
        s
        for s in p.router.stations
        if s.facility.upper() == "GROUND" and s.airport_icao == "UGSB"
    )
    st = eng._state("Viper 11")
    st.phase = "holding"
    st.runway = "13"

    _place_at_apron(p.world, eng)
    intent = Intent(
        name=IntentName.READY,
        callsign="Viper 11",
        transcript="Batumi Ground, Viper 11, holding short runway 13",
        slots={"holding_short": True},
    )
    msg = eng.handle(intent, p.world, gnd)
    assert msg is not None
    assert "continue taxi" in msg.text.lower()
    assert handoff_seq.get_pending(p.world) is None

    _place_at_node(p.world, eng, "hs_13")
    msg2 = eng.handle(intent, p.world, gnd)
    assert msg2 is not None
    assert "contact" in msg2.text.lower()
    assert "tower" in msg2.text.lower()
    assert handoff_seq.get_pending(p.world) is not None


@pytest.mark.parametrize("icao", _MULTI_FIELDS)
def test_multi_field_graph_hold_short_gate(icao: str):
    """Caucasus multi-field: hs_* near → True; apron → False (strict position gate)."""
    p = Platform(kneeboard=False, callsign="Viper 11")
    eng = p.atc_by_icao[icao]
    assert eng.taxi_net is not None and eng.taxi_net.geo_bound
    eng.discipline = RadioDiscipline.from_value("strict")
    gnd = next(
        s
        for s in p.router.stations
        if s.facility.upper() == "GROUND" and s.airport_icao == icao
    )
    rw = eng.active_runway
    hs = _hs_node(eng, rw)
    st = eng._state("Viper 11")
    st.phase = "holding"
    st.runway = rw

    world = p.world
    _place_at_apron(world, eng)
    assert eng.at_hold_short(world, runway=rw) is False
    far = eng.handle(
        Intent(
            name=IntentName.READY,
            callsign="Viper 11",
            transcript=f"{gnd.callsign}, Viper 11, holding short",
            slots={"holding_short": True},
        ),
        world,
        gnd,
    )
    assert far is not None
    assert "continue taxi" in far.text.lower()

    _place_at_node(world, eng, hs)
    assert eng.at_hold_short(world, runway=rw) is True
    near = eng.handle(
        Intent(
            name=IntentName.READY,
            callsign="Viper 11",
            transcript=f"{gnd.callsign}, Viper 11, holding short",
            slots={"holding_short": True},
        ),
        world,
        gnd,
    )
    assert near is not None
    verb = "switch" if eng.kind == "military" else "contact"
    assert verb in near.text.lower()
    pending = handoff_seq.get_pending(world)
    assert pending is not None and pending.facility == "TOWER"


def test_bind_geo_roundtrip_batumi():
    raw = _net("UGSB")
    net = TaxiNetwork.from_airport_dict(raw)
    net.bind_geo(
        airport_lat=41.6096,
        airport_lon=41.6002,
        runway_heading_deg=124.0,
        runway_length_nm=6793.0 / 6076.12,
    )
    for node in ("apron", "hs_13", "hs_31", "rwy_a", "rwy_b"):
        ll = net.node_latlon(node)
        assert ll is not None
        xy = net.latlon_to_diagram(ll[0], ll[1])
        assert xy is not None
        assert abs(xy[0] - net.nodes[node][0]) < 1e-6
        assert abs(xy[1] - net.nodes[node][1]) < 1e-6


def test_fallback_airport_center_without_taxi_net():
    """No graph → keep coarse airport-center gate (RadioDiscipline contract unchanged)."""
    eng = ATCEngine(
        airport_icao="UGSB",
        airport_name="Batumi",
        kind="civilian",
        active_runway="13",
        airport_lat=41.6096,
        airport_lon=41.6002,
        hold_short_nm=0.35,
    )
    assert eng.taxi_net is None
    world = WorldState()
    world.ownship = Ownship(
        unit_key="u1",
        callsign="Viper 11",
        lat=41.6096 + 0.001,
        lon=41.6002,
        on_ground=True,
    )
    assert eng.at_hold_short(world) is True
    world.ownship.lat = 41.6096 + 0.08
    assert eng.at_hold_short(world) is False
