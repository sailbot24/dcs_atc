"""UGTB Tbilisi-Lochini ground taxi graph (Gavin test mission) — fixtures only."""

from atc.engine import ATCEngine
from atc.taxi_graph import TaxiNetwork
from charts.taxi_render import load_taxi_networks
from radio.contracts import Intent, IntentName
from radio.router import Station
from world.state import WorldState

from app.platform import Platform


def _ugtB_net() -> dict:
    return load_taxi_networks()["airports"]["UGTB"]


def test_ugtB_graph_attaches_orphan_hold_shorts():
    net = TaxiNetwork.from_airport_dict(_ugtB_net())
    assert net.hold_short_for("13R") == "hs_13R"
    assert net.hold_short_for("31L") == "hs_31L"
    assert net._adj["hs_13R"]
    assert net._adj["hs_31L"]


def test_ugtB_apron_to_runway_13R_hold_short():
    net = TaxiNetwork.from_airport_dict(_ugtB_net())
    route = net.route_to_hold_short("13R", start="apron")
    assert route is not None
    assert route.hold_short_node == "hs_13R"
    assert route.node_path[0] == "apron"
    assert route.node_path[-1] == "hs_13R"
    assert list(route.taxiway_names) == ["Bravo", "Charlie"]


def test_ugtB_apron_to_runway_31L_shortest_path():
    net = TaxiNetwork.from_airport_dict(_ugtB_net())
    route = net.route_to_hold_short("31L", start="apron")
    assert route is not None
    assert route.hold_short_node == "hs_31L"
    assert route.node_path[-1] == "hs_31L"
    # Delta→Alpha is shorter than Bravo→Alpha (Batumi Whiskey pattern)
    assert list(route.taxiway_names) == ["Delta", "Alpha"]


def test_ugtB_engine_binds_atis_active_and_graph_route():
    net = _ugtB_net()
    gnd = Station("Tbilisi Ground", "GROUND", 137.7, "atc", "UGTB")
    eng = ATCEngine(
        airport_icao="UGTB",
        airport_name="Tbilisi-Lochini",
        active_runway="13R",
        taxi_routes=dict(net["routes"]),
        taxi_network=net,
        tower_name="Tbilisi Tower",
        tower_freq=138.2,
        stations=[gnd],
    )
    assert eng._route_for_runway("13R") == ["Bravo", "Charlie"]
    eng.set_active_runway("31L")
    assert eng._route_for_runway("31L") == ["Delta", "Alpha"]

    eng.set_active_runway("13R")
    world = WorldState()
    msg = eng.handle(
        Intent(name=IntentName.REQUEST_TAXI, callsign="Viper 11", transcript="request taxi"),
        world,
        gnd,
    )
    text = msg.text.lower()
    assert "bravo" in text
    assert "charlie" in text
    assert "13R" in msg.text or "13r" in text
    assert "hold short" in text
    st = eng._state("Viper 11")
    assert st.runway == "13R"
    assert st.taxi_route == ["Bravo", "Charlie"]


def test_ugtB_platform_ground_taxi_to_hold_short():
    p = Platform(kneeboard=False, callsign="Viper 11")
    eng = p.atc_by_icao["UGTB"]
    assert eng.taxi_net is not None
    assert eng._route_for_runway(eng.active_runway) == ["Bravo", "Charlie"]

    p.set_tuned_freq(137.7)
    out = p.speech.handle_text("Tbilisi Ground, Viper 11, request taxi", freq_mhz=137.7)
    text = out.message.text.lower()
    assert "hold short" in text
    assert "bravo" in text
    assert "charlie" in text
    assert "13R" in out.message.text or "13r" in text
    assert "138.200" in out.message.text or "138.2" in out.message.text
    assert "tower" in text
    assert out.message.facts and out.message.facts.get("template_key") == "taxi"
