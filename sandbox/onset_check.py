#!/usr/bin/env python3
"""
onset_check.py — Checks whether a config/deploy change is temporally causal
to an error onset within a configurable time window.

Usage:
    python onset_check.py --error-onset <ISO8601> --change-time <ISO8601> [--window-seconds <int>] [--window-minutes <int>]
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

# Ensure root directory is in sys.path so state can be imported
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from state import ONSET_WINDOW_SECONDS


def parse_iso(ts: str) -> datetime:
    """Parse an ISO 8601 timestamp (with or without Z suffix)."""
    ts = ts.strip()
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    return datetime.fromisoformat(ts)


def check_temporal_causality(
    error_onset_str: str,
    change_time_str: str,
    window_seconds: int = ONSET_WINDOW_SECONDS,
) -> dict:
    """
    Checks if change_time is temporally causal to error_onset.
    Temporal causality requires:
      1. Change occurred BEFORE (or at the exact time of) error onset (delta >= 0).
         A change occurring AFTER error onset is not causal.
      2. Change occurred within the allowed window (delta <= window_seconds).
    """
    try:
        error_onset = parse_iso(error_onset_str)
        change_time = parse_iso(change_time_str)
    except (ValueError, TypeError) as exc:
        return {"passes": False, "error": f"Invalid timestamp: {exc}"}

    delta_seconds = int((error_onset - change_time).total_seconds())

    if delta_seconds < 0:
        return {
            "passes": False,
            "delta_seconds": delta_seconds,
            "verdict": f"Change occurred {abs(delta_seconds)}s after error onset; not causal",
        }
    elif delta_seconds <= window_seconds:
        return {
            "passes": True,
            "delta_seconds": delta_seconds,
            "verdict": f"Change preceded error onset within window ({delta_seconds}s <= {window_seconds}s)",
        }
    else:
        return {
            "passes": False,
            "delta_seconds": delta_seconds,
            "verdict": f"Timing gap too large ({delta_seconds}s > {window_seconds}s); change not causal",
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Temporal causality check for incident triage.")
    parser.add_argument("--error-onset", required=True, help="ISO8601 timestamp when the error began.")
    parser.add_argument("--change-time", required=True, help="ISO8601 timestamp of the config/deploy change.")
    parser.add_argument("--window-seconds", type=int, default=ONSET_WINDOW_SECONDS,
                        help=f"Allowable window in seconds (default: {ONSET_WINDOW_SECONDS}).")
    parser.add_argument("--window-minutes", type=int, default=None,
                        help="Allowable window in minutes (overrides window-seconds if specified).")
    args = parser.parse_args()

    window_s = args.window_minutes * 60 if args.window_minutes is not None else args.window_seconds
    result = check_temporal_causality(args.error_onset, args.change_time, window_seconds=window_s)
    print(json.dumps(result))
    if not result.get("passes") and "error" in result:
        sys.exit(1)


if __name__ == "__main__":
    main()
