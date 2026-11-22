"""
state.py — Centralized, strongly-typed Incident State Machine.

Maintains complete lifecycle state for an incident, including analyst findings,
evidence fusion, root cause hypotheses, sandbox results, human approval status,
remediation execution, verification, and retry/escalation tracking.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


# Temporal causality window heuristics (in seconds)
ONSET_WINDOW_DEPLOY_EXCEPTION_SECONDS: int = 300      # 5 minutes: code deploys with runtime exceptions/crashes
ONSET_WINDOW_CONFIG_POOL_SECONDS: int = 900          # 15 minutes: config changes with connection pool/timeout errors
ONSET_WINDOW_CONFIG_MEMORY_SECONDS: int = 14400      # 4 hours: config changes with gradual OOM/memory leaks
ONSET_WINDOW_DEFAULT_SECONDS: int = 600              # 10 minutes: default causality window
ONSET_WINDOW_SECONDS: int = ONSET_WINDOW_DEFAULT_SECONDS  # Backward compatibility
ONSET_WINDOW_MINUTES: int = ONSET_WINDOW_SECONDS // 60


def get_causality_window_seconds(
    change_type: Optional[str] = None,
    error_pattern: Optional[str] = None,
) -> int:
    """Return allowable causality window (in seconds) based on change type and error pattern heuristics.
    
    Heuristics:
    - deploy + exception-style errors: 300s (5m)
    - config change + pool/timeout errors: 900s (15m)
    - config change + OOM/memory errors: 14400s (4h)
    - default: 600s (10m)
    """
    ctype = (change_type or "").strip().lower()
    epat = (error_pattern or "").strip().lower()

    is_deploy = ctype in ("deploy", "code_deploy", "rollback_deploy")
    is_config = ctype in ("config", "config_change", "revert_config")

    # 1. deploy + exception-style errors -> 300s
    if is_deploy and any(k in epat for k in ("nullpointer", "npe", "exception", "crash", "5xx", "error")):
        return ONSET_WINDOW_DEPLOY_EXCEPTION_SECONDS

    # 2. config change + pool/timeout errors -> 900s
    if is_config and any(k in epat for k in ("pool", "connection", "timeout", "hikari", "exhaust")):
        return ONSET_WINDOW_CONFIG_POOL_SECONDS

    # 3. config change + OOM/memory errors -> 14400s
    if is_config and any(k in epat for k in ("oom", "memory", "outofmemory", "gc", "heap")):
        return ONSET_WINDOW_CONFIG_MEMORY_SECONDS

    if is_deploy:
        return ONSET_WINDOW_DEPLOY_EXCEPTION_SECONDS

    return ONSET_WINDOW_DEFAULT_SECONDS


def compute_error_onset(
    error_patterns: Optional[List[Dict[str, Any]]] = None,
    anomalies: Optional[List[Dict[str, Any]]] = None,
    logs: Optional[Any] = None,
    metrics: Optional[Any] = None,
) -> Optional[str]:
    """
    Computes the error onset timestamp: the timestamp of the FIRST error in app.log
    (or the first metric threshold crossing if logs have no errors), NOT the alert trigger time.
    """
    patterns = error_patterns
    if patterns is None and logs:
        data = getattr(logs, "data", logs) if hasattr(logs, "data") else (logs if isinstance(logs, dict) else {})
        patterns = data.get("patterns", []) if isinstance(data, dict) else []

    if patterns:
        log_timestamps = [p.get("first_seen") for p in patterns if isinstance(p, dict) and p.get("first_seen")]
        if log_timestamps:
            return sorted(log_timestamps)[0]

    anoms = anomalies
    if anoms is None and metrics:
        data = getattr(metrics, "data", metrics) if hasattr(metrics, "data") else (metrics if isinstance(metrics, dict) else {})
        anoms = data.get("anomalies", []) if isinstance(data, dict) else []

    if anoms:
        metric_timestamps = [a.get("threshold_crossed_at") for a in anoms if isinstance(a, dict) and a.get("threshold_crossed_at")]
        if metric_timestamps:
            return sorted(metric_timestamps)[0]

    return None


class IncidentStatus(str, enum.Enum):
    ALERT_RECEIVED = "ALERT_RECEIVED"
    INITIALIZE_INCIDENT = "INITIALIZE_INCIDENT"
    PARALLEL_INVESTIGATION = "PARALLEL_INVESTIGATION"
    EVIDENCE_FUSION = "EVIDENCE_FUSION"
    SANDBOX_VALIDATION = "SANDBOX_VALIDATION"
    ROOT_CAUSE_ANALYSIS = "ROOT_CAUSE_ANALYSIS"
    REMEDIATION_PLANNING = "REMEDIATION_PLANNING"
    AWAITING_HUMAN_APPROVAL = "AWAITING_HUMAN_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    SIMULATED_EXECUTION = "SIMULATED_EXECUTION"
    VERIFICATION = "VERIFICATION"
    RECOVERED = "RECOVERED"
    NOT_RECOVERED = "NOT_RECOVERED"
    RETRYING = "RETRYING"
    ESCALATED = "ESCALATED"
    FINAL_REPORT = "FINAL_REPORT"
    CLOSED = "CLOSED"


class ApprovalDecision(str, enum.Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    EDITED = "EDITED"
    REJECTED = "REJECTED"


class VerificationVerdict(str, enum.Enum):
    RECOVERED = "recovered"
    PARTIALLY_RECOVERED = "partially_recovered"
    STILL_FAILING = "still_failing"
    VERIFICATION_FAILED = "verification_failed"


@dataclass
class AlertDetails:
    incident_id: str
    alert_name: str
    service: str
    severity: str
    triggered_at: str
    metric: str
    value: float
    threshold: float
    description: str


@dataclass
class AnalystExecutionResult:
    analyst_name: str
    success: bool
    duration_ms: float
    data: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    timeout_occurred: bool = False
    is_partial: bool = False


@dataclass
class EvidenceItem:
    source: str  # "logs", "metrics", "deploys", "sandbox"
    timestamp: Optional[str]
    description: str
    is_corroborating: bool = True
    metric_name: Optional[str] = None
    confidence_impact: float = 0.0


@dataclass
class RootCauseHypothesis:
    id: str
    label: str
    confidence: float  # 0.0 to 1.0
    summary: str
    supporting_evidence: List[str] = field(default_factory=list)
    contradicting_evidence: List[str] = field(default_factory=list)
    eliminated: bool = False
    elimination_reason: Optional[str] = None
    recommended_action: str = ""


@dataclass
class SandboxValidationResult:
    status: str  # "passed", "warning", "failed"
    checks: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    failed_checks: List[str] = field(default_factory=list)


@dataclass
class RemediationProposal:
    action_id: str
    action: str  # revert_config, rollback_deploy, restart_service, scale_down
    target: str
    change_id: Optional[str]
    description: str
    reason: str
    risk: str  # "low", "medium", "high"
    expected_outcome: List[str] = field(default_factory=list)
    preconditions: List[str] = field(default_factory=list)
    verification_criteria: List[str] = field(default_factory=list)
    rollback_plan: List[str] = field(default_factory=list)
    blast_radius: str = ""
    requires_approval: bool = True


@dataclass
class HumanApprovalRecord:
    decision: ApprovalDecision = ApprovalDecision.PENDING
    approver: Optional[str] = None
    decision_reason: Optional[str] = None
    original_action_id: Optional[str] = None
    edited_action: Optional[RemediationProposal] = None
    timestamp: Optional[str] = None


@dataclass
class RemediationExecutionRecord:
    operation_id: str
    action: str
    target: str
    change_id: Optional[str]
    status: str  # "simulated_applied", "failed", "blocked"
    executed_at: str
    details: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None


@dataclass
class VerificationResult:
    verdict: VerificationVerdict
    metric_checked: str
    post_fix_value: float
    threshold: float
    details: str
    timestamp: str


@dataclass
class TimelineEvent:
    timestamp: str
    status: IncidentStatus
    event_description: str
    actor: str = "orchestrator"


@dataclass
class IncidentState:
    incident_id: str
    alert: AlertDetails
    severity: str
    status: IncidentStatus = IncidentStatus.ALERT_RECEIVED
    
    # Analyst results
    logs_findings: Optional[AnalystExecutionResult] = None
    metrics_findings: Optional[AnalystExecutionResult] = None
    deployment_findings: Optional[AnalystExecutionResult] = None
    
    # Evidence Fusion & RCA
    all_evidence: List[EvidenceItem] = field(default_factory=list)
    supporting_evidence: List[str] = field(default_factory=list)
    contradicting_evidence: List[str] = field(default_factory=list)
    missing_evidence: List[str] = field(default_factory=list)
    fusion_decision: str = "proceed_to_remediation"  # or "insufficient_evidence"
    
    root_cause_hypotheses: List[RootCauseHypothesis] = field(default_factory=list)
    selected_root_cause: Optional[RootCauseHypothesis] = None
    confidence: float = 0.0
    
    # Sandbox validation
    sandbox_results: Optional[SandboxValidationResult] = None
    
    # Remediation & Approval
    proposed_remediation: Optional[RemediationProposal] = None
    approval_status: HumanApprovalRecord = field(default_factory=HumanApprovalRecord)
    remediation_history: List[RemediationProposal] = field(default_factory=list)
    
    # Execution & Verification
    execution_result: Optional[RemediationExecutionRecord] = None
    verification_result: Optional[VerificationResult] = None
    
    # Retry & Escalation
    retry_count: int = 0
    max_retries: int = 1
    escalation_reason: Optional[str] = None
    
    # History & Observability
    timeline: List[TimelineEvent] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    memory_context: Optional[Dict[str, Any]] = None
    discovered_mcp_tools: List[str] = field(default_factory=list)
    selected_mcp_tools: List[str] = field(default_factory=list)
    mcp_execution_history: List[Dict[str, Any]] = field(default_factory=list)

    def add_timeline_event(self, description: str, actor: str = "orchestrator") -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        self.timeline.append(TimelineEvent(
            timestamp=now_iso,
            status=self.status,
            event_description=description,
            actor=actor
        ))

    def transition_to(self, new_status: IncidentStatus, reason: str = "", validate: bool = True) -> None:
        """Validates and applies an explicit state transition."""
        if validate and self.status != new_status:
            allowed = ALLOWED_TRANSITIONS.get(self.status, set())
            if new_status not in allowed:
                raise ValueError(
                    f"Illegal state transition from {self.status.value} to {new_status.value}. "
                    f"Allowed transitions: {[s.value for s in allowed]}"
                )
        self.status = new_status
        desc = f"Transitioned to {new_status.value}" + (f": {reason}" if reason else "")
        self.add_timeline_event(desc)


ALLOWED_TRANSITIONS: Dict[IncidentStatus, set[IncidentStatus]] = {
    IncidentStatus.ALERT_RECEIVED: {IncidentStatus.INITIALIZE_INCIDENT, IncidentStatus.ESCALATED},
    IncidentStatus.INITIALIZE_INCIDENT: {IncidentStatus.PARALLEL_INVESTIGATION, IncidentStatus.ESCALATED},
    IncidentStatus.PARALLEL_INVESTIGATION: {IncidentStatus.EVIDENCE_FUSION, IncidentStatus.ESCALATED},
    IncidentStatus.EVIDENCE_FUSION: {IncidentStatus.ROOT_CAUSE_ANALYSIS, IncidentStatus.ESCALATED},
    IncidentStatus.ROOT_CAUSE_ANALYSIS: {IncidentStatus.REMEDIATION_PLANNING, IncidentStatus.ESCALATED},
    IncidentStatus.REMEDIATION_PLANNING: {IncidentStatus.SANDBOX_VALIDATION, IncidentStatus.ESCALATED},
    IncidentStatus.SANDBOX_VALIDATION: {IncidentStatus.AWAITING_HUMAN_APPROVAL, IncidentStatus.ESCALATED},
    IncidentStatus.AWAITING_HUMAN_APPROVAL: {IncidentStatus.APPROVED, IncidentStatus.REJECTED, IncidentStatus.AWAITING_HUMAN_APPROVAL, IncidentStatus.ESCALATED},
    IncidentStatus.APPROVED: {IncidentStatus.SIMULATED_EXECUTION, IncidentStatus.ESCALATED},
    IncidentStatus.REJECTED: {IncidentStatus.ESCALATED},
    IncidentStatus.SIMULATED_EXECUTION: {IncidentStatus.VERIFICATION, IncidentStatus.ESCALATED},
    IncidentStatus.VERIFICATION: {IncidentStatus.RECOVERED, IncidentStatus.NOT_RECOVERED, IncidentStatus.ESCALATED},
    IncidentStatus.RECOVERED: {IncidentStatus.FINAL_REPORT, IncidentStatus.CLOSED, IncidentStatus.ESCALATED},
    IncidentStatus.NOT_RECOVERED: {IncidentStatus.RETRYING, IncidentStatus.ESCALATED},
    IncidentStatus.RETRYING: {IncidentStatus.REMEDIATION_PLANNING, IncidentStatus.ESCALATED},
    IncidentStatus.FINAL_REPORT: {IncidentStatus.CLOSED, IncidentStatus.ESCALATED},
    IncidentStatus.ESCALATED: set(),
    IncidentStatus.CLOSED: set(),
}


