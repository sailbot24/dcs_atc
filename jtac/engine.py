from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from jtac.nine_line import NineLine, build_nine_line, game_plan_brief
from jtac.observer import ObserverSite, find_observer_sites, pick_observer_site
from radio.contracts import Intent, IntentName, RadioMessage, Tasking
from radio.router import Station
from world.state import WorldState


class NineLineSink(Protocol):
    def publish_nine_line(
        self,
        nine: NineLine | dict[str, Any],
        *,
        callsign: str = "",
        tasking: str = "",
        terminal: str = "",
        package_name: str = "",
    ) -> Any: ...


@dataclass
class CASState:
    available: bool = False
    playtime_min: int = 30
    phase: str = "idle"
    # idle → checked_in → at_terminal → ready_to_copy → nine_passed → readback_ok → cleared_hot
    target_id: str | None = None
    observer_id: str | None = None
    nine: NineLine | None = None
    assignment: Tasking | None = None
    weapons: str | None = None
    site: ObserverSite | None = None


class JTACEngine:
    """
    Observer-driven CAS:
      Friendly ground unit with hostiles inside observer_radius_nm = observer.
      Nearest hostile to that observer = target. 9-line / game plan built from that pair.

      Facet (tasking)  — check-in, game plan, IP push
      Pointer (terminal) — ready to copy → 9-line → readback 4/6/restrictions → cleared hot
    """

    def __init__(
        self,
        tasking_callsign: str = "Facet",
        terminal_callsign: str = "Pointer",
        friendly_coalition: int = 2,
        ip_name: str = "IP Steel",
        ip_lat: float | None = None,
        ip_lon: float | None = None,
        mark: str = "no mark",
        laser_code: str | None = None,
        kneeboard: NineLineSink | None = None,
        observer_radius_nm: float = 3.0,
    ) -> None:
        self.tasking_callsign = tasking_callsign
        self.terminal_callsign = terminal_callsign
        self.friendly_coalition = friendly_coalition
        self.ip_name = ip_name
        self.ip_lat = ip_lat
        self.ip_lon = ip_lon
        self.mark = mark
        self.laser_code = laser_code
        self.kneeboard = kneeboard
        self.observer_radius_nm = float(observer_radius_nm)
        self.pilots: dict[str, CASState] = {}
        self.last_kneeboard_paths: list[Any] = []
        self.last_sites: list[ObserverSite] = []

    def reset(self) -> None:
        self.pilots.clear()
        self.last_kneeboard_paths = []
        self.last_sites = []

    def scan_sites(self, world: WorldState) -> list[ObserverSite]:
        self.last_sites = find_observer_sites(
            world,
            friendly_coalition=self.friendly_coalition,
            radius_nm=self.observer_radius_nm,
        )
        return list(self.last_sites)

    def handle(self, intent: Intent, world: WorldState, station: Station) -> RadioMessage | None:
        cs = intent.callsign or "Aircraft"
        st = self.pilots.setdefault(cs, CASState())
        facility = station.facility.upper()

        if intent.name == IntentName.UNABLE:
            st.available = False
            st.phase = "idle"
            st.nine = None
            st.assignment = None
            st.target_id = None
            st.observer_id = None
            st.site = None
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, copy unable, abort CAS, you're off the board.",
            )

        if intent.name == IntentName.SAY_AGAIN and st.nine and facility.startswith("JTAC"):
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=st.nine.speak_body(cs, station.callsign),
                tasking=st.assignment,
                expect_readback=True,
            )

        if facility in {"JTAC_TASKING", "JTAC"} or station.callsign.lower() == self.tasking_callsign.lower():
            return self._tasking(intent, cs, st, station, world)

        if facility == "JTAC_TERMINAL" or station.callsign.lower() == self.terminal_callsign.lower():
            return self._terminal(intent, cs, st, station, world)

        return self._tasking(intent, cs, st, station, world)

    def _tasking(
        self,
        intent: Intent,
        cs: str,
        st: CASState,
        station: Station,
        world: WorldState,
    ) -> RadioMessage:
        if intent.name == IntentName.CHECK_IN_CAS or "cas" in intent.transcript.lower():
            st.available = True
            st.weapons = intent.slots.get("weapons")
            play = intent.slots.get("playtime_min")
            if play:
                st.playtime_min = int(play)

            site = self._select_site(world)
            if not site:
                st.phase = "checked_in"
                return RadioMessage(
                    facility=station.callsign,
                    callsign=cs,
                    text=(
                        f"{cs}, {station.callsign}, copy check-in, available for CAS, "
                        f"playtime {st.playtime_min} minutes. "
                        f"No observer with hostiles inside {self.observer_radius_nm:.1f} miles, "
                        f"hold for tasking."
                    ),
                )

            nine = self._make_nine(site, world)
            st.site = site
            st.target_id = site.target.id
            st.observer_id = site.observer.id
            st.nine = nine
            st.phase = "checked_in"
            st.assignment = Tasking(
                kind="cas_game_plan",
                agency=self.tasking_callsign,
                callsign=cs,
                target_id=site.target.id,
                ip_name=nine.line1_ip,
                nine_line=nine.as_dict(),
                text_items={
                    "phase": st.phase,
                    "observer_id": site.observer.id,
                    "observer_name": site.observer.name,
                    "observer_range_nm": site.range_nm,
                },
            )
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=game_plan_brief(
                    cs,
                    station.callsign,
                    self.terminal_callsign,
                    nine,
                    st.playtime_min,
                    observer_name=site.observer.name.replace("_", " "),
                    observer_range_nm=site.range_nm,
                ),
                tasking=st.assignment,
            )

        return RadioMessage(
            facility=station.callsign,
            callsign=cs,
            text=(
                f"{cs}, {station.callsign}, check in with callsign, mission number if any, "
                f"ordnance, and playtime, available for CAS."
            ),
        )

    def _terminal(
        self,
        intent: Intent,
        cs: str,
        st: CASState,
        station: Station,
        world: WorldState,
    ) -> RadioMessage:
        lower = intent.transcript.lower()

        if intent.name == IntentName.REQUEST_NINE_LINE or any(
            k in lower for k in ("ready to copy", "ready for nine", "send nine", "go with nine")
        ):
            return self._pass_nine_line(cs, st, station, world)

        # Target ID is not a release. The brief tells the pilot to call eyes on,
        # then request cleared hot — the ID call must not authorize weapons.
        explicit_hot = any(k in lower for k in ("cleared hot", "request hot", "in hot"))
        sees_target = (
            not explicit_hot
            and "inbound" not in lower
            and any(k in lower for k in ("eyes on", "visual"))
        )
        if sees_target:
            seen = "eyes on" if "eyes on" in lower else "visual"
            if st.phase == "cleared_hot":
                text = f"{cs}, {station.callsign}, copy {seen}, you are cleared hot."
            elif st.phase == "readback_ok":
                text = (
                    f"{cs}, {station.callsign}, copy {seen}. "
                    f"Request cleared hot when ready."
                )
            elif st.phase == "nine_passed":
                text = (
                    f"{cs}, {station.callsign}, copy {seen}. "
                    f"Read back line 4, line 6, and restrictions."
                )
            else:
                text = f"{cs}, {station.callsign}, copy {seen}. Continue."
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=text,
                tasking=st.assignment,
                expect_readback=st.phase == "nine_passed",
            )

        if explicit_hot:
            if st.phase not in {"readback_ok", "cleared_hot"}:
                return RadioMessage(
                    facility=station.callsign,
                    callsign=cs,
                    text=(
                        f"{cs}, {station.callsign}, negative cleared hot, "
                        f"complete 9-line readback first."
                    ),
                    expect_readback=True,
                    tasking=st.assignment,
                )
            st.phase = "cleared_hot"
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=(
                    f"{cs}, {station.callsign}, cleared hot. "
                    f"Pull off {st.nine.line9_egress if st.nine else 'as briefed'}, "
                    f"report BDA."
                ),
                tasking=st.assignment,
            )

        if intent.name == IntentName.READBACK or (
            st.phase == "nine_passed" and intent.name not in {IntentName.READY, IntentName.CHECK_IN_CAS}
        ):
            if st.nine is None:
                return self._pass_nine_line(cs, st, station, world)
            ok, missing = st.nine.readback_ok(intent.transcript)
            if not ok:
                return RadioMessage(
                    facility=station.callsign,
                    callsign=cs,
                    text=(
                        f"{cs}, {station.callsign}, readback incorrect, "
                        f"say again {', '.join(missing)}. "
                        f"Line 4 was {st.nine.line4_elevation_ft}, "
                        f"line 6 was {st.nine.line6_location}, "
                        f"restrictions were {'; '.join(st.nine.restrictions)}."
                    ),
                    tasking=st.assignment,
                    expect_readback=True,
                )
            st.phase = "readback_ok"
            fah = st.nine.final_attack_heading or 0
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=(
                    f"{cs}, {station.callsign}, readback correct. "
                    f"Continue inbound from the IP. "
                    f"Expected final attack heading {fah:03d}. "
                    f"Call in with eyes on, request cleared hot."
                ),
                tasking=st.assignment,
            )

        if intent.name in {IntentName.CHECK_IN_CAS, IntentName.READY} or any(
            k in lower for k in ("inbound", "ip inbound", "with you")
        ):
            if not st.nine:
                site = st.site or self._select_site(world)
                if not site:
                    return RadioMessage(
                        facility=station.callsign,
                        callsign=cs,
                        text=(
                            f"{cs}, {station.callsign}, no observer tasking, "
                            f"hold IP, contact {self.tasking_callsign}."
                        ),
                    )
                st.site = site
                st.nine = self._make_nine(site, world)
                st.target_id = site.target.id
                st.observer_id = site.observer.id
            st.phase = "ready_to_copy"
            st.assignment = Tasking(
                kind="nine_line_standby",
                agency=self.terminal_callsign,
                callsign=cs,
                target_id=st.target_id,
                ip_name=st.nine.line1_ip,
                nine_line=st.nine.as_dict(),
                text_items={"observer_id": st.observer_id},
            )
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=(
                    f"{cs}, {station.callsign}, copy IP inbound. "
                    f"Type 2 control, 9-line follows, advise when ready to copy."
                ),
                tasking=st.assignment,
            )

        if "bda" in lower or "winchester" in lower:
            bda = "copy BDA"
            if "winchester" in lower:
                bda = "copy winchester"
            st.phase = "idle"
            st.available = False
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, {bda}. RTB or push {self.tasking_callsign} for reattack.",
            )

        if st.phase in {"ready_to_copy", "at_terminal"}:
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, advise when ready to copy 9-line.",
            )
        if st.phase == "nine_passed":
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, read back line 4, line 6, and restrictions.",
                expect_readback=True,
                tasking=st.assignment,
            )

        return RadioMessage(
            facility=station.callsign,
            callsign=cs,
            text=(
                f"{cs}, {station.callsign}, report IP inbound, then ready to copy for 9-line."
            ),
        )

    def _pass_nine_line(
        self,
        cs: str,
        st: CASState,
        station: Station,
        world: WorldState,
    ) -> RadioMessage:
        if st.nine is None:
            site = st.site or self._select_site(world)
            if not site:
                return RadioMessage(
                    facility=station.callsign,
                    callsign=cs,
                    text=f"{cs}, {station.callsign}, no observer tasking, hold IP.",
                )
            st.site = site
            st.nine = self._make_nine(site, world)
            st.target_id = site.target.id
            st.observer_id = site.observer.id

        st.phase = "nine_passed"
        st.assignment = Tasking(
            kind="nine_line",
            agency=self.terminal_callsign,
            callsign=cs,
            target_id=st.target_id,
            ip_name=st.nine.line1_ip,
            nine_line=st.nine.as_dict(),
            text_items={"observer_id": st.observer_id},
        )
        if self.kneeboard is not None:
            try:
                self.last_kneeboard_paths = list(
                    self.kneeboard.publish_nine_line(
                        st.nine,
                        callsign=cs,
                        tasking=self.tasking_callsign,
                        terminal=self.terminal_callsign,
                        package_name=st.nine.line1_ip,
                    )
                    or []
                )
            except Exception:
                self.last_kneeboard_paths = []
        return RadioMessage(
            facility=station.callsign,
            callsign=cs,
            text=st.nine.speak_body(cs, station.callsign),
            tasking=st.assignment,
            expect_readback=True,
        )

    def _select_site(self, world: WorldState) -> ObserverSite | None:
        # Prefer the site AWACS (or package export) already bound so terminal
        # control does not silently re-pick a different observer/target pair.
        bound = getattr(world, "active_cas_site", None)
        if isinstance(bound, ObserverSite):
            obs = world.tracks.get(bound.observer.id)
            tgt = world.tracks.get(bound.target.id)
            if obs is not None and tgt is not None:
                brg = world.braa(obs.lat, obs.lon, tgt.lat, tgt.lon)
                rng = float(brg["range_nm"])
                if rng <= self.observer_radius_nm:
                    return ObserverSite(
                        observer=obs,
                        target=tgt,
                        range_nm=rng,
                        bearing_deg=float(brg["bearing"]),
                        hostile_count=int(getattr(bound, "hostile_count", 1) or 1),
                    )
        return pick_observer_site(
            world,
            friendly_coalition=self.friendly_coalition,
            radius_nm=self.observer_radius_nm,
        )

    def _make_nine(self, site: ObserverSite, world: WorldState) -> NineLine:
        # Fixed package IP only if explicitly set; otherwise observer geometry owns IP
        use_fixed_ip = self.ip_lat is not None and self.ip_lon is not None
        return build_nine_line(
            site.target,
            world,
            ip_name=self.ip_name,
            ip_lat=self.ip_lat if use_fixed_ip else None,
            ip_lon=self.ip_lon if use_fixed_ip else None,
            friendly_coalition=self.friendly_coalition,
            mark=self.mark,
            laser_code=self.laser_code,
            observer=site.observer,
        )
