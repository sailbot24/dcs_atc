"""DAP-15 rollout smoke: every Caucasus taxi network graphs to ATIS hold-short."""

import pytest

from atc.taxi_graph import TaxiNetwork
from charts.taxi_render import load_taxi_networks


def _airports() -> dict:
    return load_taxi_networks()["airports"]


@pytest.mark.parametrize("icao", sorted(_airports().keys()))
def test_every_airport_routes_apron_to_atis_hold_short(icao: str):
    raw = _airports()[icao]
    net = TaxiNetwork.from_airport_dict(raw)
    active = str(raw.get("active_runway") or net.active_runway)
    assert active, f"{icao}: missing active_runway"
    assert net.hold_short_for(active), f"{icao}: no hold-short for ATIS runway {active}"
    route = net.route_to_hold_short(active, start="apron")
    assert route is not None, f"{icao}: no path apron → hold-short {active}"
    assert route.node_path[0] == "apron"
    assert route.node_path[-1] == route.hold_short_node
    assert route.taxiway_names, f"{icao}: empty taxiway list for {active}"


@pytest.mark.parametrize("icao", sorted(_airports().keys()))
def test_every_airport_hold_shorts_attached(icao: str):
    raw = _airports()[icao]
    net = TaxiNetwork.from_airport_dict(raw)
    for rw, node in net.hold_shorts.items():
        assert net._adj.get(node), f"{icao}: hold-short {node} for {rw} not attached"
