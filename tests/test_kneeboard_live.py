from pathlib import Path

from app.platform import Platform
from bridge.ingest import TelemetryFrame
from kneeboard.publisher import KneeboardPublisher
from kneeboard.render import LIVE_FILENAME


def _cas_world(p: Platform) -> None:
    p.world.apply_frame(
        TelemetryFrame.from_dict(
            {
                "seq": 1,
                "model_time": 10.0,
                "ownship": {
                    "name": "Colt_11",
                    "lat": 41.61,
                    "lon": 41.60,
                    "alt": 3000,
                    "heading_deg": 90,
                    "on_ground": False,
                    "coalition_id": 2,
                },
                "units": [
                    {
                        "id": "tgt1",
                        "name": "T72_1",
                        "lat": 41.65,
                        "lon": 41.72,
                        "alt": 85,
                        "heading_deg": 90,
                        "human": False,
                        "ai": True,
                        "born": True,
                        "coalition_id": 1,
                    },
                    {
                        "id": "f1",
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
                ],
                "radios": {"freq_mhz": 249.5},
            }
        )
    )


def test_same_aircraft_configure_keeps_nine_line(tmp_path: Path):
    """COM/freq configure calls set_aircraft; that must not blank the live card."""
    pub = KneeboardPublisher(
        aircraft_id="A-10C_2",
        aircraft_name="A-10C",
        profile="DCS-ATC-TEST",
        also_local=tmp_path / "kb",
        enabled=True,
    )
    p = Platform(callsign="Colt 11", aircraft_id="A-10C_2", kneeboard=False)
    p.kneeboard = pub
    pub.publish_nine_line(
        {"line1": "IP Steel", "line5": "armor"},
        callsign="Colt 11",
        tasking="Facet",
        terminal="Pointer",
    )
    card = tmp_path / "kb" / LIVE_FILENAME
    before = card.read_bytes()
    assert pub.brief_number == 1

    p.set_aircraft("A-10C_2", profile="DCS-ATC-TEST")

    assert card.read_bytes() == before
    assert pub.brief_number == 1
    assert p.awacs.aircraft_id == "A-10C_2"


def test_new_nine_line_overwrites_pilot_kneeboard(tmp_path: Path):
    pub = KneeboardPublisher(
        aircraft_id="A-10C_2",
        aircraft_name="A-10C",
        profile="DCS-ATC-TEST",
        also_local=tmp_path / "kb",
        enabled=True,
    )
    # Redirect Saved Games root by monkeypatching would be heavy; use also_local + assert brief bump
    blank = pub.seed_blank(callsign="Colt 11", tasking="Facet", terminal="Pointer")
    assert blank
    assert (tmp_path / "kb" / LIVE_FILENAME).exists()

    p = Platform(callsign="Colt 11", aircraft_id="A-10C_2", kneeboard=False)
    p.jtac.kneeboard = pub
    _cas_world(p)
    p.set_tuned_freq(249.5)
    p.speech.handle_text("Pointer, Colt 11, IP inbound", freq_mhz=249.5)
    p.speech.handle_text("Pointer, Colt 11, ready to copy", freq_mhz=249.5)

    assert pub.brief_number == 1
    assert (tmp_path / "kb" / LIVE_FILENAME).exists()
    first_size = (tmp_path / "kb" / LIVE_FILENAME).stat().st_size

    # Second brief (say again path re-publishes via new pass)
    p.speech.handle_text("Pointer, Colt 11, ready to copy", freq_mhz=249.5)
    assert pub.brief_number == 2
    second_size = (tmp_path / "kb" / LIVE_FILENAME).stat().st_size
    assert second_size > 0 and first_size > 0
