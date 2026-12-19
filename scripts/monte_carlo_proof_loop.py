#!/usr/bin/env python3
"""Run fixture-driven Caucasus proof-loop Monte Carlo (no live DCS).

Usage (from repo root):
  uv run python scripts/monte_carlo_proof_loop.py
  uv run python scripts/monte_carlo_proof_loop.py --n 96 --seed 7 --json
  uv run python scripts/monte_carlo_proof_loop.py --icao UGTB --icao UGKO

Exit 0 when every scored scenario passes (skips allowed); 1 on any fail.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Allow `python scripts/...` without installing editable.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.harness.proof_loop import MAJOR_ICAOS, run_monte_carlo  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n", type=int, default=48, help="number of scenarios")
    parser.add_argument("--seed", type=int, default=42, help="RNG seed")
    parser.add_argument(
        "--icao",
        action="append",
        dest="icaos",
        help="limit to ICAO (repeatable); default majors",
    )
    parser.add_argument("--json", action="store_true", help="print JSON summary")
    args = parser.parse_args(argv)

    icaos = tuple(args.icaos) if args.icaos else MAJOR_ICAOS
    _results, summary = run_monte_carlo(n=args.n, seed=args.seed, icaos=icaos)
    if args.json:
        print(json.dumps(summary.as_dict(), indent=2))
    else:
        print(summary.format_report())
    return 0 if summary.n_passed == summary.n_scenarios else 1


if __name__ == "__main__":
    raise SystemExit(main())
