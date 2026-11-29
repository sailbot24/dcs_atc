import json
from pathlib import Path

from dtc.export import A10, HORNET, VIPER, export_package, export_theway
from dtc.package import build_cas_waypoints
from dtc.projection import latlon_to_map
from jtac.coords import latlon_to_utm


def test_projection_caucasus_batumi_ballpark():
    x, y = latlon_to_map("Caucasus", 41.6103, 41.5997)
    # Should be finite map meters near Batumi
    assert abs(x) < 1e7 and abs(y) < 1e7


def test_build_and_export_hornet_theway(tmp_path: Path):
    package = {
        "id": "steel",
        "name": "Steel CAS",
        "ip_name": "IP Steel",
        "ip": {"lat": 41.62, "lon": 41.70},
        "tasking_callsign": "Facet",
        "terminal_callsign": "Pointer",
    }
    wps, meta = build_cas_waypoints(
        package=package,
        target_lat=41.65,
        target_lon=41.72,
        target_elev_ft=279,
        theater="Caucasus",
        include_hold=True,
    )
    roles = [w.role for w in wps]
    assert roles[:4] == ["IP", "HA", "TGT", "EGR"]

    tw = json.loads(export_theway(wps))
    assert tw[0]["name"] == "IP"
    assert "lat" in tw[0] and "long" in tw[0]

    files = export_package(wps, meta, aircraft=HORNET, theater="Caucasus")
    assert any(name.endswith(".dtc") for name in files)
    assert any(name.endswith(".tw") for name in files)
    dtc = json.loads(next(v for k, v in files.items() if k.endswith(".dtc")))
    assert dtc["type"] == HORNET
    assert dtc["data"]["WYPT"]["NAV_PTS"]

    viper_files = export_package(wps, meta, aircraft=VIPER, theater="Caucasus")
    viper = json.loads(next(v for k, v in viper_files.items() if k.endswith(".dtc")))
    assert viper["type"] == VIPER
    assert len(viper["data"]["MPD"]["NAV_PTS"]) == len(wps)


def test_aircraft_catalog_drives_selection():
    from dtc.aircraft import get_aircraft, list_aircraft

    jets = list_aircraft()
    assert len(jets) >= 3
    a10 = get_aircraft(A10)
    assert a10 is not None
    assert a10["load_method"] == "theway_spi"
    assert "SPI" in " ".join(a10["cockpit_steps"])


def test_a10_bundle_has_theway_and_utm_card():
    package = {
        "id": "steel",
        "name": "Steel CAS",
        "ip_name": "IP Steel",
        "ip": {"lat": 41.62, "lon": 41.70},
        "mark": "laser",
        "laser_code": "1688",
        "terminal_callsign": "Pointer",
    }
    wps, meta = build_cas_waypoints(
        package=package,
        target_lat=41.65,
        target_lon=41.72,
        target_elev_ft=279,
        theater="Caucasus",
    )
    files = export_package(wps, meta, aircraft=A10, theater="Caucasus")
    assert any(k.endswith("theway.tw") for k in files)
    card = next(v for k, v in files.items() if k.endswith("a10-cdu-card.txt"))
    assert "UTM" in card and "SPI" in card and "1688" in card
    marks = json.loads(next(v for k, v in files.items() if k.endswith("a10-markpoints.json")))
    assert any(m.get("spi_candidate") for m in marks["markpoints"])
    utm = latlon_to_utm(41.65, 41.72)
    assert utm.zone >= 1
