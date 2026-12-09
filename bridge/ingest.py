from __future__ import annotations

import json
import logging
import socket
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator


DEFAULT_PORT = 19090
log = logging.getLogger("dcs_atc.telemetry")


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass
class TelemetryFrame:
    """One UDP JSON telemetry snapshot from the DCS Export bridge."""

    seq: int
    model_time: float
    ownship: dict[str, Any] | None = None
    units: list[dict[str, Any]] = field(default_factory=list)
    airdromes: list[dict[str, Any]] = field(default_factory=list)
    weather: dict[str, Any] = field(default_factory=dict)
    radios: dict[str, Any] = field(default_factory=dict)
    fuel: dict[str, Any] = field(default_factory=dict)
    payload: dict[str, Any] = field(default_factory=dict)
    mission_name: str | None = None
    theater: str | None = None
    # Seconds from midnight at mission start. Added to model_time for the clock.
    mission_start_time: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    received_at: float = field(default_factory=time.time)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "TelemetryFrame":
        own = payload.get("ownship") or {}
        fuel = dict(payload.get("fuel") or {})
        if not fuel and isinstance(own, dict):
            for k in ("fuel_kg", "fuel_internal_kg", "fuel_external_kg", "fuel_source"):
                if k in own:
                    fuel[k] = own[k]
        pl = dict(payload.get("payload") or {})
        if not pl and isinstance(own, dict) and own.get("weapons"):
            pl = {"stations": own.get("weapons"), "weapons_tag": own.get("weapons_tag")}
        return cls(
            seq=int(payload.get("seq", 0)),
            model_time=float(payload.get("model_time", 0.0)),
            ownship=payload.get("ownship"),
            units=list(payload.get("units") or []),
            airdromes=list(payload.get("airdromes") or []),
            weather=dict(payload.get("weather") or {}),
            radios=dict(payload.get("radios") or {}),
            fuel=fuel,
            payload=pl,
            mission_name=payload.get("mission_name") or payload.get("mission"),
            theater=payload.get("theater"),
            mission_start_time=_optional_float(payload.get("mission_start_time")),
            raw=payload,
        )


FrameHandler = Callable[[TelemetryFrame], None]


class TelemetryIngest:
    """UDP listener or JSONL replay source for DCS telemetry."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = DEFAULT_PORT,
        on_frame: FrameHandler | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.on_frame = on_frame
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.settimeout(0.5)
        self._thread = threading.Thread(target=self._loop, name="telemetry-udp", daemon=True)
        self._thread.start()
        self._bad_frames = 0
        self._ok_frames = 0
        log.info("telemetry UDP listening on %s:%s", self.host, self.port)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        log.info(
            "telemetry UDP stopped ok_frames=%s bad_frames=%s",
            getattr(self, "_ok_frames", 0),
            getattr(self, "_bad_frames", 0),
        )

    def _loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                data, _addr = self._sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                payload = json.loads(data.decode("utf-8"))
                frame = TelemetryFrame.from_dict(payload)
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
                self._bad_frames = getattr(self, "_bad_frames", 0) + 1
                if self._bad_frames <= 5 or self._bad_frames % 50 == 0:
                    log.warning("telemetry bad frame #%s: %s", self._bad_frames, exc)
                continue
            self._ok_frames = getattr(self, "_ok_frames", 0) + 1
            if self.on_frame:
                try:
                    self.on_frame(frame)
                except Exception:
                    log.exception("telemetry on_frame handler failed seq=%s", getattr(frame, "seq", "?"))

    def replay_file(
        self,
        path: str | Path,
        realtime: bool = False,
        speed: float = 1.0,
    ) -> Iterator[TelemetryFrame]:
        """Yield frames from a JSONL recording (one JSON object per line)."""
        path = Path(path)
        last_model_time: float | None = None
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                payload = json.loads(line)
                frame = TelemetryFrame.from_dict(payload)
                if realtime and last_model_time is not None:
                    dt = max(0.0, frame.model_time - last_model_time) / max(speed, 1e-6)
                    if dt > 0:
                        time.sleep(dt)
                last_model_time = frame.model_time
                if self.on_frame:
                    self.on_frame(frame)
                yield frame