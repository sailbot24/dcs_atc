from app.platform import Platform
from bridge.ingest import TelemetryFrame
from jtac.nine_line import build_nine_line
from jtac.observer import find_observer_sites, pick_observer_site
from world.state import WorldState, Track


def _cas_world(p: Platform, *, far_friendly: bool = False) -> None:
    friendly_lon = 42.5 if far_friendly else 41.7100
    frame = TelemetryFrame.from_dict(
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
                    "lat": 41.6500,
                    "lon": 41.7200,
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
                    "lat": 41.6480,
                    "lon": friendly_lon,
                    "alt": 40,
                    "heading_deg": 0,
                    "human": False,
                    "ai": True,
                    "born": True,
                    "coalition_id": 2,
                },
            ],
            "radios": {"freq_mhz": 249.0},
        }
    )
    p.world.apply_frame(frame)


def test_nine_line_geometry_from_ip_not_aircraft():
    world = WorldState()
    tgt = Track(id="t", name="T72", lat=41.65, lon=41.72, alt_ft=100, coalition_id=1, kind="ground")
    nine = build_nine_line(
        tgt,
        world,
        ip_name="IP Steel",
        ip_lat=41.62,
        ip_lon=41.70,
    )
    assert nine.line1_ip == "IP Steel"
    assert "magnetic" in nine.line2_heading
    assert "nautical" in nine.line3_distance
    assert nine.line4_elevation_ft == 100
    assert "armor" in nine.line5_description.lower()
    assert "degrees" in nine.line6_location
    assert nine.restrictions
    assert nine.remarks


def test_observer_site_pairs_friendly_near_hostile():
    p = Platform(kneeboard=False, callsign="Colt 11")
    _cas_world(p)
    sites = find_observer_sites(p.world, friendly_coalition=2, radius_nm=3.0)
    assert sites
    site = sites[0]
    assert site.observer.name == "Scout_1"
    assert site.target.name == "T72_1"
    assert site.range_nm <= 3.0

    far = Platform(kneeboard=False, callsign="Colt 11")
    _cas_world(far, far_friendly=True)
    assert pick_observer_site(far.world, radius_nm=3.0) is None


def test_full_cas_workup_readback_and_cleared_hot():
    p = Platform(kneeboard=False, callsign="Colt 11")
    _cas_world(p)

    p.set_tuned_freq(249.0)
    plan = p.speech.handle_text(
        "Facet, Colt 11, two GBU-12, twenty minutes, available for CAS",
        freq_mhz=249.0,
    )
    assert "game plan" in plan.message.text.lower()
    assert "pointer" in plan.message.text.lower()
    assert "observer" in plan.message.text.lower()
    assert "scout" in plan.message.text.lower()
    assert plan.message.tasking is not None
    assert plan.message.tasking.text_items.get("observer_name") == "Scout_1"

    p.set_tuned_freq(249.5)
    inbound = p.speech.handle_text("Pointer, Colt 11, IP inbound", freq_mhz=249.5)
    assert "ready to copy" in inbound.message.text.lower()

    nine = p.speech.handle_text("Pointer, Colt 11, ready to copy", freq_mhz=249.5)
    text = nine.message.text.lower()
    assert "line 1" in text and "line 9" in text
    assert "remarks" in text and "restrictions" in text
    assert "read back" in text
    assert "observer" in text or "scout" in text
    assert nine.message.tasking is not None
    assert nine.message.tasking.nine_line["line4"] == 279  # 85m ≈ 279ft

    nl = nine.message.tasking.nine_line
    readback = (
        f"Colt 11, line 4 {nl['line4']}, line 6 {nl['line6']}, "
        f"restrictions {' '.join(nl['restrictions'])}"
    )
    rb = p.speech.handle_text(readback, freq_mhz=249.5)
    assert "readback correct" in rb.message.text.lower()

    hot = p.speech.handle_text("Pointer, Colt 11, eyes on, request cleared hot", freq_mhz=249.5)
    assert "cleared hot" in hot.message.text.lower()


def test_no_observer_in_range_holds_tasking():
    p = Platform(kneeboard=False, callsign="Colt 11")
    _cas_world(p, far_friendly=True)
    p.set_tuned_freq(249.0)
    plan = p.speech.handle_text(
        "Facet, Colt 11, available for CAS",
        freq_mhz=249.0,
    )
    assert "no observer" in plan.message.text.lower()


def _to_readback(p: Platform) -> None:
    _cas_world(p)
    p.set_tuned_freq(249.0)
    p.speech.handle_text(
        "Facet, Colt 11, two GBU-12, twenty minutes, available for CAS",
        freq_mhz=249.0,
    )
    p.set_tuned_freq(249.5)
    p.speech.handle_text("Pointer, Colt 11, IP inbound", freq_mhz=249.5)
    nine = p.speech.handle_text("Pointer, Colt 11, ready to copy", freq_mhz=249.5)
    nl = nine.message.tasking.nine_line
    readback = (
        f"Colt 11, line 4 {nl['line4']}, line 6 {nl['line6']}, "
        f"restrictions {' '.join(nl['restrictions'])}"
    )
    rb = p.speech.handle_text(readback, freq_mhz=249.5)
    assert "readback correct" in rb.message.text.lower()


def test_eyes_on_does_not_clear_hot():
    """The brief says call eyes on, then request cleared hot. Eyes on is not the clearance."""
    p = Platform(kneeboard=False, callsign="Colt 11")
    _to_readback(p)
    eyes = p.speech.handle_text("Pointer, Colt 11, eyes on", freq_mhz=249.5)
    text = eyes.message.text.lower()
    assert "copy eyes on" in text
    assert "pointer, cleared hot" not in text
    assert "request cleared hot when ready" in text

    hot = p.speech.handle_text("Pointer, Colt 11, request cleared hot", freq_mhz=249.5)
    assert "pointer, cleared hot" in hot.message.text.lower()


def test_visual_on_terminal_does_not_clear_hot():
    p = Platform(kneeboard=False, callsign="Colt 11")
    _to_readback(p)
    vis = p.speech.handle_text("Pointer, Colt 11, visual", freq_mhz=249.5)
    text = vis.message.text.lower()
    assert "copy visual" in text
    assert "pointer, cleared hot" not in text


def test_bad_readback_rejected():
    p = Platform(kneeboard=False, callsign="Colt 11")
    _cas_world(p)
    p.set_tuned_freq(249.5)
    p.speech.handle_text("Pointer, Colt 11, IP inbound", freq_mhz=249.5)
    p.speech.handle_text("Pointer, Colt 11, ready to copy", freq_mhz=249.5)
    bad = p.speech.handle_text("Colt 11, line 4 9999, line 6 somewhere, no restrictions", freq_mhz=249.5)
    assert "readback incorrect" in bad.message.text.lower()
