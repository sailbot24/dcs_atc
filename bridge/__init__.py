"""DCS World telemetry bridge (Export.lua + UDP ingest)."""

from bridge.ingest import TelemetryIngest, TelemetryFrame
from bridge.install import (
    BRIDGE_VERSION,
    default_saved_games,
    ensure_all_bridges,
    ensure_bridge,
    install_bridge,
)

__all__ = [
    "TelemetryIngest",
    "TelemetryFrame",
    "BRIDGE_VERSION",
    "install_bridge",
    "ensure_bridge",
    "ensure_all_bridges",
    "default_saved_games",
]