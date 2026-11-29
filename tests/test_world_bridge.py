from pathlib import Path

from bridge.ingest import TelemetryIngest, TelemetryFrame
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