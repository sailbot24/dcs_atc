from app.platform import Platform
from bridge.ingest import TelemetryFrame


def _load_sample_world(p: Platform) -> None:
    frame = TelemetryFrame.from_dict(
        {
            "seq": 1,
            "model_time": 10.0,
            "ownship": {
                "name": "Viper_11",
                "lat": 41.61,
                "lon": 41.60,
                "alt": 2000,
                "heading_deg": 90,
                "on_ground": False,
                "coalition_id": 2,
            },
            "units": [
                {
                    "id": 2,
                    "name": "Bandit_1",
                    "lat": 41.70,
                    "lon": 41.80,
                    "alt": 5000,
                    "heading_deg": 220,
                    "human": False,
                    "ai": True,
                    "born": True,
                    "coalition_id": 1,
                },
                {
                    "id": 3,
                    "name": "Armor_1",
                    "lat": 41.65,
                    "lon": 41.70,
                    "alt": 20,
                    "heading_deg": 90,
                    "human": False,
                    "ai": True,
                    "born": True,
                    "coalition_id": 1,
                },
                {
                    "id": 4,
                    "name": "Scout_1",
                    "lat": 41.648,
                    "lon": 41.69,
                    "alt": 30,
                    "heading_deg": 0,
                    "human": False,
                    "ai": True,
                    "born": True,
                    "coalition_id": 2,
                },
            ],
            "radios": {"freq_mhz": 251.0},
        }
    )
    p.world.apply_frame(frame)


def test_ifr_clearance():
    p = Platform(kneeboard=False, callsign="Viper 11")
    p.set_tuned_freq(129.75)
    r = p.speech.handle_text(
        "Batumi Clearance, Viper 11, request IFR to Kutaisi",
        freq_mhz=129.75,
    )
    assert r.message.clearance is not None
    assert r.message.clearance.kind == "ifr"
    assert r.message.clearance.squawk
    assert "UGKO" in r.message.text or "cleared" in r.message.text.lower()


def test_ifr_to_tbilisi_is_not_cleared_back_to_batumi():
    p = Platform(kneeboard=False, callsign="Viper 11")
    r = p.speech.handle_text(
        "Batumi Clearance, Viper 11, request IFR to Tbilisi",
        freq_mhz=129.75,
    )
    assert r.message.clearance is not None
    assert r.message.clearance.kind == "ifr"
    assert r.message.clearance.text_items.get("dest") == "UGTB"
    assert "cleared to UGTB" in r.message.text


def test_ifr_without_named_dest_is_not_cleared_back_to_the_called_field():
    """Bare 'request IFR' on Tbilisi Clearance must not file UGTB back to itself."""
    p = Platform(kneeboard=False, callsign="Viper 11")
    r = p.speech.handle_text(
        "Tbilisi Clearance, Viper 11, request IFR clearance",
        freq_mhz=136.75,
    )
    assert r.message.clearance is not None
    assert r.message.clearance.kind == "ifr"
    assert r.message.clearance.text_items.get("dest") == "UGKO"
    assert "UGTB" not in r.message.text


def test_ifr_unknown_destination_is_not_rewritten_to_kutaisi():
    p = Platform(kneeboard=False, callsign="Viper 11")
    r = p.speech.handle_text(
        "Batumi Clearance, Viper 11, request IFR to Nellis",
        freq_mhz=129.75,
    )
    assert r.message.clearance is None
    assert "say destination" in r.message.text.lower()
    assert "UGKO" not in r.message.text


def test_awacs_picture_and_braa():
    p = Platform(kneeboard=False, callsign="Viper 11")
    _load_sample_world(p)
    p.set_tuned_freq(251.0)
    pic = p.speech.handle_text("Overlord, Viper 11, picture", freq_mhz=251.0)
    assert "picture" in pic.message.text.lower()
    dope = p.speech.handle_text("Overlord, Viper 11, bogey dope", freq_mhz=251.0)
    assert "braa" in dope.message.text.lower()


def test_jtac_nine_line():
    p = Platform(kneeboard=False, callsign="Colt 11")
    _load_sample_world(p)
    p.set_tuned_freq(249.0)
    check = p.speech.handle_text("Facet, Colt 11, available for CAS", freq_mhz=249.0)
    assert "game plan" in check.message.text.lower() or "pointer" in check.message.text.lower()
    p.set_tuned_freq(249.5)
    p.speech.handle_text("Pointer, Colt 11, IP inbound", freq_mhz=249.5)
    nine = p.speech.handle_text("Pointer, Colt 11, ready to copy", freq_mhz=249.5)
    assert "line 1" in nine.message.text.lower()
    assert "restrictions" in nine.message.text.lower()
    assert nine.message.tasking is not None
