from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from radio.contracts import Clearance, Intent, IntentName, RadioMessage
from radio.discipline import RadioDiscipline
from radio import handoff as handoff_seq
from radio import strip as flight_strip
from radio.phraseology import message_from_clearance
from radio.router import Station
from world.state import WorldState, nearest_airport


@dataclass
class RoutePlan:
    origin: str
    dest: str
    waypoints: list[str]
    altitude_ft: int
    mea_ft: int
    sid: str | None = None
    star: str | None = None


@dataclass
class IFRPilotState:
    plan: RoutePlan | None = None
    squawk: str | None = None
    phase: str = "filed"  # filed | cleared | departed | center | approach | tower
    style: str = "civilian"


# Spoken names for Caucasus fields. Longer aliases are matched first so
# "krasnodar center" is not read as Pashkovsky.
DEST_BY_NAME: dict[str, str] = {
    "batumi": "UGSB",
    "kutaisi": "UGKO",
    "senaki": "UGKS",
    "senaki-kolkhi": "UGKS",
    "kobuleti": "UGSK",
    "tbilisi": "UGTB",
    "tbilisi-lochini": "UGTB",
    "lochini": "UGTB",
    "vaziani": "UG27",
    "soganlug": "UG24",
    "sukhumi": "UGSS",
    "sukhumi-babushara": "UGSS",
    "gudauta": "UG23",
    "sochi": "URSS",
    "sochi-adler": "URSS",
    "adler": "URSS",
    "gelendzhik": "URKG",
    "anapa": "URKA",
    "anapa-vityazevo": "URKA",
    "krymsk": "URKW",
    "novorossiysk": "URKN",
    "krasnodar center": "URKL",
    "krasnodar-center": "URKL",
    "krasnodar pashkovsky": "URKK",
    "krasnodar-pashkovsky": "URKK",
    "krasnodar": "URKK",
    "maykop": "URKM",
    "maykop-khanskaya": "URKM",
    "mineralnye vody": "URMM",
    "mineralnye": "URMM",
    "nalchik": "URMN",
    "beslan": "URMO",
    "mozdok": "XRMF",
}
_DEST_ALIASES: tuple[str, ...] = tuple(sorted(DEST_BY_NAME, key=len, reverse=True))
_KNOWN_DEST_ICAO = frozenset(DEST_BY_NAME.values())


def match_dest_alias(text: str) -> str | None:
    """Longest spoken field name present in ``text``, if any."""
    lower = text.lower()
    for alias in _DEST_ALIASES:
        if re.search(rf"\b{re.escape(alias)}\b", lower):
            return alias
    return None


class IFRPlanner:
    """Simple airway/direct planner over authored Caucasus navdata."""

    def __init__(self, nav: dict | None = None) -> None:
        self.nav = nav or {}
        self.airports = {a["icao"]: a for a in self.nav.get("airports", [])}
        self.routes = self.nav.get("preferred_routes", {})
        self.next_squawk = 4201

    def plan(self, origin: str, dest: str, requested_alt: int | None = None) -> RoutePlan:
        origin = origin.upper()
        dest = dest.upper()
        key = f"{origin}-{dest}"
        pref = self.routes.get(key) or self.routes.get(key.lower())
        if pref:
            wps = list(pref.get("waypoints", ["DCT"]))
            alt = int(pref.get("altitude_ft", requested_alt or 12000))
            mea = int(pref.get("mea_ft", 8000))
            return RoutePlan(
                origin=origin,
                dest=dest,
                waypoints=wps,
                altitude_ft=max(alt, mea),
                mea_ft=mea,
                sid=pref.get("sid"),
                star=pref.get("star"),
            )
        mea = 8000
        alt = max(requested_alt or 10000, mea)
        return RoutePlan(
            origin=origin,
            dest=dest,
            waypoints=["DCT"],
            altitude_ft=alt,
            mea_ft=mea,
        )

    def allocate_squawk(self) -> str:
        sq = f"{self.next_squawk:04d}"
        self.next_squawk += 1
        if self.next_squawk > 4277:
            self.next_squawk = 4201
        return sq

    def validate_readback_route(self, transcript: str, plan: RoutePlan) -> bool:
        raw = transcript.lower()
        return all(wp.lower() in raw for wp in plan.waypoints if wp != "DCT")


class IFREngine:
    def __init__(
        self,
        planner: IFRPlanner,
        default_origin: str = "UGSB",
        *,
        stations: list[Station] | None = None,
        airport_meta: dict[str, dict[str, Any]] | None = None,
        discipline: RadioDiscipline | None = None,
    ) -> None:
        self.planner = planner
        self.default_origin = default_origin
        self.stations = list(stations or [])
        self.airport_meta = airport_meta or {}
        self.discipline = discipline or RadioDiscipline.from_env()
        self._pilots: dict[str, IFRPilotState] = {}

    def reset(self) -> None:
        self._pilots.clear()

    def _pilot(self, cs: str) -> IFRPilotState:
        if cs not in self._pilots:
            self._pilots[cs] = IFRPilotState()
        return self._pilots[cs]

    def _style_for(self, icao: str | None) -> str:
        meta = self.airport_meta.get((icao or "").upper(), {})
        kind = str(meta.get("kind") or "civilian")
        return "military" if kind == "military" else "civilian"

    def _freq(self, icao: str | None, facility: str) -> tuple[str | None, float | None]:
        target = handoff_seq.resolve(self.stations, facility, airport_icao=icao)
        if target:
            return target.callsign, target.frequency_mhz
        return None, None

    def _runway(self, icao: str | None) -> str:
        meta = self.airport_meta.get((icao or "").upper(), {})
        return str(meta.get("active_runway") or "13")

    def _center_dest(self, world: WorldState, plan: RoutePlan | None) -> str | None:
        """Arrival field for Center → Approach.

        A filed IFR dest wins. Civil VFR that never called Clearance has no
        plan, and Center used to pass dest=None into the ladder. ``find_station``
        then returned the first APPROACH in the theater list (Batumi), so
        Kutaisi/Tbilisi recoveries were sent to the wrong field. Prefer the
        strip dest/origin, then the nearest field under the jet.
        """
        if plan and plan.dest:
            return str(plan.dest).upper()
        strip = flight_strip.get_strip(world)
        if strip:
            dest = strip.dest_icao or strip.origin_icao
            if dest:
                return str(dest).upper()
        own = world.ownship if world is not None else None
        if own is None:
            return None
        hit = nearest_airport(
            float(own.lat),
            float(own.lon),
            list(self.airport_meta.values()),
            max_nm=80.0,
        )
        if hit and hit.get("icao"):
            return str(hit["icao"]).upper()
        return None

    def _next(
        self,
        current: str,
        *,
        origin: str | None,
        dest: str | None,
        kind: str | None = None,
        context: str | None = None,
    ) -> handoff_seq.HandoffTarget | None:
        return handoff_seq.next_after(
            current,
            self.stations,
            airport_kind=kind,
            origin_icao=origin,
            dest_icao=dest,
            context=context,
        )

    def handle(self, intent: Intent, world: WorldState, station: Station) -> RadioMessage | None:
        cs = intent.callsign or "Aircraft"
        facility = station.facility.upper()
        unit_key = world.ownship.unit_key if world.ownship else cs
        pilot = self._pilot(cs)
        origin = station.airport_icao or self.default_origin
        style = self._style_for(origin)

        decision = flight_strip.validate_station(world, station, self.discipline)
        if decision in {
            flight_strip.StripDecision.BLOCK_WRONG_AIRPORT,
            flight_strip.StripDecision.BLOCK_SKIP,
        }:
            return flight_strip.redirect_message(
                cs,
                station,
                world,
                stations=self.stations,
                reason=decision,
            )

        handoff_seq.note_facility_contact(world, facility)

        # Accepting Contact/Switch on the *from* freq — next facility listens after they tune.
        if intent.name == IntentName.ACCEPT_HANDOFF and not handoff_seq.is_listening(world, station):
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=handoff_seq.accept_ack_text(cs, station.callsign, world),
            )

        arrived = handoff_seq.mark_arrived(world, station)
        # Soft entry on armed next freq: "with you" / switching / bare call → treat as radar contact.
        soft_entry = arrived and intent.name in {
            IntentName.ACCEPT_HANDOFF,
            IntentName.UNKNOWN,
            IntentName.READY,
            IntentName.CHECK_IN,
        }

        if intent.name == IntentName.REQUEST_IFR_CLEARANCE or (
            facility == "CLEARANCE" and intent.name in {IntentName.UNKNOWN, IntentName.READY, IntentName.REQUEST_IFR_CLEARANCE}
        ):
            spoken = intent.slots.get("dest")
            # Bare "request IFR" still defaults to Kutaisi. A named field that
            # is not in the theater must not be rewritten to that default.
            dest_icao = self._resolve_dest(str(spoken)) if spoken else self._resolve_dest("Kutaisi")
            if not dest_icao:
                return RadioMessage(
                    facility=station.callsign,
                    callsign=cs,
                    text=f"{cs}, {station.callsign}, say destination.",
                )
            plan = self.planner.plan(origin, dest_icao)
            sq = self.planner.allocate_squawk()
            dep_name, dep_freq = self._freq(origin, "DEPARTURE")
            if dep_freq is None:
                dep_name, dep_freq = self._freq(origin, "APPROACH")
            clr = Clearance(
                kind="ifr",
                facility="CLEARANCE",
                callsign=cs,
                route=plan.waypoints,
                altitude_ft=plan.altitude_ft,
                squawk=sq,
                frequency_mhz=dep_freq,
                text_items={
                    "dest": dest_icao,
                    "origin": origin,
                    "sid": plan.sid or "",
                    "dep_name": dep_name or "departure",
                },
            )
            pilot.plan = plan
            pilot.squawk = sq
            pilot.phase = "cleared"
            pilot.style = style
            handoff_seq.set_control_lane(world, "civil")
            world.add_clearance(unit_key, "CLEARANCE", "ifr", clr.model_dump())
            msg = message_from_clearance(station.callsign, clr, style=style)
            nxt = self._next("CLEARANCE", origin=origin, dest=dest_icao)
            handoff_seq.append_contact(
                msg,
                nxt,
                when_ready=True,
                style=style,
                world=world,
                from_facility="CLEARANCE",
            )
            flight_strip.bind_contact(world, station, dest_icao=dest_icao)
            return msg

        if facility == "CENTER":
            plan = pilot.plan
            dest = self._center_dest(world, plan)
            alt = plan.altitude_ft if plan else None
            clr = Clearance(
                kind="departure",
                facility="CENTER",
                callsign=cs,
                altitude_ft=alt,
                squawk=pilot.squawk,
            )
            pilot.phase = "center"
            handoff_seq.set_control_lane(world, "civil")
            world.add_clearance(unit_key, "CENTER", "center", clr.model_dump())
            msg = message_from_clearance(
                station.callsign, clr, expect_readback=False, style=pilot.style or style
            )
            alt_txt = f", climb and maintain {alt}" if alt else ""
            msg.text = f"{cs}, {station.callsign}, radar contact{alt_txt}, proceed as cleared."
            origin_icao = plan.origin if plan else origin
            strip = flight_strip.get_strip(world)
            if strip and strip.origin_icao:
                origin_icao = strip.origin_icao
            # No dest → do not hand to the first theater Approach (Batumi).
            nxt = (
                self._next("CENTER", origin=origin_icao, dest=dest) if dest else None
            )
            handoff_seq.append_contact(
                msg, nxt, style=pilot.style or style, world=world, from_facility="CENTER"
            )
            flight_strip.bind_contact(world, station, dest_icao=dest)
            return msg

        strip = flight_strip.get_strip(world)
        # Approach as departure substitute (no DEPARTURE in theater): outbound
        # radar contact must not speak inbound "expect approach" phraseology.
        outbound_approach = (
            facility == "APPROACH"
            and strip is not None
            and strip.leg == "outbound"
            and strip.origin_icao is not None
            and intent.name
            not in {IntentName.FIELD_IN_SIGHT, IntentName.REQUEST_LANDING}
            and (
                intent.name == IntentName.RADAR_CONTACT
                or soft_entry
                or intent.name
                in {
                    IntentName.ACCEPT_HANDOFF,
                    IntentName.UNKNOWN,
                    IntentName.READY,
                    IntentName.CHECK_IN,
                }
            )
        )

        if (
            facility == "DEPARTURE"
            or outbound_approach
            or (
                intent.name == IntentName.RADAR_CONTACT
                and facility not in {"APPROACH", "CENTER"}
            )
            or (soft_entry and facility == "DEPARTURE")
        ):
            plan = pilot.plan
            if pilot.phase in {"filed", "cleared"}:
                pilot.phase = "departed"
            alt = plan.altitude_ft if plan else None
            from_fac = "APPROACH" if outbound_approach else "DEPARTURE"
            clr = Clearance(
                kind="departure",
                facility=from_fac,
                callsign=cs,
                altitude_ft=alt,
                squawk=pilot.squawk,
            )
            pilot.phase = "departed"
            handoff_seq.set_control_lane(world, "civil")
            world.add_clearance(unit_key, from_fac, "departure", clr.model_dump())
            msg = message_from_clearance(
                station.callsign, clr, expect_readback=False, style=pilot.style or style
            )
            dest = plan.dest if plan else None
            origin_icao = plan.origin if plan else origin
            nxt = self._next("DEPARTURE", origin=origin_icao, dest=dest)
            if nxt and nxt.facility == "CENTER":
                handoff_seq.append_contact(
                    msg, nxt, style=pilot.style or style, world=world, from_facility=from_fac
                )
            elif nxt:
                msg.text += handoff_seq.expect_suffix(nxt)
                handoff_seq.arm_pending(world, nxt, from_facility=from_fac)
            flight_strip.bind_contact(world, station, dest_icao=dest)
            return msg

        if facility == "APPROACH" or intent.name == IntentName.FIELD_IN_SIGHT or (
            soft_entry and facility == "APPROACH"
        ):
            plan = pilot.plan
            dest = plan.dest if plan else (station.airport_icao or self.default_origin)
            if strip is not None and strip.dest_icao and not plan:
                dest = strip.dest_icao
            rw = self._runway(dest)
            style_dest = self._style_for(dest)
            clr = Clearance(
                kind="approach",
                facility="APPROACH",
                callsign=cs,
                runway=rw,
                text_items={"approach": "visual", "dest": dest},
            )
            pilot.phase = "approach"
            handoff_seq.set_control_lane(world, "civil")
            world.add_clearance(unit_key, "APPROACH", "approach", clr.model_dump())
            msg = message_from_clearance(station.callsign, clr, expect_readback=False, style=style_dest)
            nxt = self._next("APPROACH", origin=plan.origin if plan else origin, dest=dest)
            handoff_seq.append_contact(
                msg, nxt, style=style_dest, world=world, from_facility="APPROACH"
            )
            flight_strip.bind_contact(world, station, dest_icao=dest)
            return msg

        if intent.name == IntentName.READBACK:
            plan = pilot.plan
            if plan and not self.planner.validate_readback_route(intent.transcript, plan):
                return RadioMessage(
                    facility=station.callsign,
                    callsign=cs,
                    text=(
                        f"{cs}, {station.callsign}, readback incorrect, "
                        f"clearance was via {' '.join(plan.waypoints)}."
                    ),
                    expect_readback=True,
                )
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, readback correct.",
            )

        return RadioMessage(
            facility=station.callsign,
            callsign=cs,
            text=f"{cs}, {station.callsign}, go ahead.",
        )

    def _resolve_dest(self, name: str) -> str | None:
        n = " ".join(name.strip().lower().split())
        if n in DEST_BY_NAME:
            return DEST_BY_NAME[n]
        code = re.sub(r"[^a-z0-9]", "", n).upper()
        if code in _KNOWN_DEST_ICAO:
            return code
        return None
