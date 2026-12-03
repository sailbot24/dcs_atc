"""Fixture tests for graph taxi routing (no live DCS)."""

from atc.engine import ATCEngine
from atc.taxi_graph import TaxiNetwork
from charts.taxi_render import load_taxi_networks
from radio.contracts import Intent, IntentName
from radio.router import Station
from world.state import WorldState


def _batumi_net() -> dict:
    return load_taxi_networks()["airports"]["UGSB"]


def test_batumi_graph_attaches_orphan_hold_shorts():
    net = TaxiNetwork.from_airport_dict(_batumi_net())
    assert net.hold_short_for("13") == "hs_13"
    assert net.hold_short_for("31") == "hs_31"
    # Orphans must be reachable from apron
    assert net._adj["hs_13"]
    assert net._adj["hs_31"]


def test_batumi_apron_to_runway_13_hold_short():
    net = TaxiNetwork.from_airport_dict(_batumi_net())
    route = net.route_to_hold_short("13", start="apron")
    assert route is not None
    assert route.hold_short_node == "hs_13"
    assert route.node_path[0] == "apron"
    assert route.node_path[-1] == "hs_13"
    assert list(route.taxiway_names) == ["Bravo", "Charlie"]


def test_batumi_apron_to_runway_31_shortest_path():
    net = TaxiNetwork.from_airport_dict(_batumi_net())
    route = net.route_to_hold_short("31", start="apron")
    assert route is not None
    assert route.hold_short_node == "hs_31"
    assert route.node_path[-1] == "hs_31"
    # Whiskey→Delta is shorter than Bravo→Delta on this diagram
    assert list(route.taxiway_names) == ["Whiskey", "Delta"]


def test_nearest_node_from_diagram_xy():
    net = TaxiNetwork.from_airport_dict(_batumi_net())
    # Near apron blob
    assert net.nearest_node(0.5, 0.72) == "apron"
    start = net.nearest_node(0.49, 0.70)
    route = net.route_to_hold_short("13", start=start)
    assert route is not None
    assert "Charlie" in route.taxiway_names


def test_engine_uses_graph_for_atis_active_runway():
    net = _batumi_net()
    eng = ATCEngine(
        airport_icao="UGSB",
        airport_name="Batumi",
        active_runway="13",
        taxi_routes=dict(net["routes"]),
        taxi_network=net,
        tower_name="Batumi Tower",
        tower_freq=131.0,
    )
    assert eng._route_for_runway("13") == ["Bravo", "Charlie"]
    eng.set_active_runway("31")
    assert eng.active_runway == "31"
    assert eng._route_for_runway("31") == ["Whiskey", "Delta"]


def test_engine_taxi_clearance_binds_atis_runway_and_graph_route():
    net = _batumi_net()
    gnd = Station("Batumi Ground", "GROUND", 130.0, "atc", "UGSB")
    eng = ATCEngine(
        airport_icao="UGSB",
        airport_name="Batumi",
        active_runway="13",
        taxi_routes=dict(net["routes"]),
        taxi_network=net,
        tower_name="Batumi Tower",
        tower_freq=131.0,
        stations=[gnd],
    )
    world = WorldState()
    msg = eng.handle(
        Intent(name=IntentName.REQUEST_TAXI, callsign="Viper 11", transcript="request taxi"),
        world,
        gnd,
    )
    text = msg.text.lower()
    assert "bravo" in text
    assert "charlie" in text
    assert "13" in msg.text
    st = eng._state("Viper 11")
    assert st.runway == "13"
    assert st.taxi_route == ["Bravo", "Charlie"]


def test_graph_fallback_to_canned_when_no_hold_short():
    sparse = {
        "icao": "TEST",
        "active_runway": "09",
        "nodes": {"apron": [0.5, 0.7], "mid": [0.5, 0.4]},
        "segments": [{"from": "apron", "to": "mid", "name": "Alpha"}],
        "hold_shorts": [],
        "routes": {"to_runway_09": ["Alpha", "Bravo"]},
    }
    eng = ATCEngine(
        airport_icao="TEST",
        airport_name="Test",
        active_runway="09",
        taxi_routes=dict(sparse["routes"]),
        taxi_network=sparse,
    )
    assert eng._route_for_runway("09") == ["Alpha", "Bravo"]
