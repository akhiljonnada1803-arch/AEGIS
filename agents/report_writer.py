"""
report_writer.py — Generates executive one-page incident reports and escalation briefs.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from state import IncidentState, IncidentStatus


def write_report_from_state(state: IncidentState) -> str:
    """Generates the standardized one-page report directly from IncidentState."""
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    alert = state.alert
    top_cause = state.selected_root_cause

    lines = [
        "=" * 68,
        f"  INCIDENT RESOLUTION REPORT — {state.incident_id}",
        "=" * 68,
        "",
        f"**Service:** {alert.service}",
        f"**Severity:** {alert.severity}",
        f"**Status:** {state.status.value}",
        f"**Alert:** {alert.description}",
        f"**Report Generated:** {now_iso}",
        "",
        "── TIMELINE ────────────────────────────────────────────────────────",
    ]

    for event in state.timeline:
        lines.append(f"  {event.timestamp}  [{event.actor}] {event.event_description}")

    lines += [
        "",
        "── ROOT CAUSE ANALYSIS ─────────────────────────────────────────────",
    ]

    if top_cause:
        lines.append(f"  Primary Cause: {top_cause.label} (Confidence: {int(top_cause.confidence * 100)}%)")
        lines.append(f"  Summary:       {top_cause.summary}")
    else:
        lines.append("  Primary Cause: Inconclusive / Insufficient Evidence")

    if state.root_cause_hypotheses:
        lines.append("\n  Candidate Hypotheses:")
        for h in state.root_cause_hypotheses:
            status_tag = "✗ ELIMINATED" if h.eliminated else f"✓ RANKED ({int(h.confidence * 100)}%)"
            lines.append(f"    - [{status_tag}] {h.label}")
            if h.eliminated and h.elimination_reason:
                lines.append(f"        Reason: {h.elimination_reason}")

    lines += [
        "",
        "── EVIDENCE SUMMARY ────────────────────────────────────────────────",
    ]

    for ev in state.all_evidence:
        tag = "[SUPPORTING]" if ev.is_corroborating else "[CONTRADICTING]"
        lines.append(f"  • {tag} ({ev.source}) {ev.description}")

    if state.missing_evidence:
        lines.append("\n  Missing / Degraded Signals:")
        for miss in state.missing_evidence:
            lines.append(f"    ⚠ {miss}")

    lines += [
        "",
        "── ACTIONS TAKEN & APPROVAL ────────────────────────────────────────",
    ]

    appr = state.approval_status
    if appr.approver:
        lines.append(f"  Approver: {appr.approver} (Decision: {appr.decision.value})")
        if appr.decision_reason:
            lines.append(f"  Decision Notes: {appr.decision_reason}")

    if state.execution_result:
        ex = state.execution_result
        lines.append(f"  Action Executed: {ex.action} on {ex.target} [{ex.change_id or 'none'}]")
        lines.append(f"  Execution Status: {ex.status} (Operation: {ex.operation_id})")
        prop = state.approval_status.edited_action or state.proposed_remediation
        risk_val = prop.risk.upper() if (prop and getattr(prop, "risk", None)) else "not recorded"
        blast_val = prop.blast_radius if (prop and getattr(prop, "blast_radius", None)) else "not recorded"
        rb_val = prop.rollback_plan if (prop and getattr(prop, "rollback_plan", None)) else None
        if rb_val:
            rb_str = "; ".join(rb_val) if isinstance(rb_val, list) else str(rb_val)
        else:
            rb_str = "not recorded"
        lines.append(f"  Risk Level: {risk_val}")
        lines.append(f"  Blast Radius: {blast_val}")
        lines.append(f"  Rollback Plan: {rb_str}")
    else:
        lines.append("  No remediation actions were executed.")

    lines += [
        "",
        "── VERIFICATION & HEALTH ───────────────────────────────────────────",
    ]

    if state.verification_result:
        v = state.verification_result
        lines.append(f"  Verdict: {v.verdict.value.upper()}")
        lines.append(f"  Metric Checked: {v.metric_checked} = {v.post_fix_value} (Threshold: {v.threshold})")
        lines.append(f"  Details: {v.details}")
    else:
        lines.append("  Post-action verification was not performed.")

    lines += [
        "",
        "── Generic recommendations (template) ───────────────────────────────",
    ]

    top_action = state.proposed_remediation.action if state.proposed_remediation else ""
    if "config" in top_action:
        lines += [
            "  1. Introduce automated pre-commit config validation on pool/batch sizes.",
            "  2. Configure alerting on active connection saturation > 80% to catch leaks early.",
            "  3. Retain runbook and past approver notes in incident memory for rapid triage.",
        ]
    elif "deploy" in top_action:
        lines += [
            "  1. Enforce strict canary and health check validation before completing rollouts.",
            "  2. Enhance automated null-safety and regression test suites in CI/CD pipeline.",
            "  3. Automate instant rollback trigger on 5xx error spikes immediately following deployment.",
        ]
    elif "restart" in top_action or "scale" in top_action:
        lines += [
            "  1. Profile memory allocations and heap usage to identify unbounded memory leaks.",
            "  2. Implement pod autoscaling and garbage collection threshold telemetry alarms.",
            "  3. Conduct load testing to determine actual process memory ceilings under stress.",
        ]
    else:
        lines += [
            "  1. Monitor service baseline telemetry for regression patterns.",
            "  2. Keep service runbooks updated with verified remediation steps.",
            "  3. Record post-incident review action items in incident memory.",
        ]

    lines += [
        "",
        "=" * 68,
    ]

    return "\n".join(lines)


def write_escalation_summary(state: IncidentState, reason: str) -> str:
    """Generates an urgent escalation report for on-call engineers when remediation fails or is rejected."""
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    alert = state.alert
    top_cause = state.selected_root_cause

    lines = [
        "!" * 68,
        f"  🚨 INCIDENT ESCALATION BRIEF — {state.incident_id}",
        "!" * 68,
        "",
        f"**Service:** {alert.service}",
        f"**Severity:** {alert.severity}",
        f"**Escalation Reason:** {reason}",
        f"**Current Status:** {state.status.value}",
        f"**Escalation Time:** {now_iso}",
        "",
        "── INCIDENT SUMMARY ────────────────────────────────────────────────",
        f"  Alert: {alert.description}",
        f"  Triggered: {alert.triggered_at} | Metric: {alert.metric} = {alert.value} (threshold {alert.threshold})",
        "",
        "── INVESTIGATION RESULTS & HYPOTHESIS ──────────────────────────────",
        f"  Leading Hypothesis: {top_cause.label if top_cause else 'None / Inconclusive'}",
        f"  Confidence:         {int(top_cause.confidence * 100) if top_cause else 0}%",
        "",
        "── EVIDENCE ────────────────────────────────────────────────────────",
    ]

    for ev in state.all_evidence[:5]:
        lines.append(f"  • ({ev.source}) {ev.description}")

    if state.missing_evidence:
        lines.append("\n  Degraded Tooling:")
        for m in state.missing_evidence:
            lines.append(f"    ⚠ {m}")

    lines += [
        "",
        "── REMEDIATION ATTEMPTED & OUTCOME ─────────────────────────────────",
    ]

    if state.remediation_history:
        for idx, r in enumerate(state.remediation_history, 1):
            lines.append(f"  Attempt #{idx}: {r.action} on {r.target} [{r.change_id or 'none'}]")
    elif state.proposed_remediation:
        p = state.proposed_remediation
        lines.append(f"  Proposed & Rejected: {p.action} on {p.target} [Change ID: {p.change_id or 'none'}] (Risk: {p.risk})")
        if state.approval_status.decision_reason:
            lines.append(f"  Rejection Reason: {state.approval_status.decision_reason}")
    else:
        lines.append("  No remediation attempted (rejected or insufficient evidence).")

    if state.verification_result:
        lines.append(f"  Verification Result: {state.verification_result.verdict.value} — {state.verification_result.details}")

    lines += [
        "",
        "── REMAINING RISKS & RECOMMENDED HUMAN ACTIONS ─────────────────────",
        "  1. Live production service remains in degraded / failing state.",
        "  2. Inspect primary container logs and database thread dump manually.",
        "  3. Coordinate with team lead before executing manual failover or cluster restart.",
        "",
        "!" * 68,
    ]

    return "\n".join(lines)

