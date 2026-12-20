from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.logging_config import get_logger, log_path, setup_logging, tail_log
from app.platform import Platform
from bridge.ingest import TelemetryIngest
from bridge.install import BRIDGE_VERSION, ensure_all_bridges, install_bridge
from data.loader import load_theater, safe_icao, safe_theater_name
from data.packages import load_packages
from dtc.aircraft import get_aircraft
from dtc.export import export_package, write_to_saved_games
from dtc.package import build_cas_waypoints
from jtac.observer import pick_observer_site
from radio.discipline import RadioDiscipline
from radio.router import Station
from speech.asr import DEFAULT_ASR_ENGINE, asr_backend_label, normalize_asr_engine
from world.state import nearest_airport

log = get_logger("session")

# While Listen is armed, hide ownship after this many seconds without a frame so
# the map does not keep drawing the last Export fix (often a previous field).
_OWNSHIP_STALE_HIDE_S = 30.0


@dataclass
class LogEntry:
    ts: float
    kind: str
    text: str


class ControlSession:
    """In-memory session backing the web control app."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.theater = "caucasus"
        self.callsign = "Colt 11"
        self.aircraft_id = "A-10C_2"
        self.aircraft_detected: str | None = None  # last TypeName / radios aircraft from jet
        self.dtc_dir: str | None = None  # optional override for native DTC export folder
        self.profile = "DCS"
        self.freq_mhz = 249.5
        self.radio1_mhz: float | None = None
        self.radio2_mhz: float | None = None
        self.active_radio = 1  # 1 | 2 — which COM TX uses
        self.kneeboard = True
        self.asr_enabled = False
        self.tts_enabled = False
        self.asr_engine = DEFAULT_ASR_ENGINE
        self.platform: Platform | None = None
        self.ingest: TelemetryIngest | None = None
        self.telemetry_mode = "idle"  # idle | listening | replay
        self.log: list[LogEntry] = []
        self.last_waypoints: list[dict[str, Any]] = []
        self.last_package_meta: dict[str, Any] = {}
        self.discipline = RadioDiscipline.from_env()
        self.bridge_status: dict[str, Any] = {}
        setup_logging()
        self._ensure_bridge()
        self._ensure_platform()

    def _ensure_bridge(self) -> dict[str, Any]:
        try:
            self.bridge_status = ensure_all_bridges(preferred=self.profile)
            log.info(
                "bridge ensure ok=%s updated=%s version=%s profiles=%s",
                self.bridge_status.get("bridge_ok"),
                self.bridge_status.get("updated_any"),
                self.bridge_status.get("bridge_version"),
                [p.get("profile") for p in self.bridge_status.get("profiles") or []],
            )
        except OSError as exc:
            log.exception("bridge ensure failed: %s", exc)
            self.bridge_status = {
                "bridge_version": BRIDGE_VERSION,
                "bridge_ok": False,
                "error": str(exc),
                "profiles": [],
            }
        return self.bridge_status

    def _log(self, kind: str, text: str) -> None:
        self.log.append(LogEntry(ts=time.time(), kind=kind, text=text))
        self.log = self.log[-200:]
        level = log.info
        if kind in {"error", "fail"}:
            level = log.error
        elif kind in {"telemetry", "system"}:
            level = log.info
        elif kind in {"pilot", "radio"}:
            level = log.info
        else:
            level = log.debug
        level("[%s] %s", kind, text)

    def _ensure_platform(self) -> Platform:
        with self.lock:
            if self.platform is None:
                self.platform = Platform(
                    theater=self.theater,
                    callsign=self.callsign,
                    aircraft_id=self.aircraft_id,
                    dcs_profile=self.profile,
                    kneeboard=self.kneeboard,
                    enable_asr=self.asr_enabled,
                    prefer_pocket_tts=self.tts_enabled,
                    asr_engine=self.asr_engine,
                    discipline=self.discipline,
                )
                self.platform.set_tuned_freq(self.freq_mhz)
                self._write_cockpit_hint()
                self._log("system", f"Session ready · {self.aircraft_id} · {self.callsign}")
            return self.platform

    def _write_cockpit_hint(self) -> None:
        try:
            from bridge.install import write_cockpit_hint

            write_cockpit_hint(self.aircraft_id, profile=self.profile)
        except OSError:
            pass

    def _sync_radios_from_world(self) -> None:
        """Pull COM1/COM2 channels from jet telemetry when available."""
        p = self.platform
        if p is None:
            return
        own = p.world.ownship
        r1 = own.radio1_mhz if own is not None else None
        r2 = own.radio2_mhz if own is not None else None
        if r1 is None and r2 is None:
            r1, r2 = p.world._radio_pair(p.world.radios)  # noqa: SLF001
        if r1 is not None:
            self.radio1_mhz = r1
        if r2 is not None:
            self.radio2_mhz = r2
        active = self.radio1_mhz if self.active_radio == 1 else self.radio2_mhz
        if active is not None:
            self.freq_mhz = active
            p.set_tuned_freq(active)
        self._sync_aircraft_from_world()

    def _sync_aircraft_from_world(self) -> None:
        """Auto-select catalog module from live TypeName / cockpit radio sample."""
        from dtc.aircraft import resolve_aircraft_id

        p = self.platform
        if p is None:
            return
        raw = None
        own = p.world.ownship
        if own is not None and own.type_name:
            raw = own.type_name
        radios = p.world.radios or {}
        if not raw:
            raw = radios.get("aircraft")
        if not raw:
            return
        resolved = resolve_aircraft_id(str(raw))
        self.aircraft_detected = str(raw)
        if not resolved or resolved == self.aircraft_id:
            return
        # Switch the catalog module first. If that raises, keep the previous id
        # so the next telemetry poll retries instead of sticking half-applied.
        if self.platform is not None:
            self.platform.set_aircraft(resolved, profile=self.profile)
        self.aircraft_id = resolved
        self._write_cockpit_hint()

    def active_freq_mhz(self) -> float:
        self._sync_radios_from_world()
        if self.active_radio == 2 and self.radio2_mhz is not None:
            return float(self.radio2_mhz)
        if self.radio1_mhz is not None:
            return float(self.radio1_mhz)
        return float(self.freq_mhz)

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            p = self._ensure_platform()
            self._sync_radios_from_world()
            from dtc.aircraft import supports_native_dtc
            from dtc.export import default_dtc_dir

            jet = get_aircraft(self.aircraft_id) or {"id": self.aircraft_id, "name": self.aircraft_id}
            freq = self.active_freq_mhz()
            station = p.router.station_for_freq(freq)
            own = p.world.ownship
            age_s = (time.time() - p.world.updated_at) if p.world.updated_at else None
            own_age_s = (
                (time.time() - p.world.ownship_updated_at) if p.world.ownship_updated_at else None
            )
            own_stale_hidden = bool(
                own is not None
                and self.telemetry_mode == "listening"
                and (own_age_s is None or own_age_s >= _OWNSHIP_STALE_HIDE_S)
            )
            own_for_ui = None if own_stale_hidden else own
            kb_paths = [str(x) for x in (p.kneeboard.last_paths or [])]
            dtc_path = self.dtc_dir or str(default_dtc_dir(self.profile))
            return {
                "theater": self.theater,
                "callsign": self.callsign,
                "aircraft": jet,
                "aircraft_detected": self.aircraft_detected,
                "aircraft_auto": bool(self.aircraft_detected),
                "supports_native_dtc": supports_native_dtc(jet if isinstance(jet, dict) else None),
                "dtc_dir": dtc_path,
                "profile": self.profile,
                "freq_mhz": freq,
                "radio1_mhz": self.radio1_mhz,
                "radio2_mhz": self.radio2_mhz,
                "active_radio": self.active_radio,
                "radios_source": "jet" if (self.radio1_mhz or self.radio2_mhz) else "manual",
                "discipline": self.discipline.as_dict(),
                "bridge_version": BRIDGE_VERSION,
                "bridge_ok": bool(self.bridge_status.get("bridge_ok")),
                "bridge": self.bridge_status,
                "log_path": str(log_path()) if log_path() else None,
                "active_task": (
                    None
                    if not p.awacs.director.active_task
                    else p.awacs.director.active_task.as_dict()
                ),
                "kneeboard_enabled": self.kneeboard,
                "kneeboard_brief": p.kneeboard.brief_number,
                "kneeboard_paths": kb_paths,
                "telemetry_mode": self.telemetry_mode,
                "station": None
                if station is None
                else {
                    "callsign": station.callsign,
                    "facility": station.facility,
                    "agency": station.agency,
                    "frequency_mhz": station.frequency_mhz,
                },
                "atis": self._atis_tune_info(freq, p),
                "ownship": None
                if own_for_ui is None
                else {
                    "callsign": own_for_ui.callsign,
                    "lat": own_for_ui.lat,
                    "lon": own_for_ui.lon,
                    "alt_ft": own_for_ui.alt_ft,
                    "heading_deg": own_for_ui.heading_deg,
                    "on_ground": own_for_ui.on_ground,
                    "type_name": own_for_ui.type_name,
                    "radio1_mhz": own_for_ui.radio1_mhz,
                    "radio2_mhz": own_for_ui.radio2_mhz,
                },
                "position": self._position_debug(
                    p,
                    own_for_ui=own_for_ui,
                    own_held=own,
                    own_stale_hidden=own_stale_hidden,
                    frame_age_s=age_s,
                    own_age_s=own_age_s,
                    telemetry_mode=self.telemetry_mode,
                ),
                "tracks": len(p.world.tracks),
                "sortie": self._sortie_glance(p),
                "voice": {
                    "mode": "ptt+text",
                    "asr_enabled": self.asr_enabled,
                    "tts_enabled": self.tts_enabled,
                    "asr_engine": self.asr_engine,
                    "asr_backend": asr_backend_label(self.asr_engine, enabled=self.asr_enabled),
                    "tts_backend": "pocket-tts (local stream)" if self.tts_enabled else "silent/template",
                    "nlu": "constrained grammar (no LLM on hot path)",
                    "web_note": "PTT binds live under Settings (COM1/COM2 key or HOTAS). Hold to TX on that radio; jet channels when telemetry is live. ATIS auto-plays while tuned. First PTT arms ASR/TTS; engine stays resident.",
                },
                "log": [{"ts": e.ts, "kind": e.kind, "text": e.text} for e in self.log[-50:]],
            }

    def map_snapshot(self) -> dict[str, Any]:
        with self.lock:
            p = self._ensure_platform()
            theater = p.theater
            agencies = theater["agencies"]
            friendly = int(agencies.get("jtac", {}).get("friendly_coalition", 2))
            bull = agencies.get("awacs", {}).get("bullseye") or {}
            jtac = agencies.get("jtac", {})
            packages = load_packages(self.theater)
            own = p.world.ownship
            age_s = (time.time() - p.world.updated_at) if p.world.updated_at else None
            own_age_s = (
                (time.time() - p.world.ownship_updated_at) if p.world.ownship_updated_at else None
            )
            fresh = bool(
                p.world.updated_at
                and age_s is not None
                and age_s < 2.5
                and self.telemetry_mode == "listening"
            )
            # Hide when the *position* is old — frame age alone is wrong because
            # radio/weather ticks refresh updated_at without a new lat/lon.
            own_stale_hidden = bool(
                own is not None
                and self.telemetry_mode == "listening"
                and (own_age_s is None or own_age_s >= _OWNSHIP_STALE_HIDE_S)
            )
            own_for_map = None if own_stale_hidden else own
            airport_rows = [
                {
                    "icao": a["icao"],
                    "name": a["name"],
                    "kind": a.get("kind", "civilian"),
                    "airspace": a.get("airspace")
                    or ("military" if a.get("kind") == "military" else "class_d"),
                    "lat": a["lat"],
                    "lon": a["lon"],
                    "elev_ft": a.get("elev_ft", 0),
                    "active_runway": a.get("active_runway"),
                }
                for a in theater["airports"]["airports"]
            ]
            near = None
            if own_for_map is not None:
                near = nearest_airport(own_for_map.lat, own_for_map.lon, airport_rows)
            tracks = []
            for t in p.world.tracks.values():
                # Skip duplicate of ownship when ids match or same human near ownship
                if own and (
                    t.id == own.unit_key
                    or (t.human and abs(t.lat - own.lat) < 1e-4 and abs(t.lon - own.lon) < 1e-4)
                ):
                    continue
                side = "unknown"
                if t.coalition_id is not None:
                    side = "friendly" if int(t.coalition_id) == friendly else "hostile"
                tracks.append(
                    {
                        "id": t.id,
                        "name": t.name,
                        "lat": t.lat,
                        "lon": t.lon,
                        "alt_ft": t.alt_ft,
                        "heading_deg": t.heading_deg,
                        "kind": t.kind,
                        "side": side,
                        "coalition_id": t.coalition_id,
                        "human": t.human,
                    }
                )
            return {
                "theater": self.theater,
                "map": theater.get("map") or {},
                "airports": airport_rows,
                "stations": [
                    {
                        "callsign": s.callsign,
                        "facility": s.facility,
                        "agency": s.agency,
                        "frequency_mhz": s.frequency_mhz,
                        "airport_icao": s.airport_icao,
                    }
                    for s in p.router.stations
                ],
                "navaids": [
                    {
                        "id": n["id"],
                        "name": n.get("name"),
                        "type": n.get("type"),
                        "lat": n["lat"],
                        "lon": n["lon"],
                    }
                    for n in theater["navdata"].get("navaids", [])
                    if "lat" in n and "lon" in n
                ],
                "bullseye": {"lat": bull["lat"], "lon": bull["lon"]} if bull else None,
                "jtac_ip": {
                    "name": jtac.get("ip_name", "IP"),
                    "lat": jtac["ip"]["lat"],
                    "lon": jtac["ip"]["lon"],
                }
                if jtac.get("ip")
                else None,
                "packages": [
                    {
                        "id": pkg.get("id"),
                        "name": pkg.get("name"),
                        "ip": pkg.get("ip"),
                        "ip_name": pkg.get("ip_name"),
                        "default_target": pkg.get("default_target"),
                    }
                    for pkg in packages
                ],
                "ownship": None
                if own_for_map is None
                else {
                    "callsign": own_for_map.callsign,
                    "lat": own_for_map.lat,
                    "lon": own_for_map.lon,
                    "alt_ft": own_for_map.alt_ft,
                    "heading_deg": own_for_map.heading_deg,
                    "on_ground": own_for_map.on_ground,
                },
                "nearest_airport": near,
                "position": self._position_debug(
                    p,
                    own_for_ui=own_for_map,
                    own_held=own,
                    own_stale_hidden=own_stale_hidden,
                    frame_age_s=age_s,
                    own_age_s=own_age_s,
                    nearest=near,
                    telemetry_mode=self.telemetry_mode,
                ),
                "tracks": tracks,
                "waypoints": list(self.last_waypoints),
                "package_meta": dict(self.last_package_meta),
                "friendly_coalition": friendly,
                "mission_airdromes": [
                    {
                        "id": str(a.get("id") or a.get("name") or i),
                        "name": str(a.get("name") or f"AD{i}"),
                        "lat": float(a.get("lat") or 0.0),
                        "lon": float(a.get("lon") or 0.0),
                        "alt_ft": float(a.get("alt") or 0.0) * 3.28084,
                        "heading_deg": float(a.get("heading_deg") or 0.0),
                    }
                    for i, a in enumerate(p.world.airdromes or [])
                    if a.get("lat") is not None and a.get("lon") is not None
                ],
                "weather": dict(p.world.weather or {}),
                "radios": dict(p.world.radios or {}),
                "mission": {
                    "name": p.world.mission_name or p.mission_name,
                    "source": (
                        "live"
                        if fresh
                        else ("replay" if p.world.updated_at else "none")
                    ),
                    "has_picture": bool(tracks or p.world.airdromes or own_for_map),
                },
                "jtac_observers": [s.as_dict() for s in p.jtac.scan_sites(p.world)],
                "jtac_observer_radius_nm": p.jtac.observer_radius_nm,
                # Map defaults to mission picture; package planning is opt-in in the UI
                "show_package_default": False,
                "airports_catalog": p.airport_catalog(),
                "live": {
                    "telemetry_mode": self.telemetry_mode,
                    "model_time": p.world.model_time,
                    "updated_at": p.world.updated_at,
                    "age_s": age_s,
                    "ownship_age_s": own_age_s,
                    "fresh": fresh,
                    "ownship_stale_hidden": own_stale_hidden,
                    "position_source": (
                        "held_stale"
                        if own_stale_hidden
                        else (
                            p.world.ownship_source
                            if own_for_map
                            else ("idle" if self.telemetry_mode == "idle" else "none")
                        )
                    ),
                    "track_count": len(tracks),
                    "airdrome_count": len(p.world.airdromes or []),
                    "mission_name": p.world.mission_name or p.mission_name,
                },
            }

    @staticmethod
    def _position_debug(
        p: Platform,
        *,
        own_for_ui: Any,
        own_held: Any,
        own_stale_hidden: bool,
        frame_age_s: float | None,
        own_age_s: float | None,
        nearest: dict[str, Any] | None = None,
        telemetry_mode: str = "idle",
    ) -> dict[str, Any]:
        """Where the drawn jet lat/lon came from — for the Control/Map debug strip."""
        mode = (telemetry_mode or "idle").lower()
        if own_stale_hidden and own_held is not None:
            source = "held_stale"
            ref = own_held
        elif own_for_ui is not None:
            source = p.world.ownship_source or "export"
            ref = own_for_ui
        elif mode == "idle":
            # Not listening — there is no Export path. Never imply a home field.
            source = "idle"
            ref = None
        else:
            source = "none"
            ref = None
        near = nearest
        if near is None and ref is not None:
            near = nearest_airport(
                ref.lat,
                ref.lon,
                p.theater["airports"]["airports"],
            )
        return {
            "source": source,
            "label": {
                "idle": "NO TELEMETRY · Listen not started",
                "none": "NO FIX · Listen on · waiting for Export",
                "export": "LIVE EXPORT",
                "human_unit": "HUMAN UNIT (Export self-data missing)",
                "held_stale": "HELD STALE · last fix aged out",
            }.get(source, source),
            "telemetry_mode": mode,
            "lat": None if ref is None else ref.lat,
            "lon": None if ref is None else ref.lon,
            "frame_age_s": frame_age_s,
            "ownship_age_s": own_age_s,
            "nearest_icao": None if not near else near.get("icao"),
            "nearest_name": None if not near else near.get("name"),
            "nearest_range_nm": None if not near else near.get("range_nm"),
            "bridge_version": BRIDGE_VERSION,
            "hint": (
                "Click Listen :19090 under Settings (web auto-starts it; if this stays Idle, UDP bind failed)."
                if source == "idle"
                else (
                    "Sit in the jet with Export bridge loaded; DCS must be running the mission."
                    if source == "none"
                    else None
                )
            ),
        }

    def configure(self, req: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            restart = False
            if "theater" in req and req["theater"] != self.theater:
                self.theater = safe_theater_name(str(req["theater"]))
                restart = True
            if "callsign" in req:
                self.callsign = str(req["callsign"])
            if "profile" in req:
                from bridge.install import safe_profile_name

                new_profile = safe_profile_name(str(req["profile"]))
                if new_profile != self.profile:
                    self.profile = new_profile
                    self._ensure_bridge()
            if "kneeboard" in req:
                self.kneeboard = bool(req["kneeboard"])
            if "aircraft" in req:
                self.aircraft_id = str(req["aircraft"])
            if "dtc_dir" in req:
                raw_dir = req["dtc_dir"]
                if raw_dir is None or str(raw_dir).strip() == "":
                    self.dtc_dir = None
                else:
                    self.dtc_dir = str(Path(str(raw_dir)).expanduser())
            if "discipline" in req and req["discipline"] is not None:
                self.discipline = RadioDiscipline.from_value(str(req["discipline"]))
                if self.platform is not None:
                    self.platform.set_discipline(self.discipline)
            if "active_radio" in req:
                ar = int(req["active_radio"])
                if ar in (1, 2):
                    self.active_radio = ar
            if "profile" in req and req["profile"] != self.profile:
                # profile handled below; re-ensure bridge for new profile
                pass
            if "radio1_mhz" in req and req["radio1_mhz"] is not None:
                self.radio1_mhz = float(req["radio1_mhz"])
            if "radio2_mhz" in req and req["radio2_mhz"] is not None:
                self.radio2_mhz = float(req["radio2_mhz"])
            if "freq_mhz" in req and req["freq_mhz"] is not None:
                # Manual override lands on the active COM when jet not feeding
                self.freq_mhz = float(req["freq_mhz"])
                if self.active_radio == 2:
                    self.radio2_mhz = self.freq_mhz
                else:
                    self.radio1_mhz = self.freq_mhz
            voice_changed = False
            if "asr_enabled" in req:
                self.asr_enabled = bool(req["asr_enabled"])
                voice_changed = True
            if "tts_enabled" in req:
                self.tts_enabled = bool(req["tts_enabled"])
                voice_changed = True
            if "asr_engine" in req and req["asr_engine"] is not None:
                new_engine = normalize_asr_engine(str(req["asr_engine"]))
                if new_engine != self.asr_engine:
                    self.asr_engine = new_engine
                    voice_changed = True

            if restart or self.platform is None:
                self.platform = None
                self._ensure_platform()
            else:
                assert self.platform is not None
                self.platform.router.pilot_callsign = self.callsign
                self.platform.set_aircraft(self.aircraft_id, profile=self.profile)
                self.platform.kneeboard.configure(enabled=self.kneeboard)
                if voice_changed:
                    self.platform.configure_speech(
                        enable_asr=self.asr_enabled,
                        prefer_pocket_tts=self.tts_enabled,
                        asr_engine=self.asr_engine,
                    )
            self._write_cockpit_hint()
            freq = self.active_freq_mhz()
            self.platform.set_tuned_freq(freq)
            self._log(
                "system",
                f"Configured {self.aircraft_id} / {self.callsign} · COM{self.active_radio} "
                f"{freq:.3f} (ASR={'on' if self.asr_enabled else 'off'}/{self.asr_engine} "
                f"TTS={'on' if self.tts_enabled else 'off'})",
            )
            return self.snapshot()

    def stations(self) -> list[dict[str, Any]]:
        p = self._ensure_platform()
        return [
            {
                "callsign": s.callsign,
                "facility": s.facility,
                "agency": s.agency,
                "frequency_mhz": s.frequency_mhz,
                "airport_icao": s.airport_icao,
            }
            for s in p.router.stations
        ]

    def charts_index(self) -> dict[str, Any]:
        p = self._ensure_platform()
        nets = (p.theater.get("taxi_networks") or {}).get("airports") or {}
        items = []
        for a in p.theater["airports"]["airports"]:
            icao = a["icao"]
            net = nets.get(icao) or {}
            items.append(
                {
                    "icao": icao,
                    "name": a["name"],
                    "kind": a.get("kind"),
                    "airspace": a.get("airspace"),
                    "sign_source": net.get("sign_source") or "derived",
                    "active_runway": a.get("active_runway"),
                }
            )
        return {"theater": self.theater, "charts": items}

    def chart_for_icao(self, icao: str, *, publish_kneeboard: bool = False) -> dict[str, Any] | None:
        from charts.taxi_render import apply_path_highlight, render_taxi_svg, theater_charts_dir

        p = self._ensure_platform()
        key = safe_icao(icao)
        if key is None:
            return None
        nets = (p.theater.get("taxi_networks") or {}).get("airports") or {}
        net = nets.get(key)
        if not net:
            return None
        charts_root = theater_charts_dir(self.theater).resolve()
        svg_path = (charts_root / f"{key}.svg").resolve()
        if not svg_path.is_relative_to(charts_root):
            return None

        # Path comes from the ATC engine (graph → canned fallback); UI only paints.
        engine = p.atc_by_icao.get(key)
        path: dict[str, Any]
        if engine is not None:
            path = engine.chart_taxi_path(world=p.world, callsign=self.callsign)
        else:
            active_fallback = str(net.get("active_runway") or "")
            routes_fb = net.get("routes") or {}
            path = {
                "runway": active_fallback,
                "node_path": [],
                "taxiway_names": list(
                    routes_fb.get(f"to_runway_{active_fallback}")
                    or next(
                        (v for k, v in routes_fb.items() if k.startswith("to_runway_")),
                        [],
                    )
                ),
                "hold_short_node": None,
                "start_node": None,
                "source": "canned",
            }

        if svg_path.exists():
            svg = apply_path_highlight(svg_path.read_text(encoding="utf-8"), net, path)
        else:
            svg = render_taxi_svg(net, path=path)

        # Kneeboard publish is opt-in — avoid writing Saved Games on every chart GET
        paths: list = []
        if publish_kneeboard:
            paths = p.publish_taxi_for_icao(key)
        freqs = [
            {
                "facility": s.facility,
                "callsign": s.callsign,
                "frequency_mhz": s.frequency_mhz,
            }
            for s in p.router.stations
            if (s.airport_icao or "") == key
        ]
        active = path.get("runway") or net.get("active_runway")
        routes = net.get("routes") or {}
        route_active = list(path.get("taxiway_names") or []) or (
            routes.get(f"to_runway_{active}")
            or next((v for k, v in routes.items() if k.startswith("to_runway_")), [])
        )
        return {
            "icao": key,
            "name": net.get("name"),
            "sign_source": net.get("sign_source"),
            "active_runway": active,
            "routes": routes,
            "taxiways": net.get("taxiways") or [],
            "hold_shorts": net.get("hold_shorts") or [],
            "frequencies": freqs,
            "svg": svg,
            "kneeboard_paths": [str(x) for x in paths],
            "route_active": route_active,
            "path": path,
        }

    def _sortie_glance(self, p: Platform) -> dict[str, Any]:
        """Read-only phase / last clearance / strip for the Control card.

        Engines remain source of truth; UI only displays these fields.
        """
        from radio import strip as flight_strip
        from radio.phraseology import speak_clearance

        strip = flight_strip.get_strip(p.world)
        cs = self.callsign
        eng = None
        if strip and strip.last_icao:
            eng = p.atc_by_icao.get(strip.last_icao)
        if eng is None:
            for candidate in p.atc_by_icao.values():
                if cs in candidate.states:
                    eng = candidate
                    break
        if eng is None:
            eng = p.atc

        phase = None
        last_clearance: dict[str, Any] | None = None
        st = eng.states.get(cs) if eng else None
        if st is not None:
            phase = st.phase
            if st.last_clearance is not None:
                clr = st.last_clearance
                fac_cs = clr.facility
                icao = (strip.last_icao if strip else None) or getattr(eng, "airport_icao", None)
                fac = (strip.last_facility if strip else None) or clr.facility
                if icao and fac:
                    for s in p.router.stations:
                        if (
                            s.facility.upper() == str(fac).upper()
                            and (s.airport_icao or "").upper() == str(icao).upper()
                        ):
                            fac_cs = s.callsign
                            break
                last_clearance = {
                    **clr.model_dump(),
                    "text": speak_clearance(
                        fac_cs, clr, style=getattr(eng, "style", "civilian")
                    ),
                }

        return {
            "phase": phase,
            "last_clearance": last_clearance,
            "flight_strip": strip.as_dict() if strip else None,
        }

    def _atis_station(self, freq_mhz: float, p: Platform | None = None) -> Station | None:
        plat = p or self._ensure_platform()
        for s in plat.router.stations:
            if s.facility.upper() == "ATIS" and abs(float(s.frequency_mhz) - float(freq_mhz)) < 0.001:
                return s
        return None

    def _atis_tune_info(self, freq_mhz: float, p: Platform) -> dict[str, Any] | None:
        st = self._atis_station(freq_mhz, p)
        if st is None:
            return None
        eng = p.atc_by_icao.get(st.airport_icao or "") or p.atc
        letter = "G"
        if self.callsign in eng.states:
            letter = eng.states[self.callsign].atis_letter
        elif eng.states:
            letter = next(iter(eng.states.values())).atis_letter
        else:
            letter = eng._state(self.callsign).atis_letter  # noqa: SLF001
        return {
            "tuned": True,
            "freq_mhz": float(st.frequency_mhz),
            "callsign": st.callsign,
            "icao": st.airport_icao,
            "letter": letter,
            "airport": eng.airport_name,
        }

    def atis_for_freq(self, freq_mhz: float | None = None) -> dict[str, Any] | None:
        """Build spoken ATIS for a frequency (active COM if omitted)."""
        with self.lock:
            p = self._ensure_platform()
            freq = float(freq_mhz) if freq_mhz is not None else self.active_freq_mhz()
            station = self._atis_station(freq, p)
            if station is None:
                return None
            if not self.tts_enabled:
                self.tts_enabled = True
                p.configure_speech(enable_asr=self.asr_enabled, prefer_pocket_tts=True)
                self._log("system", "ATIS armed local TTS")

            eng = p.atc_by_icao.get(station.airport_icao or "") or p.atc
            msg = eng.build_atis(p.world, station_callsign=station.callsign, callsign=self.callsign)
            msg = p.speech._render(msg)  # noqa: SLF001
            audio, _ttfb = p.speech.tts.speak(msg.text)
            from speech.pipeline import SpeechResult
            from speech.metrics import LatencyStats
            from radio.contracts import Intent, IntentName

            result = SpeechResult(
                transcript="[ATIS listen]",
                intent=Intent(name=IntentName.UNKNOWN, callsign=self.callsign, transcript="atis"),
                message=msg,
                latency=LatencyStats(),
                audio=audio,
                sample_rate=p.speech.tts.sample_rate,
            )
            letter = eng._state(self.callsign).atis_letter  # noqa: SLF001
            payload = {
                "station": {
                    "callsign": station.callsign,
                    "facility": station.facility,
                    "frequency_mhz": station.frequency_mhz,
                    "airport_icao": station.airport_icao,
                },
                "text": msg.text,
                "reply": msg.text,
                "letter": letter,
                "icao": station.airport_icao,
                "airport": eng.airport_name,
                "freq_mhz": float(station.frequency_mhz),
            }
            log.info("ATIS broadcast %s %s letter=%s", station.callsign, station.frequency_mhz, letter)
            return self._attach_reply_audio(payload, result)

    def transmit(self, text: str, freq_mhz: float | None = None) -> dict[str, Any]:
        with self.lock:
            p = self._ensure_platform()
            if not self.tts_enabled:
                self.tts_enabled = True
                p.configure_speech(
                    enable_asr=self.asr_enabled,
                    prefer_pocket_tts=True,
                )
                self._log("system", "Text TX armed local TTS")
            freq = float(freq_mhz) if freq_mhz is not None else self.active_freq_mhz()
            self.freq_mhz = freq
            p.set_tuned_freq(freq)
            self._log("pilot", f"[COM{self.active_radio} {freq:.3f}] {text}")
            log.info(
                "TX text com=%s freq=%.3f discipline=%s text=%r",
                self.active_radio,
                freq,
                self.discipline.name,
                text[:240],
            )
            result = p.speech.handle_text(text, freq_mhz=freq)
            log.info(
                "RX text intent=%s facility=%s reply=%r latency_ms=%.1f",
                result.intent.name.value,
                result.message.facility,
                (result.message.text or "")[:240],
                result.latency.total_ms,
            )
            return self._attach_reply_audio(self._finish_radio(result), result)

    def transmit_audio(
        self,
        audio: Any,
        sample_rate: int = 16000,
        freq_mhz: float | None = None,
        *,
        arm_voice: bool = True,
    ) -> dict[str, Any]:
        """Browser / PTT path: PCM → ASR → NLU → engines → TTS WAV."""
        import numpy as np

        from speech.audio_io import resample_mono

        with self.lock:
            p = self._ensure_platform()
            if arm_voice and (not self.asr_enabled or not self.tts_enabled):
                self.asr_enabled = True
                self.tts_enabled = True
                p.configure_speech(enable_asr=True, prefer_pocket_tts=True)
                self._log("system", "PTT armed local ASR + TTS")
            freq = float(freq_mhz) if freq_mhz is not None else self.active_freq_mhz()
            self.freq_mhz = freq
            p.set_tuned_freq(freq)

            pcm = np.asarray(audio, dtype=np.float32).reshape(-1)
            if sample_rate != 16000:
                pcm = resample_mono(pcm, sample_rate, 16000)
                sample_rate = 16000
            if len(pcm) < int(0.15 * sample_rate):
                raise ValueError("PTT clip too short")

            log.info(
                "TX audio com=%s freq=%.3f samples=%d sr=%d",
                self.active_radio,
                freq,
                len(pcm),
                sample_rate,
            )
            result = p.speech.handle_audio(pcm, sample_rate=sample_rate, freq_mhz=freq)
            if not (result.transcript or "").strip():
                log.warning("PTT: no speech detected (asr_ms=%.1f)", result.latency.asr_ms)
                raise ValueError("no speech detected")
            log.info(
                "RX audio transcript=%r intent=%s facility=%s reply=%r asr_ms=%.1f total_ms=%.1f",
                (result.transcript or "")[:240],
                result.intent.name.value,
                result.message.facility,
                (result.message.text or "")[:240],
                result.latency.asr_ms,
                result.latency.total_ms,
            )
            return self._attach_reply_audio(self._finish_radio(result), result)

    def _attach_reply_audio(self, payload: dict[str, Any], result: Any) -> dict[str, Any]:
        import base64

        import numpy as np

        from speech.audio_io import float_to_wav_bytes

        wav = float_to_wav_bytes(
            result.audio if result.audio is not None else np.zeros(0, dtype=np.float32),
            result.sample_rate or 24000,
        )
        payload["audio_wav_b64"] = base64.b64encode(wav).decode("ascii")
        payload["audio_sample_rate"] = int(result.sample_rate or 24000)
        return payload

    def _finish_radio(self, result: Any) -> dict[str, Any]:
        p = self._ensure_platform()
        reply = result.message.text
        self._log("pilot", result.transcript)
        self._log("radio", f"{result.message.facility}: {reply}")
        kb = []
        if p.jtac.last_kneeboard_paths:
            kb = [str(x) for x in p.jtac.last_kneeboard_paths]
            self._log("kneeboard", f"Updated brief #{p.kneeboard.brief_number}")
            p.jtac.last_kneeboard_paths = []
        return {
            "transcript": result.transcript,
            "intent": result.intent.name.value,
            "reply": reply,
            "facility": result.message.facility,
            "expect_readback": result.message.expect_readback,
            "latency": result.latency.as_dict(),
            "kneeboard_paths": kb,
            "state": self.snapshot(),
        }

    def generate_package(self, req: dict[str, Any]) -> dict[str, Any]:
        packages = load_packages(self.theater)
        pkg = packages[int(req.get("package_index", 0))]
        bull = None
        if req.get("include_bullseye"):
            bull = load_theater(self.theater)["agencies"]["awacs"]["bullseye"]

        lat = req.get("lat")
        lon = req.get("lon")
        elev = req.get("elev_ft", 0)
        target_name = str(req.get("target_name") or "TGT")
        auto_target = False
        if lat is None or lon is None or lat == "" or lon == "":
            p = self._ensure_platform()
            site = getattr(p.world, "active_cas_site", None) or pick_observer_site(
                p.world,
                friendly_coalition=p.jtac.friendly_coalition,
                radius_nm=p.jtac.observer_radius_nm,
            )
            if site is None:
                raise ValueError("No observer/target available for auto package")
            lat = site.target.lat
            lon = site.target.lon
            elev = site.target.alt_ft
            target_name = site.target.name or target_name
            auto_target = True
            p.world.active_cas_site = site

        wps, meta = build_cas_waypoints(
            package=pkg,
            target_lat=float(lat),
            target_lon=float(lon),
            target_elev_ft=float(elev or 0),
            target_name=target_name,
            theater=self.theater.title(),
            include_bullseye=bool(req.get("include_bullseye")),
            bullseye=bull,
            include_hold=bool(req.get("include_hold", True)),
        )
        meta["auto_target"] = auto_target
        jet = get_aircraft(self.aircraft_id)
        meta["aircraft"] = self.aircraft_id
        meta["aircraft_name"] = (jet or {}).get("name", self.aircraft_id)
        meta["dcs_profile"] = self.profile
        meta["callsign"] = self.callsign
        wdicts = [w.as_dict() for w in wps]
        with self.lock:
            self.last_waypoints = wdicts
            self.last_package_meta = dict(meta)
        return {
            "waypoints": wdicts,
            "meta": meta,
            "aircraft_profile": jet,
        }

    def export_package(self, req: dict[str, Any]) -> dict[str, Any]:
        gen = self.generate_package(req)
        from dtc.package import CasWaypoint

        wps = [CasWaypoint(**w) for w in gen["waypoints"]]
        meta = gen["meta"]
        files = export_package(
            wps,
            meta,
            aircraft=self.aircraft_id,
            theater=self.theater.title(),
        )
        written = write_to_saved_games(
            files,
            profile=self.profile,
            also_local=Path("exports"),
            dtc_dir=Path(self.dtc_dir) if self.dtc_dir else None,
        )
        self._log("export", f"Wrote {len(written)} files for {self.aircraft_id}")
        return {"written": [str(p) for p in written], "files": list(files.keys()), "meta": meta}

    def start_telemetry(self, port: int = 19090) -> dict[str, Any]:
        with self.lock:
            p = self._ensure_platform()
            listen_port = int(port)
            if listen_port < 1024 or listen_port > 65535:
                raise ValueError(f"telemetry port out of range: {port}")
            if self.ingest:
                self.ingest.stop()
            def _on_frame(frame):
                # No session lock: stop_telemetry joins this thread while holding it.
                p.ingest_frame(frame)
                if frame.seq % 25 == 0:
                    o = p.world.ownship
                    log.debug(
                        "telemetry seq=%s tracks=%d ownship=%s fuel_kg=%s weapons=%s r1=%s r2=%s",
                        frame.seq,
                        len(p.world.tracks),
                        None if o is None else o.callsign,
                        None if o is None else o.fuel_kg,
                        None if o is None else o.weapons_tag,
                        None if o is None else o.radio1_mhz,
                        None if o is None else o.radio2_mhz,
                    )

            # Drop any Replay-sample / previous-sortie lat/lon so Batumi cannot
            # keep looking live while new Export frames only carry radios.
            p.world.clear_ownship_position()
            self.ingest = TelemetryIngest(port=listen_port, on_frame=_on_frame)
            self.ingest.start()
            self.telemetry_mode = "listening"
            self._log("telemetry", f"Listening UDP :{listen_port} · cleared held ownship")
            return self.snapshot()

    def stop_telemetry(self) -> dict[str, Any]:
        with self.lock:
            if self.ingest:
                self.ingest.stop()
                self.ingest = None
            self.telemetry_mode = "idle"
            self._log("telemetry", "Stopped")
            return self.snapshot()

    def replay_telemetry(self, path: str) -> dict[str, Any]:
        with self.lock:
            p = self._ensure_platform()
            safe = self._safe_replay_path(path)
            ingest = TelemetryIngest(on_frame=p.ingest_frame)
            frames = list(ingest.replay_file(safe, realtime=False))
            self.telemetry_mode = "idle"
            self._log("telemetry", f"Replayed {len(frames)} frames from {safe}")
            return self.snapshot()

    @staticmethod
    def _safe_replay_path(path: str | Path) -> Path:
        """Only allow JSONL replay files under the repo data/ tree."""
        data_root = (Path(__file__).resolve().parent.parent / "data").resolve()
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = (Path.cwd() / candidate).resolve()
        else:
            candidate = candidate.resolve()
        if not candidate.is_relative_to(data_root):
            raise ValueError("replay path must be under the project data/ directory")
        if candidate.suffix.lower() not in {".jsonl", ".json"}:
            raise ValueError("replay path must be a .jsonl or .json file")
        if not candidate.is_file():
            raise FileNotFoundError(f"missing replay file: {path}")
        return candidate

    def install_dcs_bridge(self) -> dict[str, Any]:
        written = install_bridge(profile=self.profile)
        self.bridge_status = ensure_all_bridges(preferred=self.profile)
        self._log("system", f"Installed DCS bridge v{BRIDGE_VERSION} into profile {self.profile}")
        return {
            "written": {k: str(v) for k, v in written.items()},
            "bridge_version": BRIDGE_VERSION,
            "bridge": self.bridge_status,
        }

    def diagnostic_logs(self, n: int = 200) -> dict[str, Any]:
        return {
            **tail_log(n),
            "session_log": [
                {"ts": e.ts, "kind": e.kind, "text": e.text} for e in self.log[-n:]
            ],
        }

    def reset_sortie(self, *, keep_picture: bool = True, clear_log: bool = True) -> dict[str, Any]:
        """
        Clear radio/mission history so a respawn or retry starts clean.
        Keeps aircraft, freqs, telemetry listener, and discipline settings.
        """
        with self.lock:
            p = self._ensure_platform()
            p.reset_sortie(keep_picture=keep_picture)
            self.last_waypoints = []
            self.last_package_meta = {}
            if clear_log:
                self.log = []
            self._log(
                "system",
                f"Sortie reset (keep_picture={keep_picture}) — ATC/AWACS/JTAC/IFR history cleared",
            )
            log.info("sortie reset keep_picture=%s clear_log=%s", keep_picture, clear_log)
            return self.snapshot()


SESSION = ControlSession()
