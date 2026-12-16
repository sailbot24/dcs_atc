from __future__ import annotations

import re

from ifr.planner import match_dest_alias
from radio.contracts import Intent, IntentName
from radio.discipline import RadioDiscipline
from speech.metrics import Timer


_CALLSIGN = re.compile(
    r"\b((?:viper|hawk|colt|devil|snake|joker|cowboy|mustang|eagle|enfield|spring|"
    r"uzi|chevy|pony|dark|moonbeam|pointer|facet)\s*\d{1,2})\b",
    re.I,
)


class IntentParser:
    """Constrained grammar/keyword intent parser — hot-path, no LLM."""

    def __init__(self, discipline: RadioDiscipline | None = None) -> None:
        self.discipline = discipline or RadioDiscipline.from_env()

    def parse(self, transcript: str, default_callsign: str | None = None) -> tuple[Intent, float]:
        t = Timer()
        text = (transcript or "").strip()
        lower = text.lower()
        callsign = default_callsign
        m = _CALLSIGN.search(text)
        if m:
            callsign = re.sub(r"\s+", " ", m.group(1)).title()
        elif self.discipline.require_spoken_callsign():
            callsign = None

        name = IntentName.UNKNOWN
        slots: dict = {}

        if any(k in lower for k in ("say again", "repeat", "sayagain")):
            name = IntentName.SAY_AGAIN
        elif "unable" in lower:
            name = IntentName.UNABLE
        elif any(k in lower for k in ("request ifr", "ifr to", "clearance to", "request clearance", "ifr clearance")):
            name = IntentName.REQUEST_IFR_CLEARANCE
            # Prefer the field named after to/for. A whole-transcript scan
            # treats "Batumi Clearance" as the destination and clears the
            # flight back to the departure airport.
            dest = None
            to_match = re.search(r"\b(?:to|for)\s+(.+)$", lower)
            if to_match:
                tail = to_match.group(1)
                dest = match_dest_alias(tail)
                if dest is None:
                    tok = re.match(r"([a-z0-9-]{3,})", tail.strip())
                    if tok:
                        dest = tok.group(1)
            else:
                dest = match_dest_alias(lower)
            if dest:
                slots["dest"] = " ".join(part.capitalize() for part in dest.split())
        elif any(k in lower for k in ("field in sight", "runway in sight", "airport in sight", "visual the field")):
            name = IntentName.FIELD_IN_SIGHT
        elif any(k in lower for k in ("bogey dope", "bogeydope", "braa")):
            name = IntentName.BOGEY_DOPE
        elif "picture" in lower:
            name = IntentName.PICTURE
        elif any(
            k in lower
            for k in (
                "ready to copy",
                "ready for nine",
                "nine line",
                "9 line",
                "nine-line",
                "request nine",
                "send nine",
            )
        ):
            name = IntentName.REQUEST_NINE_LINE
        elif any(k in lower for k in ("available for cas", "ready for cas", "check in for cas", "checking in for cas")):
            name = IntentName.CHECK_IN_CAS
            slots["available"] = True
        elif "radar contact" in lower:
            # Civil Departure / Center initial call
            name = IntentName.RADAR_CONTACT
        elif any(
            k in lower
            for k in (
                "checking in",
                "check in",
                "check-in",
                "on station",
                "available for tasking",
            )
        ):
            # Lenient AWACS / tactical check-in (CAS-specific handled above).
            # "with you" is handled later: it also opens Tower and Ground calls.
            name = IntentName.CHECK_IN
        elif any(
            k in lower
            for k in (
                "switching",
                "switch to",
                "contacting",
                "going over",
                "going to",
                "over to",
                "changing frequency",
                "change frequency",
                "frequency change",
            )
        ):
            # Pilot accepts Contact/Switch handoff on the current freq
            name = IntentName.ACCEPT_HANDOFF

        elif any(k in lower for k in ("pushback", "push back", "request push")):
            name = IntentName.REQUEST_PUSHBACK
        elif any(k in lower for k in ("startup", "start up", "engine start", "request start")):
            name = IntentName.REQUEST_STARTUP
        elif any(
            k in lower
            for k in (
                "taxi to parking",
                "taxi to the ramp",
                "taxi to apron",
                "taxi in",
                "to parking",
                "request taxi to parking",
            )
        ):
            name = IntentName.REQUEST_TAXI_PARKING
        elif any(k in lower for k in ("runway vacated", "clear of runway", "vacated", "off the runway")):
            name = IntentName.RUNWAY_VACATED
        elif any(k in lower for k in ("line up and wait", "line up", "position and hold", "lining up")):
            name = IntentName.LINE_UP
        elif any(
            k in lower
            for k in ("ready for departure", "ready for takeoff", "ready to depart", "takeoff", "take off", "request takeoff")
        ):
            name = IntentName.REQUEST_TAKEOFF
        elif any(k in lower for k in ("request taxi", "ready to taxi", "taxi to runway", "taxi")):
            name = IntentName.REQUEST_TAXI
        elif "ip inbound" in lower:
            # JTAC push. A plain "inbound" is an arrival, not this.
            name = IntentName.READY
            slots["ip_inbound"] = True
        elif re.search(r"\binbound\b", lower):
            name = IntentName.REQUEST_LANDING
        elif any(
            k in lower
            for k in (
                "request landing",
                "full stop",
                "to land",
                "landing",
                "visual approach",
            )
        ):
            name = IntentName.REQUEST_LANDING
        elif "visual" in lower and "cleared hot" not in lower and "in hot" not in lower:
            # "We're visual" / "field visual" is an arrival call, not a weapons release.
            name = IntentName.FIELD_IN_SIGHT
        elif any(k in lower for k in ("holding short", "hold short")):
            name = IntentName.READY
            slots["holding_short"] = True
        elif any(k in lower for k in ("cleared hot", "request hot", "in hot", "eyes on")):
            name = IntentName.READY
            slots["cleared_hot"] = True
        elif re.search(r"\bready\b", lower):
            name = IntentName.READY
        elif re.search(r"\bwith you\b", lower):
            # Bare "with you" is an AWACS/IFR check-in. A word boundary keeps
            # "with your information" from matching, and this sits after taxi,
            # takeoff, inbound, and holding short so those calls are not stolen.
            name = IntentName.CHECK_IN
        elif re.fullmatch(r"\s*(?:wilco|roger|copy)[.\s!]*", lower):
            # Bare ack of Contact/Switch (not a full clearance readback)
            name = IntentName.ACCEPT_HANDOFF
        elif any(
            k in lower
            for k in ("wilco", "roger", "copy", "readback", "via", "line 4", "line 6", "restriction", "squawk")
        ):
            name = IntentName.READBACK
            slots["raw"] = text

        # Optional check-in slots (never required under lenient)
        if name in {
            IntentName.CHECK_IN,
            IntentName.CHECK_IN_CAS,
            IntentName.RADAR_CONTACT,
            IntentName.ACCEPT_HANDOFF,
        }:
            play = re.search(r"(\d{1,3})\s*(?:min|minutes|mike|mikes)", lower)
            if play:
                slots["playtime_min"] = int(play.group(1))
            weap = re.search(
                r"((?:\d+\s+)?(?:gbu[-\s]?\d+|mk[-\s]?\d+|jdam|maverick|hellfire|rockets?|gun|aim[-\s]?\d+))",
                lower,
            )
            if weap:
                slots["weapons"] = weap.group(1).strip()
            fuel_lbs = re.search(r"(\d{3,5})\s*(?:pounds|lbs|lb)\b", lower)
            fuel_kg = re.search(r"(\d{3,5})\s*kg\b", lower)
            if fuel_kg:
                slots["fuel_kg"] = float(fuel_kg.group(1))
            elif fuel_lbs:
                slots["fuel_lbs"] = float(fuel_lbs.group(1))

        info = re.search(r"information\s+([a-z])\b", lower)
        if info:
            slots["atis"] = info.group(1).upper()

        rw = re.search(r"runway\s*(\d{1,2}\s*[lrc]?)", lower)
        if rw:
            slots["runway"] = rw.group(1).replace(" ", "").upper()

        intent = Intent(
            name=name,
            callsign=callsign,
            slots=slots,
            transcript=text,
            confidence=0.9 if name != IntentName.UNKNOWN else 0.2,
        )
        return intent, t.ms()
