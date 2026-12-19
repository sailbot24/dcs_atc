from __future__ import annotations

import asyncio
import json
import threading
import webbrowser
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

from app.control import SESSION
from data.packages import load_packages
from dtc.aircraft import list_aircraft
from speech.audio_io import wav_bytes_to_float

app = FastAPI(title="DCS-ATC Control", version="0.1.0")


class ConfigureBody(BaseModel):
    theater: str | None = None
    callsign: str | None = None
    aircraft: str | None = None
    profile: str | None = None
    freq_mhz: float | None = None
    radio1_mhz: float | None = None
    radio2_mhz: float | None = None
    active_radio: int | None = None
    kneeboard: bool | None = None
    asr_enabled: bool | None = None
    tts_enabled: bool | None = None
    asr_engine: str | None = None
    discipline: str | None = None
    dtc_dir: str | None = None


class TransmitBody(BaseModel):
    text: str
    freq_mhz: float | None = None


class PackageBody(BaseModel):
    package_index: int = 0
    target_name: str = "TGT"
    lat: float | None = None
    lon: float | None = None
    elev_ft: float = 0
    include_hold: bool = True
    include_bullseye: bool = False


class TelemetryStartBody(BaseModel):
    port: int = 19090


class ReplayBody(BaseModel):
    path: str = "data/samples/telemetry_sample.jsonl"


class ResetBody(BaseModel):
    keep_picture: bool = True
    clear_log: bool = True


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return _load_dashboard()


@app.get("/api/state")
def api_state() -> dict[str, Any]:
    return SESSION.snapshot()


@app.get("/api/aircraft")
def api_aircraft() -> dict[str, Any]:
    return {"aircraft": list_aircraft()}


@app.get("/api/packages")
def api_packages() -> dict[str, Any]:
    return {"packages": load_packages(SESSION.theater), "theater": SESSION.theater}


@app.get("/api/stations")
def api_stations() -> dict[str, Any]:
    return {"stations": SESSION.stations()}


@app.get("/api/charts")
def api_charts() -> dict[str, Any]:
    return SESSION.charts_index()


@app.get("/api/charts/{icao}")
def api_chart(icao: str, publish: bool = False) -> dict[str, Any]:
    payload = SESSION.chart_for_icao(icao, publish_kneeboard=bool(publish))
    if payload is None:
        raise HTTPException(404, f"no taxi chart for {icao}")
    return payload


@app.get("/api/map")
def api_map() -> dict[str, Any]:
    return SESSION.map_snapshot()


@app.get("/api/map/stream")
async def api_map_stream() -> StreamingResponse:
    """Server-sent events: live mission picture for the map tab."""

    async def events():
        while True:
            payload = SESSION.map_snapshot()
            yield f"data: {json.dumps(payload, default=str)}\n\n"
            await asyncio.sleep(0.5)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/configure")
def api_configure(body: ConfigureBody) -> dict[str, Any]:
    try:
        return SESSION.configure(body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/radio")
def api_radio(body: TransmitBody) -> dict[str, Any]:
    if not body.text.strip():
        raise HTTPException(400, "empty transmission")
    return SESSION.transmit(body.text.strip(), freq_mhz=body.freq_mhz)


@app.post("/api/radio/audio")
async def api_radio_audio(
    audio: UploadFile = File(...),
    freq_mhz: float | None = Form(default=None),
) -> dict[str, Any]:
    raw = await audio.read()
    if not raw:
        raise HTTPException(400, "empty audio")
    # Cap PTT upload (~30s mono 16-bit 16kHz WAV ≈ 1MB; allow headroom)
    if len(raw) > 4_000_000:
        raise HTTPException(413, "audio upload too large")
    try:
        pcm, sr = wav_bytes_to_float(raw)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"invalid wav: {exc}") from exc
    try:
        return SESSION.transmit_audio(pcm, sample_rate=sr, freq_mhz=freq_mhz)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/generate")
def api_generate(body: PackageBody) -> dict[str, Any]:
    return SESSION.generate_package(body.model_dump())


@app.post("/api/export")
def api_export(body: PackageBody) -> dict[str, Any]:
    return SESSION.export_package(body.model_dump())


@app.post("/api/telemetry/start")
def api_telemetry_start(body: TelemetryStartBody) -> dict[str, Any]:
    try:
        return SESSION.start_telemetry(port=body.port)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/telemetry/stop")
def api_telemetry_stop() -> dict[str, Any]:
    return SESSION.stop_telemetry()


@app.post("/api/telemetry/replay")
def api_telemetry_replay(body: ReplayBody) -> dict[str, Any]:
    try:
        return SESSION.replay_telemetry(body.path)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/bridge/install")
def api_bridge_install() -> dict[str, Any]:
    return SESSION.install_dcs_bridge()


@app.get("/api/logs")
def api_logs(n: int = 200) -> dict[str, Any]:
    return SESSION.diagnostic_logs(n=max(1, min(int(n), 2000)))


@app.get("/api/atis")
def api_atis(freq_mhz: float | None = None) -> dict[str, Any]:
    payload = SESSION.atis_for_freq(freq_mhz)
    if payload is None:
        raise HTTPException(404, "active frequency is not an ATIS station")
    return payload


@app.post("/api/reset")
def api_reset(body: ResetBody | None = None) -> dict[str, Any]:
    req = body or ResetBody()
    return SESSION.reset_sortie(keep_picture=req.keep_picture, clear_log=req.clear_log)


_STATIC_DIR = Path(__file__).resolve().parent / "static"
_CONTROL_HTML = _STATIC_DIR / "control.html"


def _load_dashboard() -> str:
    return _CONTROL_HTML.read_text(encoding="utf-8")



def run_web(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    import uvicorn

    from app.logging_config import get_logger, setup_logging

    path = setup_logging()
    log = get_logger("web")
    url = f"http://{host}:{port}/"
    log.info("starting control UI at %s (file log %s)", url, path)
    print(f"DCS-ATC Control: {url}")
    print(f"Log file: {path}")
    # Jet COM freqs / fuel / weapons need UDP ingest; start listening with the UI.
    # This is NOT a POST /api/telemetry/start — uvicorn access logs will not show it.
    try:
        snap = SESSION.start_telemetry(port=19090)
        mode = snap.get("telemetry_mode")
        log.info("telemetry auto-start mode=%s port=19090", mode)
        print(f"Telemetry: auto-started UDP :19090 (mode={mode})")
        print("Note: Listen is armed in-process — you will not see POST /api/telemetry/start in HTTP logs.")
    except OSError as exc:
        log.warning("telemetry auto-start failed: %s", exc)
        print(f"Telemetry auto-start FAILED: {exc}")
        print("UI will show NO TELEMETRY · Listen not started — click Listen :19090 under Settings.")
        SESSION._log("telemetry", f"Auto-start failed: {exc}")  # noqa: SLF001
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="info")
