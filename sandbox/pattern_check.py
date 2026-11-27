#!/usr/bin/env python3
"""
pattern_check.py — Checks whether a proposed remediation action matches the
known error pattern derived from the dominant error message.

Usage:
    python pattern_check.py --dominant-error <str> --proposed-action <str>
"""

import argparse
import json
import sys

MAPPINGS = {
    "connection pool exhausted": ["revert_config", "restart_service"],
    "pool exhausted": ["revert_config", "restart_service"],
    "hikaripool": ["revert_config", "restart_service"],
    "nullpointerexception": ["rollback_deploy"],
    "outofmemoryerror": ["restart_service", "scale_down"],
    "timeout": ["revert_config", "restart_service", "rollback_deploy"],
    "directory index forbidden": ["revert_config", "restart_service"],
    "forbidden by rule": ["revert_config", "restart_service"],
    "possible break-in attempt": ["revert_config", "restart_service"],
    "break-in attempt": ["revert_config", "restart_service"],
    "failed password": ["revert_config", "restart_service"],
    "invalid user": ["revert_config", "restart_service"],
}


def find_best_match(dominant_error: str) -> tuple[str | None, list[str]]:
    """Return (matched_key, allowed_actions) using case-insensitive substring match.

    When multiple keys match, prefer the one with the most specific (longest) key.
    """
    dominant_lower = dominant_error.lower()
    best_key: str | None = None
    best_actions: list[str] = []

    for key, actions in MAPPINGS.items():
        if key in dominant_lower:
            if best_key is None or len(key) > len(best_key):
                best_key = key
                best_actions = actions

    return best_key, best_actions


def main() -> None:
    parser = argparse.ArgumentParser(description="Pattern-to-action validation for incident triage.")
    parser.add_argument("--dominant-error", required=True,
                        help="The dominant error string extracted from logs.")
    parser.add_argument("--proposed-action", required=True,
                        help="The remediation action proposed by the agent.")
    args = parser.parse_args()

    dominant_error: str = args.dominant_error
    proposed_action: str = args.proposed_action.strip().lower()

    matched_key, allowed_actions = find_best_match(dominant_error)

    if matched_key is None:
        result = {
            "passes": False,
            "match_reason": "No known error pattern matched the dominant error string.",
            "allowed_actions": [],
        }
    else:
        passes = proposed_action in [a.lower() for a in allowed_actions]
        result = {
            "passes": passes,
            "match_reason": f"Dominant error matched pattern key: '{matched_key}'",
            "allowed_actions": allowed_actions,
        }

    print(json.dumps(result))


if __name__ == "__main__":
    main()
