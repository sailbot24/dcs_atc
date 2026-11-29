"""Radio router must not invent a station for a tuned unmatched frequency."""

from app.platform import Platform
from radio.contracts import Intent, IntentName


def test_unmatched_tuned_freq_does_not_fall_back_to_ground():
    p = Platform(kneeboard=False, callsign="Colt 11")
    intent = Intent(name=IntentName.REQUEST_TAXI, callsign="Colt 11", transcript="request taxi")
    msg = p.router.route(intent, p.world, freq_mhz=118.000)
    assert "no station" in msg.text.lower()
    assert "118.000" in msg.text


def test_missing_freq_still_falls_back_for_cli():
    p = Platform(kneeboard=False, callsign="Colt 11")
    intent = Intent(name=IntentName.REQUEST_TAXI, callsign="Colt 11", transcript="request taxi")
    msg = p.router.route(intent, p.world, freq_mhz=None)
    # CLI without a tune may use default Ground
    assert "no station" not in msg.text.lower() or msg.facility != "RADIO"
