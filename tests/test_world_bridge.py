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


def test_neutral_coalition_is_not_a_cas_target_or_awacs_hostile():
    """DCS CoalitionID 0 is neutral. A closer civilian must not steal the tank.

    Live Export sends mission statics and civilian traffic with coalition_id 0.
    Treating that as hostile makes JTAC bomb the static and AWACS task CAP on it.
    """
    world = WorldState()
    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1.0,
                "ownship": {
                    "name": "Colt_11",
                    "lat": 41.70,
                    "lon": 44.80,
                    "alt": 1000,
                    "heading_deg": 90,
                    "coalition_id": 2,
                    "on_ground": False,
                },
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
                        "id": "tent",
                        "name": "Civilian_tent",
                        "type": "5",
                        "lat": 41.701,
                        "lon": 44.801,
                        "alt": 510,
                        "coalition_id": 0,
                        "human": False,
                        "static": True,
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
                        "id": "civ",
                        "name": "Airliner_1",
                        "type": "1",
                        "lat": 41.71,
                        "lon": 44.82,
                        "alt": 3000,
                        "coalition_id": 0,
                        "human": False,
                    },
                    {
                        "id": "bandit",
                        "name": "MiG_1",
                        "type": "1",
                        "lat": 41.80,
                        "lon": 44.90,
                        "alt": 4000,
                        "coalition_id": 1,
                        "human": False,
                    },
                ],
            }
        )
    )
    sites = find_observer_sites(world, friendly_coalition=2, radius_nm=3.0)
    assert len(sites) == 1
    assert sites[0].target.name == "T72_1"
    assert sites[0].observer.name == "Scout_1"

    hostiles = {t.name for t in AWACSEngine(coalition_id=2)._hostile_tracks(world)}
    assert hostiles == {"MiG_1"}

    from awacs.director import MissionDirector

    director = MissionDirector(friendly_coalition=2)
    # No ground site in range of a fresh picture that is only the airliner:
    # neutral air must not become a CAP task.
    air_only = WorldState()
    air_only.ownship = world.ownship
    air_only.tracks = {
        "civ": world.tracks["civ"],
    }
    task = director.assign_on_checkin(air_only, callsign="Colt 11", aircraft_id="A-10C_2")
    assert task.kind == "hold"