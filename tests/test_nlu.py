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


def test_ifr_to_tbilisi_is_not_the_batumi_callsign():
    intent, _ = IntentParser().parse("Batumi Clearance, Viper 11, request IFR to Tbilisi")
    assert intent.slots.get("dest") == "Tbilisi"


def test_ifr_unknown_field_is_passed_through():
    intent, _ = IntentParser().parse("Batumi Clearance, Viper 11, request IFR to Nellis")
    assert intent.slots.get("dest") == "Nellis"


def test_cas_checkin():
    intent, _ = IntentParser().parse("Facet, Colt 11, available for CAS")
    assert intent.name == IntentName.CHECK_IN_CAS


def test_arrival_is_not_departure_ready():
    inbound, _ = IntentParser().parse("Batumi Tower, Viper 11, inbound")
    assert inbound.name == IntentName.REQUEST_LANDING
    assert not inbound.slots.get("ip_inbound")

    visual, _ = IntentParser().parse("Batumi Tower, Viper 11, request visual approach")
    assert visual.name == IntentName.REQUEST_LANDING

    field, _ = IntentParser().parse("Batumi Tower, Viper 11, we are visual")
    assert field.name == IntentName.FIELD_IN_SIGHT
    assert not field.slots.get("cleared_hot")

    ip, _ = IntentParser().parse("Pointer, Colt 11, IP inbound")
    assert ip.name == IntentName.READY
    assert ip.slots.get("ip_inbound") is True

    depart, _ = IntentParser().parse("Batumi Tower, Viper 11, ready for departure")
    assert depart.name == IntentName.REQUEST_TAKEOFF


def test_with_you_does_not_steal_surface_or_arrival_calls():
    """'with you' opens Tower and Ground calls. It must not become an AWACS check-in.

    The substring also sits inside 'with your', which is a normal ATIS taxi call.
    """
    nlu = IntentParser()
    hold, _ = nlu.parse("Batumi Tower, Viper 11, with you, holding short runway 13")
    assert hold.name == IntentName.READY
    assert hold.slots.get("holding_short") is True

    takeoff, _ = nlu.parse("Batumi Tower, Viper 11, with you, ready for takeoff")
    assert takeoff.name == IntentName.REQUEST_TAKEOFF

    inbound, _ = nlu.parse("Batumi Tower, Viper 11, with you, inbound")
    assert inbound.name == IntentName.REQUEST_LANDING

    taxi, _ = nlu.parse("Batumi Ground, Viper 11, with you, request taxi")
    assert taxi.name == IntentName.REQUEST_TAXI

    atis, _ = nlu.parse("Batumi Ground, Viper 11, request taxi with your information alpha")
    assert atis.name == IntentName.REQUEST_TAXI

    bare, _ = nlu.parse("Overlord, Viper 11, with you")
    assert bare.name == IntentName.CHECK_IN