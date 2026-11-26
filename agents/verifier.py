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

    if simulated_post_value is not None:
        if simulated_post_value < 0:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFICATION_FAILED,
                metric_checked="error_rate_pct",
                post_fix_value=float(simulated_post_value),
                threshold=2.0,
                details="Verification failed (fail-closed): invalid negative metric reading.",
                timestamp=now_iso,
            )
        metric = "error_rate_pct"
        if proposal.target == "checkout-api":
            metric = "5xx_rate_pct"
        elif proposal.target == "notification-service":
            metric = "mem_used_pct"
        threshold = THRESHOLDS.get(metric, 2.0)
        if simulated_post_value < threshold:
            verdict = VerificationVerdict.RECOVERED
            details = f"{metric} dropped to {simulated_post_value} (below recovery threshold of {threshold}). Full recovery verified."
        elif simulated_post_value < threshold * 2.0:
            verdict = VerificationVerdict.PARTIALLY_RECOVERED
            details = f"{metric} dropped to {simulated_post_value}, but remains above normal baseline {threshold}. Partial recovery observed."
        else:
            verdict = VerificationVerdict.STILL_FAILING
            details = f"{metric} remains critical at {simulated_post_value} (threshold {threshold}). Service still failing."
        return VerificationResult(
            verdict=verdict,
            metric_checked=metric,
            post_fix_value=simulated_post_value,
            threshold=threshold,
            details=details,
            timestamp=now_iso,
        )

    if not target_dir or not (target_dir / "outcomes.json").exists():
        return VerificationResult(
            verdict=VerificationVerdict.VERIFICATION_FAILED,
            metric_checked="unknown",
            post_fix_value=-1.0,
            threshold=2.0,
            details="Verification failed (fail-closed): outcomes.json missing; cannot verify recovery without fresh post-fix evidence.",
            timestamp=now_iso,
        )

    try:
        res = evaluate_outcome(
            inc_dir=target_dir,
            action=proposal.action,
            change_id=proposal.change_id or "",
            target=proposal.target,
        )
        v_str = res.get("verdict", "")
        post_val = float(res.get("post_fix_value"))
        thresh = float(res.get("threshold"))
        metric_chk = res.get("metric_checked", "error_rate_pct")
        try:
            verdict = VerificationVerdict(v_str)
        except ValueError:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFICATION_FAILED,
                metric_checked=metric_chk,
                post_fix_value=post_val,
                threshold=thresh,
                details=f"Verification failed (fail-closed): unrecognized verdict '{v_str}' in outcomes.json.",
                timestamp=now_iso,
            )

        # Fail-closed check for contradictory verification evidence
        if verdict == VerificationVerdict.RECOVERED and post_val >= thresh:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFICATION_FAILED,
                metric_checked=metric_chk,
                post_fix_value=post_val,
                threshold=thresh,
                details=f"Contradictory verification evidence: verdict='recovered' but {metric_chk}={post_val} >= threshold {thresh}.",
                timestamp=now_iso,
            )
        if verdict == VerificationVerdict.STILL_FAILING and post_val < thresh:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFICATION_FAILED,
                metric_checked=metric_chk,
                post_fix_value=post_val,
                threshold=thresh,
                details=f"Contradictory verification evidence: verdict='still_failing' but {metric_chk}={post_val} < threshold {thresh}.",
                timestamp=now_iso,
            )

        return VerificationResult(
            verdict=verdict,
            metric_checked=metric_chk,
            post_fix_value=post_val,
            threshold=thresh,
            details=res.get("reasoning", ""),
            timestamp=now_iso,
        )
    except Exception as exc:
        return VerificationResult(
            verdict=VerificationVerdict.VERIFICATION_FAILED,
            metric_checked="unknown",
            post_fix_value=-1.0,
            threshold=2.0,
            details=f"Verification failed (fail-closed): malformed outcomes.json ({exc}).",
            timestamp=now_iso,
        )
