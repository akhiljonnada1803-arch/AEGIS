"""
evidence_fusion.py — Synthesizes investigation signals, cross-references temporal
and causal evidence, isolates contradictions, ranks hypotheses, and determines if
evidence is sufficient to proceed.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from state import (
    AlertDetails,
    AnalystExecutionResult,
    EvidenceItem,
    IncidentState,
    ONSET_WINDOW_SECONDS,
    RootCauseHypothesis,
    compute_error_onset,
)
from agents.sandbox_runner import run_onset_check


KNOWN_HYPOTHESIS_TEMPLATES: Dict[str, List[Dict[str, Any]]] = {
    "db_conn_leak": [
        {
            "id": "H1",
            "label": "Config change reduced connection pool",
            "requires_change_type": "config_change",
            "required_error_substring": "connection pool exhausted",
            "recommended_action": "revert_config",
            "base_confidence": 0.85,
        },
        {
            "id": "H2",
            "label": "Bad code deploy introduced connection leak",
            "requires_change_type": "deploy",
            "required_error_substring": "connection pool exhausted",
            "recommended_action": "rollback_deploy",
            "base_confidence": 0.70,
        },
        {
            "id": "H3",
            "label": "Traffic spike exceeding database capacity",
            "requires_change_type": None,
            "required_error_substring": "",
            "recommended_action": "restart_service",
            "base_confidence": 0.35,
        },
        {
            "id": "H4",
            "label": "Downstream service timeout / payment gateway outage",
            "requires_change_type": None,
            "required_error_substring": "timeout",
            "recommended_action": "restart_service",
            "base_confidence": 0.30,
        },
    ],
    "bad_deploy": [
        {
            "id": "H1",
            "label": "Bad code deploy causing application crash/NPE",
            "requires_change_type": "deploy",
            "required_error_substring": "nullpointerexception",
            "recommended_action": "rollback_deploy",
            "base_confidence": 0.85,
        },
        {
            "id": "H2",
            "label": "Config change broke service routing or auth",
            "requires_change_type": "config_change",
            "required_error_substring": "",
            "recommended_action": "revert_config",
            "base_confidence": 0.60,
        },
        {
            "id": "H3",
            "label": "Underlying database failure causing 5xx errors",
            "requires_change_type": None,
            "required_error_substring": "",
            "recommended_action": "restart_service",
            "base_confidence": 0.35,
        },
    ],
    "memory_leak": [
        {
            "id": "H1",
            "label": "Application memory leak (unbounded heap / GC overhead)",
            "requires_change_type": None,
            "required_error_substring": "outofmemoryerror",
            "recommended_action": "restart_service",
            "base_confidence": 0.80,
        },
        {
            "id": "H2",
            "label": "Recent code deploy introduced memory regression",
            "requires_change_type": "deploy",
            "required_error_substring": "outofmemoryerror",
            "recommended_action": "rollback_deploy",
            "base_confidence": 0.75,
        },
        {
            "id": "H3",
            "label": "Traffic spike causing sudden OOM",
            "requires_change_type": None,
            "required_error_substring": "",
            "recommended_action": "scale_down",
            "base_confidence": 0.30,
        },
    ],
    "apache": [
        {
            "id": "H1",
            "label": "Config change introduced directory index access restriction",
            "requires_change_type": "config_change",
            "required_error_substring": "directory index forbidden",
            "recommended_action": "revert_config",
            "base_confidence": 0.85,
        },
        {
            "id": "H2",
            "label": "Web server daemon crashed or hung",
            "requires_change_type": None,
            "required_error_substring": "",
            "recommended_action": "restart_service",
            "base_confidence": 0.35,
        },
        {
            "id": "H3",
            "label": "Bad code deploy corrupted static assets",
            "requires_change_type": "deploy",
            "required_error_substring": "",
            "recommended_action": "rollback_deploy",
            "base_confidence": 0.40,
        },
    ],
    "ssh": [
        {
            "id": "H1",
            "label": "Security config change disabled rate limiting / fail2ban jail",
            "requires_change_type": "config_change",
            "required_error_substring": "possible break-in attempt",
            "recommended_action": "revert_config",
            "base_confidence": 0.85,
        },
        {
            "id": "H2",
            "label": "SSH daemon connection slot exhaustion / service hang",
            "requires_change_type": None,
            "required_error_substring": "",
            "recommended_action": "restart_service",
            "base_confidence": 0.40,
        },
        {
            "id": "H3",
            "label": "Defective package update broke ssh authentication",
            "requires_change_type": "deploy",
            "required_error_substring": "",
            "recommended_action": "rollback_deploy",
            "base_confidence": 0.35,
        },
    ],
}


def normalize_incident_type(incident_type: Optional[str]) -> str:
    """Normalize incident_type for internal template lookups without mutating caller metadata."""
    if not isinstance(incident_type, str):
        return ""
    return incident_type.strip().lower()


def fuse_and_rank_evidence(
    incident_type: str,
    alert: AlertDetails,
    logs: Optional[AnalystExecutionResult],
    metrics: Optional[AnalystExecutionResult],
    deploys: Optional[AnalystExecutionResult],
) -> Tuple[List[EvidenceItem], List[RootCauseHypothesis], Optional[RootCauseHypothesis], str, List[str]]:
    """
    Combines evidence from all analysts.
    Returns: (evidence_items, ranked_hypotheses, leading_hypothesis, decision, missing_evidence)
    """
    evidence_items: List[EvidenceItem] = []
    missing_evidence: List[str] = []

    # 1. Inspect Analysts availability
    if not logs or not logs.success:
        missing_evidence.append("Application logs unavailable or timed out")
    if not metrics or not metrics.success:
        missing_evidence.append("Time-series metrics unavailable or timed out")
    if not deploys or not deploys.success:
        missing_evidence.append("Deployment/configuration audit history unavailable or timed out")

    # If all three failed, we cannot proceed
    if len(missing_evidence) >= 3:
        return ([], [], None, "insufficient_evidence", missing_evidence)

    # 2. Extract key signals
    log_data = logs.data if logs and logs.success else {}
    metrics_data = metrics.data if metrics and metrics.success else {}
    deploy_data = deploys.data if deploys and deploys.success else {}

    top_error = log_data.get("top_error", "")
    total_errors = log_data.get("total_errors", 0)
    error_patterns = log_data.get("patterns", [])
    suspect_changes = deploy_data.get("suspect_changes", [])
    anomalies = metrics_data.get("anomalies", [])

    # Find earliest error onset: first error in app.log or first metric threshold crossing
    error_onset = compute_error_onset(error_patterns=error_patterns, anomalies=anomalies)

    # Record Evidence Items
    if total_errors > 0:
        evidence_items.append(EvidenceItem(
            source="logs",
            timestamp=error_onset,
            description=f"Log analysis observed {total_errors} errors; dominant signature: '{top_error}'",
            is_corroborating=True,
            confidence_impact=+0.15
        ))
    elif logs and logs.success:
        evidence_items.append(EvidenceItem(
            source="logs",
            timestamp=alert.triggered_at,
            description="No significant error spikes observed in application logs",
            is_corroborating=False,
            confidence_impact=-0.20
        ))

    if anomalies:
        metric_summary = ", ".join(f"{a['metric']} (peak {a['peak_value']})" for a in anomalies)
        evidence_items.append(EvidenceItem(
            source="metrics",
            timestamp=anomalies[0].get("threshold_crossed_at"),
            description=f"Metric anomaly detected: {metric_summary}",
            is_corroborating=True,
            confidence_impact=+0.15
        ))

    if suspect_changes:
        for ch in suspect_changes:
            ch_type = ch.get("event_type") or ch.get("type", "unknown")
            ch_id = ch.get("event_id") or ch.get("id", "unknown")
            ch_time = ch.get("timestamp") or ch.get("time", "")
            evidence_items.append(EvidenceItem(
                source="deploys",
                timestamp=ch_time,
                description=f"Suspect change detected: {ch_type} [{ch_id}] at {ch_time} ('{ch.get('description', '')}')",
                is_corroborating=True,
                confidence_impact=+0.20
            ))
    elif deploys and deploys.success:
        evidence_items.append(EvidenceItem(
            source="deploys",
            timestamp=alert.triggered_at,
            description="No deploys or configuration changes found in the 30-minute pre-alert window",
            is_corroborating=False,
            confidence_impact=-0.10
        ))

    # 3. Evaluate Hypotheses for the Incident Type
    normalized_type = normalize_incident_type(incident_type)
    templates = KNOWN_HYPOTHESIS_TEMPLATES.get(normalized_type)
    if not templates:
        return (
            evidence_items,
            [],
            None,
            "insufficient_evidence",
            missing_evidence + [f"Unknown incident scenario '{incident_type}'; no diagnostic templates found."]
        )
    hypotheses: List[RootCauseHypothesis] = []

    change_types_present = set()
    for ch in suspect_changes:
        ctype = ch.get("event_type") or ch.get("type", "")
        if ctype:
            change_types_present.add(ctype)

    for tmpl in templates:
        supporting: List[str] = []
        contradicting: List[str] = []
        confidence = tmpl["base_confidence"]
        eliminated = False
        elimination_reason = None

        # Requirement: Deployment or Config Change dependency
        req_change = tmpl.get("requires_change_type")
        if req_change:
            if req_change not in change_types_present:
                eliminated = True
                elimination_reason = f"No {req_change} occurred in the pre-alert window"
                contradicting.append(elimination_reason)
                confidence = 0.05
            else:
                # Find the most relevant change (prefer matching service and passing onset check)
                candidates = [
                    c for c in suspect_changes
                    if (c.get("event_type") or c.get("type")) == req_change
                ]
                matching_change = None
                best_onset = None
                for cand in candidates:
                    c_time = cand.get("timestamp") or cand.get("time", "")
                    if c_time and error_onset:
                        o_res = run_onset_check(error_onset, c_time, window_seconds=ONSET_WINDOW_SECONDS)
                        if o_res.get("passes"):
                            matching_change = cand
                            best_onset = o_res
                            break
                        elif best_onset is None:
                            matching_change = cand
                            best_onset = o_res
                    elif matching_change is None:
                        matching_change = cand

                ch_time = (matching_change.get("timestamp") or matching_change.get("time", "")) if matching_change else None
                ch_id = (matching_change.get("event_id") or matching_change.get("id")) if matching_change else "unknown"
                supporting.append(f"{req_change} confirmed ({ch_id})")

                # Check Temporal Causality via Sandbox
                if ch_time and error_onset:
                    onset_check = best_onset or run_onset_check(error_onset, ch_time, window_seconds=ONSET_WINDOW_SECONDS)
                    if onset_check.get("passes"):
                        supporting.append(f"Onset check passed: delta {onset_check.get('delta_seconds')}s within window")
                        confidence += 0.10
                    else:
                        eliminated = True
                        elimination_reason = f"Temporal mismatch: delta {onset_check.get('delta_seconds')}s outside allowable window"
                        contradicting.append(elimination_reason)
                        confidence = 0.10

        # Pattern requirement (e.g. log substring)
        req_pattern = tmpl.get("required_error_substring", "").lower()
        if req_pattern:
            pattern_aliases = [req_pattern]
            if "pool" in req_pattern:
                pattern_aliases.extend(["pool exhausted", "hikaripool", "connection pool"])
            if "forbidden" in req_pattern:
                pattern_aliases.extend(["directory index forbidden", "forbidden by rule"])
            if "break-in" in req_pattern:
                pattern_aliases.extend(["possible break-in attempt", "failed password", "invalid user"])
            matched = any(
                alias in top_error.lower() or any(alias in p.get("error", "").lower() for p in error_patterns)
                for alias in pattern_aliases
            )
            if matched:
                supporting.append(f"Error pattern '{req_pattern}' confirmed in logs ({total_errors} occurrences)")
                confidence += 0.08
            else:
                contradicting.append(f"Expected error pattern '{req_pattern}' was not observed")
                confidence -= 0.25

        # Heuristic checks on traffic spike
        if tmpl["id"] in ("H3", "H4") and normalized_type == "db_conn_leak":
            metric_names = [a["metric"] for a in anomalies]
            if "request_rate_rpm" not in metric_names:
                eliminated = True
                elimination_reason = "Request rate metrics remained normal; traffic spike ruled out"
                contradicting.append(elimination_reason)
                confidence = 0.05
            if tmpl["id"] == "H4" and "connection pool" in top_error.lower():
                eliminated = True
                elimination_reason = "Downstream timeout occurred after pool exhaustion (downstream cascade, not root cause)"
                contradicting.append(elimination_reason)
                confidence = 0.05

        # Degraded metrics penalty
        if not metrics or not metrics.success or metrics.timeout_occurred:
            confidence *= 0.85

        # Clamp confidence
        confidence = min(max(round(confidence, 2), 0.01), 0.98)

        hypotheses.append(RootCauseHypothesis(
            id=tmpl["id"],
            label=tmpl["label"],
            confidence=confidence if not eliminated else min(confidence, 0.15),
            summary=f"{tmpl['label']} (Confidence: {int(confidence*100)}%)",
            supporting_evidence=supporting,
            contradicting_evidence=contradicting,
            eliminated=eliminated,
            elimination_reason=elimination_reason,
            recommended_action=tmpl.get("recommended_action", "restart_service"),
        ))

    # Rank hypotheses: non-eliminated first, sorted by confidence desc
    hypotheses.sort(key=lambda h: (not h.eliminated, h.confidence), reverse=True)

    leading = hypotheses[0] if hypotheses and not hypotheses[0].eliminated else None

    # Decision rule: Need at least one valid leading hypothesis with confidence >= 0.40
    # and no total absence of evidence
    if not leading or leading.confidence < 0.40 or (len(missing_evidence) >= 2 and total_errors == 0):
        decision = "insufficient_evidence"
    else:
        decision = "proceed_to_remediation"

    return (evidence_items, hypotheses, leading, decision, missing_evidence)

