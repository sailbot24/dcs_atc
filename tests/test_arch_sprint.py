from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.control import SESSION
from app.platform import Platform
from app.web_server import app
from awacs.director import MissionDirector
from bridge.ingest import TelemetryFrame
from bridge.install import BRIDGE_VERSION, ensure_bridge, installed_bridge_version
from mission.capability import classify_payload_stations, merge_capability
from radio.discipline import DisciplineMode, RadioDiscipline
from radio.facts import RadioFacts
from speech.nlu import IntentParser
from speech.voice_render import RemoteLlmVoiceRenderer, TemplateVoiceRenderer
from world.state import WorldState


def test_ensure_bridge_version(tmp_path: Path):
    sg = tmp_path / "Saved Games"
    (sg / "DCS").mkdir(parents=True)
    first = ensure_bridge("DCS", saved_games=sg)
    assert first["updated"] is True
    assert installed_bridge_version("DCS", saved_games=sg) == BRIDGE_VERSION
    assert (sg / "DCS" / "Scripts" / "DCS-ATC" / "VERSION").exists()
    # Stale version forces refresh
    (sg / "DCS" / "Scripts" / "DCS-ATC" / "VERSION").write_text("0.0.1\n", encoding="utf-8")
    second = ensure_bridge("DCS", saved_games=sg)
    assert second["updated"] is True
    assert second["previous_version"] == "0.0.1"
    third = ensure_bridge("DCS", saved_games=sg)
    assert third["updated"] is False


def test_discipline_modes():
    soft = RadioDiscipline.from_value("lenient")
    assert soft.allow_phase_jump()
    assert soft.checkin_slots_optional()
    hard = RadioDiscipline.from_value("strict")
    assert hard.require_readback()
    assert hard.require_checkin_slots()
    assert hard.enforce_phase()
    assert RadioDiscipline.from_value("nope").mode == DisciplineMode.LENIENT


def test_template_voice_must_include():
    r = TemplateVoiceRenderer(seed=1)
    facts = RadioFacts(
        facility="Overlord",
        callsign="Colt 11",
        template_key="task_cap",
        style="mil_us",
        fallback_text="Colt 11, Overlord, tasking CAP. Hostile BRAA 090, 20, angels 15, hot.",
        slots={
            "template_facility": "AWACS",
            "bearing": "090",
            "range_nm": 20,
            "angels": 15,
            "aspect": "hot",
        },
        must_include=["090", "BRAA"],
    )
    text = r.render(facts)
    assert "090" in text
    assert "Colt 11" in text


def test_remote_llm_falls_back_when_disabled():
    base = TemplateVoiceRenderer(seed=0)
    remote = RemoteLlmVoiceRenderer(fallback=base, enabled=False, url="")
    facts = RadioFacts(
        facility="Overlord",
        callsign="Colt 11",
        fallback_text="Colt 11, Overlord, go ahead.",
        template_key="go_ahead",
        slots={"template_facility": "AWACS"},
    )
    assert remote.render(facts)


def test_fuel_weapons_merge_jet_wins():
    cap = merge_capability(
        aircraft_id="A-10C_2",
        jet_fuel_kg=2200.0,
        jet_weapons_tag="ag",
        jet_weapons_detail=["GBU-12"],
        spoken_slots={"fuel_kg": 900.0, "weapons": "4 AIM-120", "playtime_min": 40},
    )
    assert cap.fuel_kg == 2200.0
    assert cap.fuel_source == "jet"
    assert cap.weapons_tag == "ag"
    assert cap.weapons_source == "jet"
    assert any("spoken fuel" in n for n in cap.mismatch_notes)


def test_live_wstype_stations_are_not_all_air_to_ground():
    """LoGetPayloadInfo stores weapon as {level1..4}, not a display name."""
    aim120 = {"name": {"level1": 4, "level2": 4, "level3": 7, "level4": 24}, "count": 2}
    gbu = {"level1": 4, "level2": 5, "level3": 36, "level4": 11, "name": "GBU-12"}
    tank = {"name": {"level1": 1, "level2": 3, "level3": 43, "level4": 2}, "count": 1}
    assert classify_payload_stations([aim120, tank]) == ("aa", ["aa"])
    tag, details = classify_payload_stations([aim120, gbu])
    assert tag == "mixed"
    assert "GBU-12" in details
    assert classify_payload_stations([{"name": "AIM-120C"}])[0] == "aa"
    assert classify_payload_stations([{"name": "GBU-12"}])[0] == "ag"


def test_fighter_aim120_wstype_stays_cap_with_jtac_picture():
    """A live AIM-120 table must not be scored as bombs and steal the CAP."""
    world = WorldState()
    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1,
                "ownship": {
                    "name": "Viper_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 6000,
                    "heading_deg": 90,
                    "type": "F-16C_50",
                    "coalition_id": 2,
                    "on_ground": False,
                },
                "fuel": {"fuel_kg": 3000},
                "payload": {
                    "stations": [
                        {"name": {"level1": 4, "level2": 4, "level3": 7, "level4": 24}, "count": 4},
                        {"name": {"level1": 1, "level2": 3, "level3": 43, "level4": 2}, "count": 2},
                    ]
                },
                "units": [
                    {
                        "id": "bandit",
                        "name": "MiG_1",
                        "type": "1",
                        "lat": 42.28,
                        "lon": 41.60,
                        "alt": 8000,
                        "heading_deg": 180,
                        "human": False,
                        "coalition_id": 1,
                    },
                    {
                        "id": "obs1",
                        "name": "Scout_1",
                        "type": "2",
                        "lat": 41.62,
                        "lon": 41.605,
                        "alt": 40,
                        "heading_deg": 0,
                        "human": False,
                        "coalition_id": 2,
                    },
                    {
                        "id": "tgt1",
                        "name": "T72_1",
                        "type": "2",
                        "lat": 41.628,
                        "lon": 41.612,
                        "alt": 50,
                        "heading_deg": 0,
                        "human": False,
                        "coalition_id": 1,
                    },
                ],
            }
        )
    )
    assert world.ownship is not None
    assert world.ownship.weapons_tag == "aa"
    director = MissionDirector(friendly_coalition=2)
    task = director.assign_on_checkin(world, callsign="Viper 11", aircraft_id="F-16C_50")
    assert task.kind == "cap"


def test_fuel_spoken_when_no_jet():
    cap = merge_capability(
        aircraft_id="F-16C_50",
        spoken_slots={"fuel_lbs": 4000, "weapons": "2 AIM-120", "playtime_min": 25},
    )
    assert cap.fuel_source == "spoken"
    assert cap.fuel_kg is not None
    assert abs(cap.fuel_kg - 4000 * 0.453592) < 1.0
    assert cap.weapons_tag == "aa"
    assert cap.playtime_min == 25


def test_ownship_fuel_from_frame():
    world = WorldState()
    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1,
                "ownship": {
                    "name": "Colt_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 100,
                    "heading_deg": 90,
                    "type": "A-10C_2",
                    "coalition_id": 2,
                },
                "fuel": {"fuel_kg": 2100, "fuel_internal_kg": 1800, "fuel_external_kg": 300, "fuel_source": "engine"},
                "payload": {
                    "stations": [{"name": "GBU-12", "CLSID": "GBU-12"}],
                    "weapons_source": "payload",
                },
                "units": [],
            }
        )
    )
    assert world.ownship is not None
    assert world.ownship.fuel_kg == 2100
    assert world.ownship.weapons_tag == "ag"


def test_atc_takeoff_handoff_awacs():
    """Military airport Tower takeoff hands to AWACS (airport kind gate)."""
    p = Platform(theater="caucasus", callsign="Colt 11", aircraft_id="A-10C_2", kneeboard=False)
    st = next(s for s in p.router.stations if s.facility.upper() == "TOWER" and (s.airport_icao or "") == "UGKS")
    msg = p.speech.handle_text("Colt 11 ready for takeoff", freq_mhz=st.frequency_mhz)
    assert "Overlord" in msg.message.text
    assert "251.000" in msg.message.text or "251" in msg.message.text
    assert msg.message.facts is not None


def test_atc_takeoff_handoff_departure_civilian():
    """Civilian airport Tower takeoff hands to Departure, not Overlord."""
    p = Platform(theater="caucasus", callsign="Viper 11", kneeboard=False)
    st = next(s for s in p.router.stations if s.facility.upper() == "TOWER" and (s.airport_icao or "") == "UGSB")
    msg = p.speech.handle_text("Viper 11 ready for takeoff", freq_mhz=st.frequency_mhz)
    assert "cleared for takeoff" in msg.message.text.lower()
    assert "Batumi Departure" in msg.message.text
    assert "128.500" in msg.message.text
    assert "Overlord" not in msg.message.text
    assert p.world.control_lane == "civil"


def test_awacs_director_cas_vs_cap():
    world = WorldState()
    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1,
                "ownship": {
                    "name": "Colt_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 2000,
                    "heading_deg": 90,
                    "type": "A-10C_2",
                    "coalition_id": 2,
                    "on_ground": False,
                },
                "fuel": {"fuel_kg": 2500},
                "payload": {"stations": [{"name": "GBU-12"}]},
                "units": [
                    {
                        "id": "obs1",
                        "name": "Scout_1",
                        "lat": 41.648,
                        "lon": 41.71,
                        "alt": 40,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 2,
                    },
                    {
                        "id": "tgt1",
                        "name": "T72_1",
                        "lat": 41.65,
                        "lon": 41.72,
                        "alt": 85,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 1,
                    },
                ],
            }
        )
    )
    director = MissionDirector(friendly_coalition=2, jtac_freq_mhz=249.5)
    task = director.assign_on_checkin(world, callsign="Colt 11", aircraft_id="A-10C_2")
    assert task.kind == "cas"
    assert task.observer_site is not None

    # Fighter + air threat prefers CAP
    world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 2,
                "model_time": 2,
                "ownship": {
                    "name": "Viper_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 6000,
                    "heading_deg": 90,
                    "type": "F-16C_50",
                    "coalition_id": 2,
                    "on_ground": False,
                },
                "fuel": {"fuel_kg": 3000},
                "payload": {"stations": [{"name": "AIM-120C"}]},
                "units": [
                    {
                        "id": "bandit",
                        "name": "MiG_1",
                        "lat": 41.80,
                        "lon": 41.90,
                        "alt": 7000,
                        "heading_deg": 180,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 1,
                    }
                ],
            }
        )
    )
    task2 = director.assign_on_checkin(world, callsign="Viper 11", aircraft_id="F-16C_50")
    assert task2.kind == "cap"


def test_set_aircraft_fighter_checkin_tasks_cap_not_cas():
    """Switching off the default A-10 must update AWACS role before check-in."""
    p = Platform(theater="caucasus", callsign="Viper 11", aircraft_id="A-10C_2", kneeboard=False)
    assert p.awacs.aircraft_id == "A-10C_2"
    p.set_aircraft("F-16C_50")
    assert p.awacs.aircraft_id == "F-16C_50"
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1,
                "ownship": {
                    "name": "Viper_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 6000,
                    "heading_deg": 90,
                    "type": "F-16C_50",
                    "coalition_id": 2,
                    "on_ground": False,
                },
                "fuel": {"fuel_kg": 3000},
                "payload": {"stations": [{"name": "AIM-120C"}]},
                "units": [
                    {
                        "id": "obs1",
                        "name": "Scout_1",
                        "lat": 41.648,
                        "lon": 41.71,
                        "alt": 40,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 2,
                    },
                    {
                        "id": "tgt1",
                        "name": "T72_1",
                        "lat": 41.65,
                        "lon": 41.72,
                        "alt": 85,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 1,
                    },
                    {
                        "id": "bandit",
                        "name": "MiG_1",
                        "lat": 41.80,
                        "lon": 41.90,
                        "alt": 7000,
                        "heading_deg": 180,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 1,
                        "type": "1",
                    },
                ],
            }
        )
    )
    msg = p.speech.handle_text("Overlord, Viper 11, checking in", freq_mhz=251.0)
    assert p.awacs.director.active_task is not None
    assert p.awacs.director.active_task.kind == "cap"
    assert "cas" not in msg.message.text.lower()


def test_full_f16_fraction_fuel_does_not_bingo_rtb():
    """Live F-16 LoGetEngineInfo fuel is a 0–1 fraction. 1.0 must not task RTB."""
    p = Platform(theater="caucasus", callsign="Viper 11", aircraft_id="F-16C_50", kneeboard=False)
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1,
                "ownship": {
                    "name": "Viper_11",
                    "lat": 41.70,
                    "lon": 41.80,
                    "alt": 6000,
                    "heading_deg": 90,
                    "type": "F-16C_50",
                    "type_name": "F-16C_50",
                    "coalition_id": 2,
                    "on_ground": False,
                },
                "fuel": {
                    "fuel_kg": 1.0,
                    "fuel_internal_kg": 1.0,
                    "fuel_external_kg": 0.0,
                    "fuel_source": "engine",
                },
                "payload": {"stations": [{"name": "AIM-120C"}]},
                "units": [
                    {
                        "id": "bandit",
                        "name": "MiG_1",
                        "lat": 41.80,
                        "lon": 41.90,
                        "alt": 7000,
                        "heading_deg": 180,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 1,
                        "type": "1",
                    }
                ],
            }
        )
    )
    assert p.world.ownship is not None
    assert p.world.ownship.fuel_kg is not None
    assert p.world.ownship.fuel_kg > 800
    msg = p.speech.handle_text("Overlord, Viper 11 checking in", freq_mhz=251.0)
    assert p.awacs.director.active_task is not None
    assert p.awacs.director.active_task.kind == "cap"
    assert "rtb" not in msg.message.text.lower()
    assert "bingo" not in msg.message.text.lower()


def test_low_f16_fraction_fuel_still_rtb():
    p = Platform(theater="caucasus", callsign="Viper 11", aircraft_id="F-16C_50", kneeboard=False)
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1,
                "ownship": {
                    "name": "Viper_11",
                    "lat": 41.70,
                    "lon": 41.80,
                    "alt": 6000,
                    "heading_deg": 90,
                    "type": "F-16C_50",
                    "type_name": "F-16C_50",
                    "coalition_id": 2,
                    "on_ground": False,
                },
                "fuel": {
                    "fuel_kg": 0.15,
                    "fuel_internal_kg": 0.15,
                    "fuel_external_kg": 0.0,
                    "fuel_source": "engine",
                },
                "units": [],
            }
        )
    )
    # 0.15 * 3249 kg ≈ 487 kg, below the 800 kg bingo line.
    assert p.world.ownship is not None
    assert p.world.ownship.fuel_kg is not None
    assert p.world.ownship.fuel_kg < 800
    msg = p.speech.handle_text("Overlord, Viper 11 checking in", freq_mhz=251.0)
    assert p.awacs.director.active_task is not None
    assert p.awacs.director.active_task.kind == "rtb"
    assert "rtb" in msg.message.text.lower() or "bingo" in msg.message.text.lower()


def test_bare_checkin_tasks():
    p = Platform(theater="caucasus", callsign="Colt 11", aircraft_id="A-10C_2", kneeboard=False)
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1,
                "ownship": {
                    "name": "Colt_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 2000,
                    "heading_deg": 90,
                    "type": "A-10C_2",
                    "coalition_id": 2,
                    "on_ground": False,
                },
                "fuel": {"fuel_kg": 2500},
                "payload": {"stations": [{"name": "GBU-12"}]},
                "units": [
                    {
                        "id": "obs1",
                        "name": "Scout_1",
                        "lat": 41.648,
                        "lon": 41.71,
                        "alt": 40,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 2,
                    },
                    {
                        "id": "tgt1",
                        "name": "T72_1",
                        "lat": 41.65,
                        "lon": 41.72,
                        "alt": 85,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 1,
                    },
                ],
            }
        )
    )
    msg = p.speech.handle_text("Overlord, Colt 11 checking in", freq_mhz=251.0)
    assert "CAS" in msg.message.text or "tasking" in msg.message.text.lower()
    assert p.awacs.director.active_task is not None


def test_nlu_checkin_lenient():
    intent, _ = IntentParser().parse("Overlord Colt 11 checking in")
    from radio.contracts import IntentName

    assert intent.name.value == IntentName.CHECK_IN.value


def test_auto_package_from_observer():
    p = SESSION._ensure_platform()
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 1,
                "ownship": {
                    "name": "Colt_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 2000,
                    "heading_deg": 90,
                    "coalition_id": 2,
                },
                "units": [
                    {
                        "id": "obs1",
                        "name": "Scout_1",
                        "lat": 41.648,
                        "lon": 41.71,
                        "alt": 40,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 2,
                    },
                    {
                        "id": "tgt1",
                        "name": "T72_1",
                        "lat": 41.65,
                        "lon": 41.72,
                        "alt": 85,
                        "heading_deg": 0,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 1,
                    },
                ],
            }
        )
    )
    client = TestClient(app)
    r = client.post("/api/generate", json={"package_index": 0, "target_name": "TGT"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["meta"].get("auto_target") is True
    assert len(body["waypoints"]) >= 1


def test_phraseology_packs_exist():
    root = Path(__file__).resolve().parents[1] / "data" / "phraseology"
    for name in ("sources.json", "brevity_us.json", "brevity_nato.json", "prowords_acp125.json", "templates_by_facility.json"):
        assert (root / name).exists()


def test_strict_discipline_hooks():
    d = RadioDiscipline.from_value("strict")
    assert d.require_spoken_callsign()
    assert d.require_checkin_slots()
    p = Platform(
        theater="caucasus",
        callsign="Colt 11",
        aircraft_id="A-10C_2",
        kneeboard=False,
        discipline=d,
    )
    assert p.discipline.mode == DisciplineMode.STRICT
    assert p.atc.discipline.mode == DisciplineMode.STRICT
