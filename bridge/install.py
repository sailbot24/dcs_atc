from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any


MANAGED_BEGIN = "-- BEGIN DCS-ATC MANAGED EXPORT"
MANAGED_END = "-- END DCS-ATC MANAGED EXPORT"
BRIDGE_VERSION = "0.2.0"
KNOWN_PROFILES = ("DCS", "DCS.openbeta")


def default_saved_games() -> Path:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    return home / "Saved Games"


def _lua_source_dir() -> Path:
    return Path(__file__).resolve().parent / "lua"


def install_bridge(profile: str = "DCS", saved_games: Path | None = None) -> dict[str, Path]:
    """
    Install Export.lua include + Scripts/DCS-ATC Lua files into a DCS Saved Games profile.
    Returns paths written.
    """
    root = (saved_games or default_saved_games()) / profile
    scripts = root / "Scripts"
    hooks = root / "Scripts" / "Hooks"
    dest = scripts / "DCS-ATC"
    dest.mkdir(parents=True, exist_ok=True)
    hooks.mkdir(parents=True, exist_ok=True)

    written: dict[str, Path] = {}
    src = _lua_source_dir()
    for name in ("export.lua", "telemetry.lua", "cockpit.lua"):
        target = dest / name
        shutil.copy2(src / name, target)
        written[name] = target

    hook_src = src / "hooks" / "dcs_atc_hook.lua"
    if hook_src.exists():
        hook_dst = hooks / "dcs_atc_hook.lua"
        shutil.copy2(hook_src, hook_dst)
        written["hook"] = hook_dst

    version_path = dest / "VERSION"
    version_path.write_text(f"{BRIDGE_VERSION}\n", encoding="utf-8")
    written["VERSION"] = version_path

    export_lua = scripts / "Export.lua"
    _ensure_export_include(export_lua, force_refresh=True)
    written["Export.lua"] = export_lua
    return written


def installed_bridge_version(profile: str = "DCS", saved_games: Path | None = None) -> str | None:
    path = (saved_games or default_saved_games()) / profile / "Scripts" / "DCS-ATC" / "VERSION"
    if not path.exists():
        # Legacy install without VERSION stamp
        dest = path.parent
        if (dest / "export.lua").exists() or (dest / "telemetry.lua").exists():
            return "0.0.0"
        return None
    return path.read_text(encoding="utf-8", errors="ignore").strip() or "0.0.0"


def bridge_needs_update(profile: str = "DCS", saved_games: Path | None = None) -> bool:
    ver = installed_bridge_version(profile, saved_games=saved_games)
    return ver != BRIDGE_VERSION


def ensure_bridge(profile: str = "DCS", saved_games: Path | None = None) -> dict[str, Any]:
    """Install or refresh bridge if missing or wrong version."""
    sg = saved_games or default_saved_games()
    before = installed_bridge_version(profile, saved_games=sg)
    needed = bridge_needs_update(profile, saved_games=sg)
    written: dict[str, Path] = {}
    if needed:
        written = install_bridge(profile=profile, saved_games=sg)
    return {
        "profile": profile,
        "version": BRIDGE_VERSION,
        "previous_version": before,
        "updated": needed,
        "ok": installed_bridge_version(profile, saved_games=sg) == BRIDGE_VERSION,
        "written": {k: str(v) for k, v in written.items()},
    }


def discover_profiles(saved_games: Path | None = None, preferred: str | None = None) -> list[str]:
    sg = saved_games or default_saved_games()
    found: list[str] = []
    for name in KNOWN_PROFILES:
        if (sg / name).is_dir() and name not in found:
            found.append(name)
    if preferred and preferred not in found:
        # Still ensure configured profile even if folder will be created
        found.append(preferred)
    elif preferred and preferred in found:
        found = [preferred] + [p for p in found if p != preferred]
    if not found:
        found = [preferred or "DCS"]
    return found


def ensure_all_bridges(
    preferred: str | None = None,
    saved_games: Path | None = None,
) -> dict[str, Any]:
    sg = saved_games or default_saved_games()
    profiles = discover_profiles(saved_games=sg, preferred=preferred)
    results = [ensure_bridge(profile=p, saved_games=sg) for p in profiles]
    return {
        "bridge_version": BRIDGE_VERSION,
        "profiles": results,
        "bridge_ok": all(r.get("ok") for r in results),
        "updated_any": any(r.get("updated") for r in results),
    }


def write_cockpit_hint(aircraft_id: str, profile: str = "DCS", saved_games: Path | None = None) -> Path:
    """Tell Export.lua which airframe is selected so Radio 1/2 device IDs resolve."""
    root = (saved_games or default_saved_games()) / profile
    dest = root / "Scripts" / "DCS-ATC"
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / "cockpit-hint.json"
    path.write_text(f'{{"aircraft":"{aircraft_id}"}}\n', encoding="utf-8")
    return path


def _ensure_export_include(export_lua: Path, *, force_refresh: bool = False) -> None:
    include = (
        f"{MANAGED_BEGIN}\n"
        'dofile(lfs.writedir() .. "Scripts/DCS-ATC/export.lua")\n'
        f"{MANAGED_END}\n"
    )
    if export_lua.exists():
        text = export_lua.read_text(encoding="utf-8", errors="ignore")
        if MANAGED_BEGIN in text:
            if force_refresh:
                pattern = re.compile(
                    re.escape(MANAGED_BEGIN) + r".*?" + re.escape(MANAGED_END),
                    re.S,
                )
                text = pattern.sub(include.rstrip(), text)
                export_lua.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
            return
        export_lua.write_text(text.rstrip() + "\n\n" + include, encoding="utf-8")
    else:
        export_lua.parent.mkdir(parents=True, exist_ok=True)
        export_lua.write_text(include, encoding="utf-8")
