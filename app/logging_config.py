from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

_CONFIGURED = False
_LOG_PATH: Path | None = None

LOGGER_NAME = "dcs_atc"


def default_log_dir() -> Path:
    env = os.environ.get("DCS_ATC_LOG_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[1] / "logs"


def log_path() -> Path | None:
    return _LOG_PATH


def setup_logging(*, level: str | None = None, log_dir: Path | None = None, force: bool = False) -> Path:
    """
    Configure package logging once: console + rotating file under logs/.
    Env: DCS_ATC_LOG_LEVEL (DEBUG/INFO/WARNING), DCS_ATC_LOG_DIR
    """
    global _CONFIGURED, _LOG_PATH
    if _CONFIGURED and _LOG_PATH is not None and not force:
        return _LOG_PATH

    raw = (level or os.environ.get("DCS_ATC_LOG_LEVEL") or "INFO").upper()
    lvl = getattr(logging, raw, logging.INFO)

    root = logging.getLogger(LOGGER_NAME)
    root.setLevel(lvl)
    root.handlers.clear()
    root.propagate = False

    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console = logging.StreamHandler()
    console.setLevel(lvl)
    console.setFormatter(fmt)
    root.addHandler(console)

    directory = log_dir or default_log_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "dcs-atc.log"
    file_handler = RotatingFileHandler(
        path,
        maxBytes=2_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(lvl)
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    _LOG_PATH = path
    _CONFIGURED = True
    root.info("Logging started → %s (level=%s)", path, logging.getLevelName(lvl))
    return path


def get_logger(name: str | None = None) -> logging.Logger:
    if not _CONFIGURED:
        setup_logging()
    if name:
        return logging.getLogger(f"{LOGGER_NAME}.{name}")
    return logging.getLogger(LOGGER_NAME)


def tail_log(n: int = 200) -> dict:
    """Return last N lines from the rotating log file for troubleshooting UI/API."""
    path = _LOG_PATH or (default_log_dir() / "dcs-atc.log")
    if not path.exists():
        return {"path": str(path), "lines": [], "exists": False}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"path": str(path), "lines": [], "exists": True, "error": str(exc)}
    lines = text.splitlines()
    return {
        "path": str(path),
        "exists": True,
        "lines": lines[-max(1, min(n, 2000)) :],
        "total_lines": len(lines),
    }
