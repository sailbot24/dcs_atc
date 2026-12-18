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


def test_ifr_addressed_facility_is_not_the_destination():
    """'Tbilisi Clearance, request IFR' names no dest. The callsign is not one."""
    bare, _ = IntentParser().parse("Batumi Clearance, Viper 11, request IFR clearance")
    assert bare.name == IntentName.REQUEST_IFR_CLEARANCE
    assert bare.slots.get("dest") is None

    other, _ = IntentParser().parse("Tbilisi Clearance, Viper 11, request IFR clearance")
    assert other.slots.get("dest") is None

    named, _ = IntentParser().parse("Batumi Clearance, Viper 11, request IFR Kutaisi")
    assert named.slots.get("dest") == "Kutaisi"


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