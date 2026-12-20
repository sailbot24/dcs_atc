from __future__ import annotations

from typing import Any

from awacs.director import MissionDirector
from radio.contracts import Intent, IntentName, RadioMessage
from radio.discipline import RadioDiscipline
from radio.facts import RadioFacts
from radio import handoff as handoff_seq
from radio import strip as flight_strip
from radio.router import Station
from world.state import Track, WorldState, is_neutral_coalition


def _bullseye_braa(
    bullseye: tuple[float, float],
    target: Track,
) -> tuple[int, float, int]:
    from world.state import WorldState as WS

    tmp = WS()
    b = tmp.braa(bullseye[0], bullseye[1], target.lat, target.lon)
    alt_k = int(round(target.alt_ft / 1000.0))
    return int(round(b["bearing"])), float(b["range_nm"]), alt_k


class AWACSEngine:
    def __init__(
        self,
        callsign: str = "Overlord",
        bullseye: tuple[float, float] = (41.61, 41.60),
        coalition_id: int = 2,
        *,
        jtac_callsign: str = "Pointer",
        jtac_freq_mhz: float = 138.05,
        aircraft_id: str | None = None,
        stations: list[Station] | None = None,
        recovery_icao: str | None = None,
        discipline: RadioDiscipline | None = None,
        director: MissionDirector | None = None,
    ) -> None:
        self.callsign = callsign
        self.bullseye = bullseye
        self.coalition_id = coalition_id
        self.aircraft_id = aircraft_id
        self.stations = list(stations or [])
        self.recovery_icao = recovery_icao
        self.discipline = discipline or RadioDiscipline.from_env()
        self.director = director or MissionDirector(
            friendly_coalition=coalition_id,
            jtac_callsign=jtac_callsign,
            jtac_freq_mhz=jtac_freq_mhz,
        )

    def handle(self, intent: Intent, world: WorldState, station: Station) -> RadioMessage | None:
        cs = intent.callsign or (world.ownship.callsign if world.ownship else "Aircraft")
        lower = (intent.transcript or "").lower()
        handoff_seq.note_facility_contact(world, station.facility)

        if intent.name == IntentName.ACCEPT_HANDOFF and not handoff_seq.is_listening(world, station):
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=handoff_seq.accept_ack_text(cs, station.callsign, world),
            )

        listening = handoff_seq.is_listening(world, station)
        if listening:
            handoff_seq.mark_arrived(world, station)

        if intent.name in {
            IntentName.CHECK_IN,
            IntentName.CHECK_IN_CAS,
            IntentName.RADAR_CONTACT,
        } or (listening and intent.name in {IntentName.ACCEPT_HANDOFF, IntentName.UNKNOWN, IntentName.READY}):
            return self._check_in(intent, cs, station, world)
        # Bare "checking in" / "with you" already mapped; also catch loose check-in wording
        if intent.name == IntentName.UNKNOWN and any(
            k in lower for k in ("check in", "checking in", "check-in", "on station", "available for tasking")
        ):
            return self._check_in(intent, cs, station, world)

        if intent.name == IntentName.PICTURE:
            return self._picture(cs, station, world)
        if intent.name == IntentName.SAY_AGAIN and self.director.active_task is not None:
            return self._task_message(cs, station, self.director.active_task, world=world)
        if intent.name in {IntentName.BOGEY_DOPE, IntentName.UNKNOWN, IntentName.SAY_AGAIN}:
            if intent.name == IntentName.UNKNOWN and "picture" not in lower:
                if "bogey" not in lower and "braa" not in lower:
                    facts = RadioFacts(
                        facility=station.callsign,
                        callsign=cs,
                        intent="go_ahead",
                        style="mil_us",
                        template_key="go_ahead",
                        fallback_text=f"{cs}, {station.callsign}, go ahead.",
                        slots={"template_facility": "AWACS"},
                    )
                    return RadioMessage(
                        facility=station.callsign,
                        callsign=cs,
                        text=facts.fallback_text,
                        facts=facts.model_dump(),
                    )
            return self._bogey_dope(cs, station, world)
        return RadioMessage(
            facility=station.callsign,
            callsign=cs,
            text=f"{cs}, {station.callsign}, go ahead for check-in, picture, or bogey dope.",
        )

    def _check_in(self, intent: Intent, cs: str, station: Station, world: WorldState) -> RadioMessage:
        # Lenient: never require spoken fuel/ordnance
        if self.discipline.require_checkin_slots():
            need = []
            if "playtime_min" not in intent.slots and "weapons" not in intent.slots:
                need.append("ordnance and playtime")
            if need:
                text = f"{cs}, {station.callsign}, check in with {', '.join(need)}."
                return RadioMessage(facility=station.callsign, callsign=cs, text=text)

        task = self.director.assign_on_checkin(
            world,
            callsign=cs,
            aircraft_id=self.aircraft_id or (world.ownship.type_name if world.ownship else None),
            spoken_slots=intent.slots,
        )
        # Bind CAS target onto world for JTAC/package consumers
        if task.kind == "cas" and task.observer_site is not None and hasattr(world, "active_cas_site"):
            world.active_cas_site = task.observer_site  # type: ignore[attr-defined]
        flight_strip.bind_contact(world, station)
        return self._task_message(cs, station, task, world=world)

    def _task_message(
        self, cs: str, station: Station, task: Any, *, world: WorldState | None = None
    ) -> RadioMessage:
        if task.kind == "cas":
            d = task.detail
            jtac = handoff_seq.next_after(
                "AWACS",
                self.stations,
                context="cas",
                dest_icao=self.recovery_icao,
            )
            jtac_name = (jtac.callsign if jtac else None) or d.get("jtac", "Pointer")
            jtac_freq = (jtac.frequency_mhz if jtac else None) or float(d.get("jtac_freq", 138.05))
            if jtac is None:
                jtac = handoff_seq.HandoffTarget(
                    facility="JTAC_TERMINAL",
                    callsign=str(jtac_name),
                    frequency_mhz=float(jtac_freq),
                )
            handoff_seq.arm_pending(world, jtac, from_facility="AWACS")
            fallback = (
                f"{cs}, {station.callsign}, tasking CAS. Contact {jtac_name} "
                f"on {float(jtac_freq):.3f} for {d.get('target_name', 'target')}."
            )
            facts = RadioFacts(
                facility=station.callsign,
                callsign=cs,
                intent="task_cas",
                style="mil_us",
                template_key="task_cas",
                fallback_text=fallback,
                slots={
                    "template_facility": "AWACS",
                    "jtac": jtac_name,
                    "jtac_freq": float(jtac_freq),
                    "target_name": d.get("target_name", "target"),
                },
                must_include=[f"{float(jtac_freq):.3f}", str(jtac_name)],
                allowed_brevity=["TASKING", "PUSH", "CAS"],
            )
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=fallback,
                facts=facts.model_dump(),
            )
        if task.kind == "cap":
            d = task.detail
            brg = int(d.get("bearing", 0))
            fallback = (
                f"{cs}, {station.callsign}, tasking CAP. Hostile BRAA {brg:03d}, "
                f"{d.get('range_nm', 0)}, angels {d.get('angels', 0)}, {d.get('aspect', 'hot')}."
            )
            facts = RadioFacts(
                facility=station.callsign,
                callsign=cs,
                intent="task_cap",
                style="mil_us",
                template_key="task_cap",
                fallback_text=fallback,
                slots={
                    "template_facility": "AWACS",
                    "bearing": f"{brg:03d}",
                    "range_nm": d.get("range_nm", 0),
                    "angels": d.get("angels", 0),
                    "aspect": d.get("aspect", "hot"),
                },
                must_include=[f"{brg:03d}", "BRAA"],
                allowed_brevity=["CAP", "BRAA", "HOSTILE"],
            )
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=fallback,
                facts=facts.model_dump(),
            )
        if task.kind == "rtb":
            fallback = f"{cs}, {station.callsign}, advise bingo. Recommend RTB, fuel state low."
            dest = self._recovery_dest(world, task)
            if dest and world is not None:
                strip = flight_strip.get_strip(world) or flight_strip.FlightStrip()
                strip.dest_icao = dest
                if strip.origin_icao is None:
                    strip.origin_icao = dest
                flight_strip.set_strip(world, strip)
            recovery = handoff_seq.next_after(
                "AWACS",
                self.stations,
                context="rtb",
                dest_icao=dest,
            )
            slots: dict[str, Any] = {
                "template_facility": "AWACS",
                "recovery_icao": dest or "",
            }
            must_include: list[str] = []
            if recovery:
                suffix = handoff_seq.contact_suffix(recovery, style="military")
                fallback = fallback.rstrip(".") + "." + suffix
                handoff_seq.arm_pending(world, recovery, from_facility="AWACS")
                slots["next"] = recovery.callsign
                slots["freq"] = float(recovery.frequency_mhz)
                must_include = [
                    recovery.callsign,
                    f"{float(recovery.frequency_mhz):.3f}",
                ]
            facts = RadioFacts(
                facility=station.callsign,
                callsign=cs,
                intent="task_rtb",
                style="mil_us",
                template_key="task_rtb" if recovery else None,
                fallback_text=fallback,
                slots=slots,
                must_include=must_include,
                allowed_brevity=["BINGO", "RTB"],
            )
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=fallback,
                facts=facts.model_dump(),
            )
        reason = str((task.detail or {}).get("reason") or "")
        if reason == "no_ownship":
            # Hostiles are in the picture, but a BRAA with no fighter fix is a
            # heading to the wrong place. Stand by until Export has the jet.
            fallback = (
                f"{cs}, {station.callsign}, copy check-in. "
                f"Stand by, no position on you."
            )
            template_key = "check_in_no_position"
        else:
            fallback = f"{cs}, {station.callsign}, copy check-in, picture clean, hold for tasking."
            template_key = "check_in_ack"
        facts = RadioFacts(
            facility=station.callsign,
            callsign=cs,
            intent="check_in_ack",
            style="mil_us",
            template_key=template_key,
            fallback_text=fallback,
            slots={"template_facility": "AWACS"},
        )
        return RadioMessage(
            facility=station.callsign,
            callsign=cs,
            text=fallback,
            facts=facts.model_dump(),
        )

    def _recovery_dest(self, world: WorldState | None, task: Any) -> str | None:
        """Home plate for RTB: task detail → strip origin → theater default.

        Platform seeds ``recovery_icao`` to a theater default (often UGSB). After
        Ground/Tower bind a strip, RTB must follow that origin — not Batumi —
        or Approach/Tower handoff lands at the wrong field.
        """
        detail = (task.detail or {}) if task is not None else {}
        stamped = detail.get("recovery_icao")
        if stamped:
            return str(stamped).upper()
        if world is not None:
            strip = flight_strip.get_strip(world)
            if strip and strip.origin_icao:
                return str(strip.origin_icao).upper()
            if strip and strip.dest_icao:
                return str(strip.dest_icao).upper()
        return self.recovery_icao

    def _hostile_tracks(self, world: WorldState) -> list[Track]:
        out: list[Track] = []
        for tr in world.tracks.values():
            if tr.kind != "air" or tr.human:
                continue
            if is_neutral_coalition(tr.coalition_id):
                continue
            if self.coalition_id is not None and tr.coalition_id == self.coalition_id:
                continue
            if world.ownship and tr.coalition_id == world.ownship.coalition_id:
                continue
            out.append(tr)
        return out

    def _picture(self, cs: str, station: Station, world: WorldState) -> RadioMessage:
        hostiles = self._hostile_tracks(world)
        if not hostiles:
            picture_text = "picture clean."
            text = f"{cs}, {station.callsign}, {picture_text}"
        else:
            origin = self.bullseye
            if world.ownship:
                origin = (world.ownship.lat, world.ownship.lon)

            def rng(tr: Track) -> float:
                return world.braa(origin[0], origin[1], tr.lat, tr.lon)["range_nm"]

            hostiles.sort(key=rng)
            groups = min(3, len(hostiles))
            parts = [f"picture {groups} group{'s' if groups != 1 else ''}."]
            for i, tr in enumerate(hostiles[:3], start=1):
                brg, nm, alt_k = _bullseye_braa(self.bullseye, tr)
                parts.append(f"Group {i}, bullseye {brg:03d} for {nm:.0f}, angels {alt_k}.")
            picture_text = " ".join(parts)
            text = f"{cs}, {station.callsign}, {picture_text}"
        facts = RadioFacts(
            facility=station.callsign,
            callsign=cs,
            intent="picture",
            style="mil_us",
            template_key="picture",
            fallback_text=text,
            slots={"template_facility": "AWACS", "picture_text": picture_text},
            allowed_brevity=["PICTURE"],
        )
        return RadioMessage(facility=station.callsign, callsign=cs, text=text, facts=facts.model_dump())

    def _bogey_dope(self, cs: str, station: Station, world: WorldState) -> RadioMessage:
        hostiles = self._hostile_tracks(world)
        if not hostiles or not world.ownship:
            braa_text = "bogey dope clean."
            text = f"{cs}, {station.callsign}, {braa_text}"
        else:
            o = world.ownship

            def score(tr: Track) -> float:
                return world.braa(o.lat, o.lon, tr.lat, tr.lon)["range_nm"]

            nearest = min(hostiles, key=score)
            b = world.braa(o.lat, o.lon, nearest.lat, nearest.lon)
            brg = int(round(b["bearing"]))
            nm = b["range_nm"]
            alt_k = int(round(nearest.alt_ft / 1000.0))
            aspect = self._aspect(o.heading_deg, brg)
            braa_text = f"braa {brg:03d}, {nm:.0f}, angels {alt_k}, {aspect}, hostile."
            text = f"{cs}, {station.callsign}, {braa_text}"
        facts = RadioFacts(
            facility=station.callsign,
            callsign=cs,
            intent="bogey_dope",
            style="mil_us",
            template_key="bogey_dope",
            fallback_text=text,
            slots={"template_facility": "AWACS", "braa_text": braa_text},
            allowed_brevity=["BOGEY DOPE", "BRAA"],
        )
        return RadioMessage(facility=station.callsign, callsign=cs, text=text, facts=facts.model_dump())

    @staticmethod
    def _aspect(own_hdg: float, bearing_to_target: float) -> str:
        rel = (bearing_to_target - own_hdg + 360.0) % 360.0
        if rel < 45 or rel > 315:
            return "hot"
        if 135 < rel < 225:
            return "cold"
        return "flank"
