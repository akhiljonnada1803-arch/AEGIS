"""
verifier.py — Post-remediation verification engine.

Compares pre-remediation anomaly state against simulated post-remediation health telemetry.
Evaluates metrics against threshold baselines and returns structured verdicts.
Uses the shared outcome model (outcome_model.py) when scenario outcomes.json is present.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from state import RemediationProposal, VerificationResult, VerificationVerdict
from outcome_model import evaluate_outcome


THRESHOLDS = {
    "error_rate_pct": 2.0,
    "5xx_rate_pct": 2.0,
    "db_connections_active": 10.0,
    "mem_used_pct": 80.0,
    "latency_p99_ms": 500.0,
}


def verify_remediation(
    proposal: RemediationProposal,
    metrics_path: Optional[str] = None,
    force_verdict: Optional[VerificationVerdict] = None,
    simulated_post_value: Optional[float] = None,
    incident_dir: Optional[str | Path] = None,
) -> VerificationResult:
    """
    Evaluates post-remediation conditions.
    Returns VerificationResult with one of:
      - recovered
      - partially_recovered
      - still_failing
      - verification_failed
    """
    now_iso = datetime.now(timezone.utc).isoformat()

    # Manual or mock override for test drills
    if force_verdict:
        val = simulated_post_value if simulated_post_value is not None else (
            0.4 if force_verdict == VerificationVerdict.RECOVERED else 18.5
        )
        return VerificationResult(
            verdict=force_verdict,
            metric_checked="primary_incident_metric",
            post_fix_value=val,
            threshold=2.0,
            details=f"Verification forced to verdict: {force_verdict.value}",
            timestamp=now_iso,
        )

    # 1. Check if scenario outcomes.json exists via incident_dir or metrics_path parent
    target_dir: Optional[Path] = None
    if incident_dir:
        target_dir = Path(incident_dir)
    elif metrics_path:
        mp = Path(metrics_path)
        if mp.is_file() and (mp.parent / "outcomes.json").exists():
            target_dir = mp.parent
        elif mp.is_dir() and (mp / "outcomes.json").exists():
            target_dir = mp

    if target_dir and (target_dir / "outcomes.json").exists() and simulated_post_value is None:
        try:
            res = evaluate_outcome(
                inc_dir=target_dir,
                action=proposal.action,
                change_id=proposal.change_id or "",
                target=proposal.target,
            )
            v_str = res.get("verdict", "still_failing")
            try:
                verdict = VerificationVerdict(v_str)
            except ValueError:
                verdict = VerificationVerdict.STILL_FAILING

            return VerificationResult(
                verdict=verdict,
                metric_checked=res.get("metric_checked", "error_rate_pct"),
                post_fix_value=float(res.get("post_fix_value", 15.0)),
                threshold=float(res.get("threshold", 2.0)),
                details=res.get("reasoning", ""),
                timestamp=now_iso,
            )
        except Exception:
            pass  # Fallback to standard evaluation below

    # 2. Fallback heuristic evaluation (used when outcomes.json is absent or simulated_post_value provided)
    metric = "error_rate_pct"
    if proposal.target == "checkout-api":
        metric = "5xx_rate_pct"
    elif proposal.target == "notification-service":
        metric = "mem_used_pct"
    elif proposal.target == "registration-api":
        metric = "db_connections_active" if proposal.action == "restart_service" else "error_rate_pct"
    elif proposal.action == "revert_config":
        metric = "error_rate_pct"

    threshold = THRESHOLDS.get(metric, 2.0)

    post_value = simulated_post_value
    if post_value is None:
        if proposal.action in ("revert_config", "rollback_deploy") and not proposal.change_id:
            post_value = 14.8  # Did not fix root cause
        elif proposal.action == "scale_down" and metric == "mem_used_pct":
            post_value = 75.0  # Partially recovered
        elif proposal.action == "restart_service" and metric == "db_connections_active":
            post_value = 2.0  # Active connections reset
        else:
            post_value = 0.35  # Fully recovered

    if post_value < threshold:
        verdict = VerificationVerdict.RECOVERED
        details = f"{metric} dropped to {post_value} (below recovery threshold of {threshold}). Full recovery verified."
    elif post_value < threshold * 2.0:
        verdict = VerificationVerdict.PARTIALLY_RECOVERED
        details = f"{metric} dropped to {post_value}, but remains above normal baseline {threshold}. Partial recovery observed."
    else:
        verdict = VerificationVerdict.STILL_FAILING
        details = f"{metric} remains critical at {post_value} (threshold {threshold}). Service still failing."

    return VerificationResult(
        verdict=verdict,
        metric_checked=metric,
        post_fix_value=post_value,
        threshold=threshold,
        details=details,
        timestamp=now_iso,
    )
