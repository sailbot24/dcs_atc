from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from app.platform import Platform
from bridge.ingest import TelemetryIngest
from app.logging_config import get_logger, setup_logging
from bridge.install import BRIDGE_VERSION, ensure_all_bridges, install_bridge


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    parser = argparse.ArgumentParser(prog="dcs-atc", description="DCS AI ATC / Radio Platform")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run telemetry listener + optional radio CLI")
    p_run.add_argument("--theater", default="caucasus")
    p_run.add_argument("--port", type=int, default=19090)
    p_run.add_argument("--replay", type=Path, default=None)
    p_run.add_argument("--asr", action="store_true", help="Enable local ASR (default engine: faster-whisper)")
    p_run.add_argument(
        "--asr-engine",
        default="faster-whisper",
        choices=["faster-whisper", "moonshine-tiny"],
        help="ASR backend (default faster-whisper; moonshine-tiny needs --extra moonshine)",
    )
    p_run.add_argument("--tts", action="store_true", help="Prefer Pocket TTS if installed")
    p_run.add_argument("--callsign", default="Viper 11")
    p_run.add_argument("--aircraft", default="A-10C_2", help="Jet id for live kneeboard")
    p_run.add_argument("--profile", default="DCS")
    p_run.add_argument("--no-kneeboard", action="store_true")
    p_run.add_argument("--interactive", action="store_true", help="Open text radio after start")

    p_cli = sub.add_parser("radio-cli", help="Text radio without DCS")
    p_cli.add_argument("--theater", default="caucasus")
    p_cli.add_argument("--callsign", default="Viper 11")
    p_cli.add_argument("--freq", type=float, default=130.0, help="Tuned frequency MHz")
    p_cli.add_argument("--aircraft", default="A-10C_2", help="Jet id for live kneeboard / exports")
    p_cli.add_argument("--profile", default="DCS", help="DCS Saved Games profile name")
    p_cli.add_argument("--no-kneeboard", action="store_true")
    p_cli.add_argument("--asr", action="store_true")
    p_cli.add_argument(
        "--asr-engine",
        default="faster-whisper",
        choices=["faster-whisper", "moonshine-tiny"],
    )
    p_cli.add_argument("--tts", action="store_true")

    p_inst = sub.add_parser("install-bridge", help="Install Lua bridge into DCS Saved Games")
    p_inst.add_argument("--profile", default="DCS")

    p_bench = sub.add_parser("bench-speech", help="Latency harness for text→engine→TTS path")
    p_bench.add_argument("--iterations", type=int, default=20)
    p_bench.add_argument("--tts", action="store_true")

    p_web = sub.add_parser("web", help="Web control app (jet, radio, JTAC/DTC, kneeboard, telemetry)")
    p_web.add_argument("--host", default="127.0.0.1")
    p_web.add_argument("--port", type=int, default=8765)
    p_web.add_argument("--no-browser", action="store_true")

    p_jtac = sub.add_parser("jtac-gui", help="Alias for `web` (legacy)")
    p_jtac.add_argument("--theater", default="caucasus")
    p_jtac.add_argument("--host", default="127.0.0.1")
    p_jtac.add_argument("--port", type=int, default=8765)
    p_jtac.add_argument("--no-browser", action="store_true")

    args = parser.parse_args(argv)

    if args.cmd == "install-bridge":
        written = install_bridge(profile=args.profile)
        print("Installed DCS-ATC bridge:")
        for k, v in written.items():
            print(f"  {k}: {v}")
        return 0

    if args.cmd == "bench-speech":
        return cmd_bench(args)

    if args.cmd in {"web", "jtac-gui"}:
        from app.web_server import run_web

        run_web(
            host=args.host,
            port=args.port,
            open_browser=not args.no_browser,
        )
        return 0

    if args.cmd == "radio-cli":
        return cmd_radio_cli(args)

    if args.cmd == "run":
        return cmd_run(args)

    parser.error(f"unknown command {args.cmd}")
    return 2


def cmd_radio_cli(args: argparse.Namespace) -> int:
    platform = Platform(
        theater=args.theater,
        enable_asr=args.asr,
        prefer_pocket_tts=args.tts,
        asr_engine=getattr(args, "asr_engine", "faster-whisper"),
        callsign=args.callsign,
        aircraft_id=getattr(args, "aircraft", "A-10C_2"),
        dcs_profile=getattr(args, "profile", "DCS"),
        kneeboard=not getattr(args, "no_kneeboard", False),
    )
    platform.set_tuned_freq(args.freq)
    station = platform.router.station_for_freq(args.freq)
    print(f"DCS-ATC radio CLI  callsign={args.callsign}  freq={args.freq}  jet={platform.kneeboard.aircraft_id}")
    if platform.kneeboard.enabled:
        print(f"Live kneeboard armed → Saved Games\\{platform.dcs_profile}\\Kneeboard\\{platform.kneeboard.aircraft_id}\\")
        print("Each new 9-line overwrites the pilot copy. Cycle kneeboard in DCS to refresh.")
    if station:
        print(f"Tuned: {station.callsign} ({station.facility})")
    print("Type transmissions, or /freq 131.0  /jet A-10C_2  /quit")
    while True:
        try:
            line = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line.lower() in {"/q", "/quit", "quit", "exit"}:
            break
        if line.lower().startswith("/jet"):
            parts = line.split(maxsplit=1)
            if len(parts) >= 2:
                platform.set_aircraft(parts[1].strip())
                print(f"Jet → {platform.kneeboard.aircraft_name} (kneeboard retargeted)")
            continue
        if line.lower().startswith("/freq"):
            parts = line.split()
            if len(parts) >= 2:
                freq = float(parts[1])
                platform.set_tuned_freq(freq)
                st = platform.router.station_for_freq(freq)
                print(f"Tuned {freq} → {st.callsign if st else 'none'}")
            continue
        result = platform.speech.handle_text(line, freq_mhz=platform.world.ownship.freq_mhz if platform.world.ownship else args.freq)
        lat = result.latency
        print(f"{result.message.facility}: {result.message.text}")
        print(
            f"  intent={result.intent.name.value}  "
            f"latency_ms total={lat.total_ms:.1f} nlu={lat.nlu_ms:.1f} "
            f"engine={lat.engine_ms:.1f} tts_ttfb={lat.tts_ttfb_ms:.1f}"
        )
        if platform.jtac.last_kneeboard_paths:
            print("  kneeboard updated:")
            for p in platform.jtac.last_kneeboard_paths:
                print(f"    {p}")
            platform.jtac.last_kneeboard_paths = []
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    log = get_logger("cli")
    profile = getattr(args, "profile", "DCS")
    bridge = ensure_all_bridges(preferred=profile)
    log.info(
        "bridge v%s ok=%s updated=%s",
        BRIDGE_VERSION,
        bridge.get("bridge_ok"),
        bridge.get("updated_any"),
    )
    print(f"Bridge v{BRIDGE_VERSION} ok={bridge.get('bridge_ok')} updated={bridge.get('updated_any')}")
    platform = Platform(
        theater=args.theater,
        enable_asr=args.asr,
        prefer_pocket_tts=args.tts,
        asr_engine=getattr(args, "asr_engine", "faster-whisper"),
        callsign=args.callsign,
        aircraft_id=getattr(args, "aircraft", "A-10C_2"),
        dcs_profile=profile,
        kneeboard=not getattr(args, "no_kneeboard", False),
    )
    platform.set_tuned_freq(130.0)

    def on_frame(frame):
        platform.ingest_frame(frame)
        o = platform.world.ownship
        if o and args.replay is None:
            # throttle print
            if frame.seq % 5 == 0:
                print(
                    f"[{frame.model_time:7.1f}] {o.callsign} "
                    f"{o.lat:.4f},{o.lon:.4f} alt={o.alt_ft:.0f}ft "
                    f"tracks={len(platform.world.tracks)}"
                )

    ingest = TelemetryIngest(port=args.port, on_frame=on_frame)
    if args.replay:
        print(f"Replaying {args.replay}")
        for _ in ingest.replay_file(args.replay, realtime=True):
            pass
        print("Replay complete.")
        if args.interactive:
            return cmd_radio_cli(args)
        return 0

    print(f"Listening for DCS telemetry on UDP :{args.port}")
    ingest.start()
    try:
        if args.interactive:
            return cmd_radio_cli(args)
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("Stopping...")
    finally:
        ingest.stop()
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    platform = Platform(prefer_pocket_tts=args.tts, enable_asr=False)
    platform.set_tuned_freq(130.0)
    phrase = "Batumi Ground, Viper 11, apron, request taxi"
    totals = []
    for _ in range(args.iterations):
        r = platform.speech.handle_text(phrase, freq_mhz=130.0)
        totals.append(r.latency.total_ms)
    totals.sort()
    p50 = totals[len(totals) // 2]
    p95 = totals[max(0, int(len(totals) * 0.95) - 1)]
    print(json.dumps({"iterations": args.iterations, "p50_ms": p50, "p95_ms": p95, "samples": totals}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())