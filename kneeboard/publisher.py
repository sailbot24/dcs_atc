from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from charts.taxi_render import render_taxi_png, taxi_chart_filename
from kneeboard.render import LIVE_FILENAME, write_kneeboard_image, write_kneeboard_pages
from jtac.nine_line import NineLine


@dataclass
class KneeboardPublisher:
    """
    Publishes JTAC 9-line cards and active-airport taxi charts onto the DCS kneeboard.
    9-line uses a fixed live filename; taxi charts use 02_DCS-ATC_TAXI_{ICAO}.png.
    """

    aircraft_id: str = "A-10C_2"
    aircraft_name: str = "A-10C / A-10C II"
    profile: str = "DCS"
    enabled: bool = True
    also_local: Path | None = field(default_factory=lambda: Path("exports") / "kneeboard")
    brief_number: int = 0
    last_paths: list[Path] = field(default_factory=list)
    last_taxi_paths: list[Path] = field(default_factory=list)
    last_taxi_icao: str | None = None

    def configure(
        self,
        *,
        aircraft_id: str | None = None,
        aircraft_name: str | None = None,
        profile: str | None = None,
        enabled: bool | None = None,
    ) -> None:
        if aircraft_id is not None:
            self.aircraft_id = aircraft_id
        if aircraft_name is not None:
            self.aircraft_name = aircraft_name
        if profile is not None:
            self.profile = profile
        if enabled is not None:
            self.enabled = enabled

    def seed_blank(self, *, callsign: str = "", tasking: str = "", terminal: str = "") -> list[Path]:
        """Create the kneeboard slot before first brief (WAITING FOR 9-LINE)."""
        if not self.enabled:
            return []
        self.last_paths = write_kneeboard_pages(
            None,
            aircraft_id=self.aircraft_id,
            aircraft_name=self.aircraft_name,
            tasking=tasking,
            terminal=terminal,
            callsign=callsign,
            profile=self.profile,
            also_local=self.also_local,
            brief_number=max(1, self.brief_number),
            awaiting=True,
            filename=LIVE_FILENAME,
        )
        return self.last_paths

    def publish_nine_line(
        self,
        nine: NineLine | dict[str, Any],
        *,
        callsign: str = "",
        tasking: str = "",
        terminal: str = "",
        package_name: str = "",
    ) -> list[Path]:
        if not self.enabled:
            return []
        self.brief_number += 1
        payload = nine.as_dict() if isinstance(nine, NineLine) else dict(nine)
        self.last_paths = write_kneeboard_pages(
            payload,
            aircraft_id=self.aircraft_id,
            aircraft_name=self.aircraft_name,
            package_name=package_name,
            tasking=tasking,
            terminal=terminal,
            callsign=callsign,
            tgt_lat=payload.get("tgt_lat"),
            tgt_lon=payload.get("tgt_lon"),
            profile=self.profile,
            also_local=self.also_local,
            brief_number=self.brief_number,
            awaiting=False,
            filename=LIVE_FILENAME,
        )
        return self.last_paths

    def publish_taxi_chart(self, net: dict[str, Any]) -> list[Path]:
        """Rasterize taxi network and write into Saved Games Kneeboard folders."""
        if not self.enabled or not net:
            return []
        icao = str(net.get("icao") or "").upper()
        if not icao:
            return []
        img = render_taxi_png(net)
        paths = write_kneeboard_image(
            img,
            aircraft_id=self.aircraft_id,
            filename=taxi_chart_filename(icao),
            profile=self.profile,
            also_local=self.also_local,
        )
        self.last_taxi_paths = paths
        self.last_taxi_icao = icao
        return paths
