from speech.nlu import IntentParser
from radio.contracts import IntentName


def test_taxi_intent():
    intent, _ = IntentParser().parse("Batumi Ground, Viper 11, request taxi")
    assert intent.name == IntentName.REQUEST_TAXI
    assert intent.callsign and "Viper" in intent.callsign


def test_picture_intent():
    intent, _ = IntentParser().parse("Overlord, Viper 11, picture")
    assert intent.name == IntentName.PICTURE


def test_ifr_intent():
    intent, _ = IntentParser().parse("Batumi Clearance, Viper 11, request IFR to Kutaisi")
    assert intent.name == IntentName.REQUEST_IFR_CLEARANCE
    assert intent.slots.get("dest") == "Kutaisi"


def test_cas_checkin():
    intent, _ = IntentParser().parse("Facet, Colt 11, available for CAS")
    assert intent.name == IntentName.CHECK_IN_CAS