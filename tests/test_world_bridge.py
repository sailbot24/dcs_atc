from pathlib import Path

from awacs.engine import AWACSEngine
from bridge.ingest import TelemetryIngest, TelemetryFrame
from jtac.observer import find_observer_sites
from world.state import WorldState


def test_replay_sample():
    sample = Path(__file__).resolve().parents[1] / "data" / "samples" / "telemetry_sample.jsonl"
    world = WorldState()
    ingest = TelemetryIngest(on_frame=world.apply_frame)
    frames = list(ingest.replay_file(sample, realtime=False))
    assert len(frames) == 3
    assert world.ownship is not None
    assert world.ownship.callsign
    assert len(world.tracks) >= 2


def test_clearance_lifecycle_on_identity_change():
    world = WorldState()
    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1,
                "ownship": {"name": "A", "group": "G1", "lat": 41.0, "lon": 41.0, "alt": 0, "heading_deg": 0},
                "units": [],
            }
        )
    )
    key1 = world.ownship.unit_key
    world.add_clearance(key1, "GROUND", "taxi", {"route": ["A"]})
    assert len(world.active_clearances(key1)) == 1
    world.force_respawn_identity()
    assert all(not c.active for c in world.clearances.values() if c.unit_key == key1)


def test_wstype_level_is_not_an_ownship_module():
    """Live LoGetSelfData.Type.level1 is 1 for every aircraft. That must not become the module."""
    world = WorldState()
    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1.0,
                "ownship": {
                    "name": "Colt 11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 10,
                    "type": "1",
                    "type_name": "1",
                },
                "units": [],
            }
        )
    )
    assert world.ownship is not None
    assert world.ownship.type_name is None

    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 2,
                "model_time": 2.0,
                "ownship": {
                    "name": "Colt 11",
                    "group": "G1",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 10,
                    "type": "1",
                    "type_name": "A-10C_2",
                },
                "units": [],
            }
        )
    )
    assert world.ownship.type_name == "A-10C_2"


def test_human_fallback_ignores_wstype_level():
    world = WorldState()
    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1.0,
                "ownship": None,
                "units": [
                    {
                        "id": "p1",
                        "name": "Colt_11",
                        "type": "1",
                        "lat": 42.1,
                        "lon": 42.2,
                        "alt": 20,
                        "human": True,
                        "coalition_id": 2,
                    }
                ],
            }
        )
    )
    assert world.ownship is not None
    assert world.ownship.callsign == "Colt 11"
    assert world.ownship.type_name is None


def test_ownship_fallback_from_human_unit():
    world = WorldState()
    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1.0,
                "ownship": None,
                "units": [
                    {
                        "id": "p1",
                        "name": "Colt_11",
                        "lat": 42.1,
                        "lon": 42.2,
                        "alt": 1000,
                        "heading_deg": 45,
                        "human": True,
                        "ai": False,
                        "born": True,
                        "coalition_id": 2,
                    }
                ],
            }
        )
    )
    assert world.ownship is not None
    assert world.ownship.callsign == "Colt 11"
    assert abs(world.ownship.lat - 42.1) < 1e-6
    assert abs(world.ownship.lon - 42.2) < 1e-6


def test_wstype_level_classifies_highland_armor_and_low_helo():
    """Tbilisi-elevation armor stays a CAS target; a low helo stays an air threat.

    type is wsType level1 from LoGetWorldObjects: 1 air, 2 ground, 4 weapon.
    """
    world = WorldState()
    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1.0,
                "units": [
                    {
                        "id": "scout",
                        "name": "Scout_1",
                        "type": "2",
                        "lat": 41.700,
                        "lon": 44.800,
                        "alt": 510,
                        "coalition_id": 2,
                        "human": False,
                    },
                    {
                        "id": "tank",
                        "name": "T72_1",
                        "type": "2",
                        "lat": 41.708,
                        "lon": 44.808,
                        "alt": 520,
                        "coalition_id": 1,
                        "human": False,
                    },
                    {
                        "id": "helo",
                        "name": "Mi8_1",
                        "type": "1",
                        "lat": 41.702,
                        "lon": 44.802,
                        "alt": 40,
                        "coalition_id": 1,
                        "human": False,
                    },
                    {
                        "id": "msl",
                        "name": "Missile_1",
                        "type": "4",
                        "lat": 41.701,
                        "lon": 44.801,
                        "alt": 30,
                        "coalition_id": 1,
                        "human": False,
                    },
                ],
            }
        )
    )
    by_name = {t.name: t for t in world.tracks.values()}
    assert by_name["Scout_1"].kind == "ground"
    assert by_name["T72_1"].kind == "ground"
    assert by_name["Mi8_1"].kind == "air"
    assert "Missile_1" not in by_name

    sites = find_observer_sites(world, friendly_coalition=2, radius_nm=3.0)
    assert len(sites) == 1
    assert sites[0].observer.name == "Scout_1"
    assert sites[0].target.name == "T72_1"

    hostiles = {t.name for t in AWACSEngine()._hostile_tracks(world)}
    assert hostiles == {"Mi8_1"}