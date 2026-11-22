"""
outcome_model.py — Shared Post-Remediation Outcome Simulation Engine.

Evaluates post-fix telemetry and verification verdicts against scenario-defined
outcomes models (data/incidents/<scenario>/outcomes.json).
Used jointly by agents/verifier.py and incident_intel_server.py (verify_fix).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional, Union


def evaluate_outcome(
    inc_dir: Union[str, Path],
    action: str,
    change_id: str = "",
    target: str = "",
) -> Dict[str, Any]:
    """Evaluate post-remediation metric reading and verdict based on scenario outcomes.json.
    
    Returns a dictionary with:
      - success (bool)
      - metric_checked (str)
      - post_fix_value (float)
      - threshold (float)
      - verdict (str: 'recovered' | 'partially_recovered' | 'still_failing')
      - reasoning (str)
    """
    p = Path(inc_dir)
    outcomes_file = p / "outcomes.json"
    if not outcomes_file.exists():
        raise FileNotFoundError(f"Outcomes model file missing at: {outcomes_file}")

    with open(outcomes_file, "r", encoding="utf-8") as f:
        model = json.load(f)

    metric = model.get("metric", "error_rate_pct")
    threshold = float(model.get("threshold", 2.0))
    outcomes_list = model.get("outcomes", [])
    default_outcome = model.get("default_outcome", {})

    act_norm = (action or "").strip().lower()
    cid_norm = (change_id or "").strip().upper()

    matched_item = None

    # 1. Exact match on both action and change_id
    if cid_norm:
        for item in outcomes_list:
            item_act = item.get("action", "").strip().lower()
            item_cid = item.get("change_id", "").strip().upper()
            if item_act == act_norm and item_cid == cid_norm:
                matched_item = item
                break

    # 2. Match on action with empty change_id in outcome definition (e.g. restart_service)
    if not matched_item:
        for item in outcomes_list:
            item_act = item.get("action", "").strip().lower()
            item_cid = item.get("change_id", "").strip().upper()
            if item_act == act_norm and not item_cid:
                matched_item = item
                break

    # 3. Match on action alone if no change_id was specified
    if not matched_item and not cid_norm:
        for item in outcomes_list:
            item_act = item.get("action", "").strip().lower()
            if item_act == act_norm:
                matched_item = item
                break

    if matched_item:
        post_val = float(matched_item.get("post_fix_value", 0.35))
        verdict = matched_item.get("verdict", "recovered")
        reasoning = matched_item.get("reasoning", "Remediation successfully resolved the incident.")
    else:
        post_val = float(default_outcome.get("post_fix_value", 15.0))
        verdict = default_outcome.get("verdict", "still_failing")
        reasoning = default_outcome.get(
            "reasoning",
            "Applied remediation did not resolve the incident; service remains in degraded state.",
        )

    return {
        "success": True,
        "metric_checked": metric,
        "post_fix_value": post_val,
        "threshold": threshold,
        "verdict": verdict,
        "reasoning": reasoning,
    }

