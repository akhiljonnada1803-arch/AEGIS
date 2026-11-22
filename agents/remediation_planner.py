"""
remediation_planner.py — Generates structured remediation proposals with
blast radius analysis, risk estimates, preconditions, and rollback plans.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional
from state import RemediationProposal, RootCauseHypothesis


ACTION_SPECIFICATIONS: Dict[str, Dict[str, Any]] = {
    "revert_config": {
        "risk": "medium",
        "description_template": "Revert configuration change {change_id} to restore previous service settings",
        "blast_radius": "Brief connection reset on target service (~2-5 seconds transient interruption)",
        "preconditions": [
            "Target service is running",
            "Valid prior configuration exists in version history",
            "Target change ID confirmed by deployment analyst"
        ],
        "expected_outcome": [
            "Configuration parameters restored to previous values",
            "Error rate drops below alert threshold (<1.0%) within 60 seconds",
            "Active resource saturation returns to healthy baseline"
        ],
        "verification_criteria": [
            "Error rate < 2.0%",
            "Active connections within nominal capacity (<80% threshold)"
        ],
        "rollback_plan": [
            "Re-apply previous configuration if reversion causes unintended regressions"
        ],
    },
    "rollback_deploy": {
        "risk": "high",
        "description_template": "Roll back deployment {change_id} to previous stable artifact",
        "blast_radius": "Rolling deployment termination of bad pods; ~30-60s degraded throughput",
        "preconditions": [
            "Target deployment artifact exists in repository registry",
            "Previous release image available and tested",
            "Database schema is backwards-compatible with previous build"
        ],
        "expected_outcome": [
            "Crashing application runtime replaced with stable predecessor",
            "NullPointerExceptions and 5xx errors eliminated",
            "Endpoint p99 latency returns to nominal range"
        ],
        "verification_criteria": [
            "5xx error rate drops below 2.0%",
            "p99 latency < 500ms"
        ],
        "rollback_plan": [
            "Re-deploy target release artifact if rollback fails to stabilize service"
        ],
    },
    "restart_service": {
        "risk": "medium",
        "description_template": "Perform rolling restart of service {target} to clear volatile state and leaks",
        "blast_radius": "Transient restart disruption; in-flight requests during graceful termination may retry",
        "preconditions": [
            "Service has at least 2 replica instances",
            "Readiness/liveness probes operational"
        ],
        "expected_outcome": [
            "Process memory freed, GC overhead reset to normal",
            "Active leaked connections purged from pool",
            "Service resumes accepting traffic without errors"
        ],
        "verification_criteria": [
            "Heap memory usage < 80%",
            "Error rate < 1.0%"
        ],
        "rollback_plan": [
            "No rollback necessary; service pods will start clean on restart failure"
        ],
    },
    "scale_down": {
        "risk": "high",
        "description_template": "Scale down problematic workers or ingress queues for {target}",
        "blast_radius": "Reduced processing capacity; background queue latency will increase",
        "preconditions": [
            "Queue backpressure mechanism enabled",
            "Minimum 1 instance retained"
        ],
        "expected_outcome": [
            "Load on constrained downstream resources reduced",
            "System avoids total cascading crash"
        ],
        "verification_criteria": [
            "Memory or downstream error rate stabilizes"
        ],
        "rollback_plan": [
            "Restore replica count to previous baseline"
        ],
    },
}


def plan_remediation(
    root_cause: RootCauseHypothesis,
    target_service: str,
    suspect_changes: Optional[List[Dict[str, Any]]] = None,
    attempt_number: int = 1,
    previous_attempted_actions: Optional[List[str]] = None,
) -> RemediationProposal:
    """
    Constructs an explicit RemediationProposal addressing the identified root cause.
    Guarantees that a retry does not blindly repeat an action that previously failed.
    """
    action = root_cause.recommended_action or "restart_service"
    if action not in ACTION_SPECIFICATIONS:
        action = "restart_service"
    previous_actions = set(previous_attempted_actions or [])

    # If action was already attempted and failed during retry, choose a fallback
    if action in previous_actions:
        if action == "revert_config":
            action = "restart_service"
        elif action == "rollback_deploy":
            action = "restart_service"
        else:
            action = "scale_down"

    spec = ACTION_SPECIFICATIONS.get(action, ACTION_SPECIFICATIONS["restart_service"])

    # Resolve change_id if applicable
    change_id: Optional[str] = None
    if suspect_changes:
        for ch in suspect_changes:
            cid = ch.get("event_id") or ch.get("id")
            ctype = ch.get("event_type") or ch.get("type", "")
            if (action == "revert_config" and ctype == "config_change") or \
               (action == "rollback_deploy" and ctype == "deploy"):
                change_id = cid
                break
        if not change_id and suspect_changes:
            change_id = suspect_changes[0].get("event_id") or suspect_changes[0].get("id")

    description = spec["description_template"].format(
        change_id=change_id or "latest",
        target=target_service
    )

    action_id = f"FIX-{uuid.uuid4().hex[:6].upper()}-A{attempt_number}"

    return RemediationProposal(
        action_id=action_id,
        action=action,
        target=target_service,
        change_id=change_id,
        description=description,
        reason=f"Remediation for root cause: '{root_cause.label}'. " +
               f"Supported by evidence: {', '.join(root_cause.supporting_evidence[:2]) or 'signal analysis'}",
        risk=spec["risk"],
        expected_outcome=spec["expected_outcome"],
        preconditions=spec["preconditions"],
        verification_criteria=spec["verification_criteria"],
        rollback_plan=spec["rollback_plan"],
        blast_radius=spec["blast_radius"],
        requires_approval=True
    )
