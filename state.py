"""
state.py — Centralized, strongly-typed Incident State Machine.

Maintains complete lifecycle state for an incident, including analyst findings,
evidence fusion, root cause hypotheses, sandbox results, human approval status,
remediation execution, verification, and retry/escalation tracking.
"""

from __future__ import annotations

import base64
import enum
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple


ALLOWED_REMEDIATION_ACTIONS = {"revert_config", "rollback_deploy", "restart_service", "scale_down"}
ALLOWED_REMEDIATION_TARGETS = {
    "checkout-api",
    "registration-api",
    "notification-service",
    "apache-service",
    "ssh-service",
}
SERVICE_ALLOWED_ACTIONS: Dict[str, set[str]] = {
    "apache-service": {"revert_config", "restart_service"},
    "checkout-api": {"rollback_deploy", "revert_config", "restart_service"},
    "registration-api": {"revert_config", "restart_service"},
    "notification-service": {"restart_service", "scale_down"},
    "ssh-service": {"revert_config", "restart_service"},
}

_EPHEMERAL_APPROVAL_SECRET = secrets.token_hex(32)
# Permitted forward clock skew when validating approval token issued_at timestamps.
APPROVAL_CLOCK_SKEW_SECONDS = 30.0


def resolve_production_mode(env: Optional[Dict[str, str]] = None) -> Tuple[bool, Optional[str]]:
    """Authoritative production-mode resolver failing closed on contradictory or invalid flags."""
    e = env if env is not None else os.environ
    raw_pm = e.get("PRODUCTION_MODE")
    raw_ae = e.get("AEGIS_ENV")
    pm_s = str(raw_pm).strip() if raw_pm is not None else ""
    ae_s = str(raw_ae).strip().lower() if raw_ae is not None else ""
    pm_true = pm_s == "1"
    pm_false = pm_s == "0"
    ae_prod = ae_s == "production"
    ae_dev = ae_s in ("development", "dev", "local", "test")

    if (pm_true and ae_dev) or (pm_false and ae_prod):
        return (
            True,
            "Contradictory production configuration: PRODUCTION_MODE and AEGIS_ENV disagree; failing closed.",
        )
    if raw_pm is not None and pm_s != "" and pm_s not in ("0", "1"):
        return (
            True,
            f"Invalid PRODUCTION_MODE={pm_s!r}; expected '0' or '1' (failing closed).",
        )
    if raw_ae is not None and ae_s != "" and ae_s not in ("production", "development", "dev", "local", "test"):
        return (
            True,
            f"Invalid AEGIS_ENV={ae_s!r}; expected 'production' or 'development' (failing closed).",
        )
    return (pm_true or ae_prod), None


def is_production_mode(env: Optional[Dict[str, str]] = None) -> bool:
    """Return True when production mode is active; raise RuntimeError on contradictory flags."""
    is_prod, err = resolve_production_mode(env)
    if err:
        raise RuntimeError(err)
    return is_prod


def get_approval_signing_secret(require_persistent: Optional[bool] = None) -> str:
    """Returns the dedicated HMAC signing secret for approval tokens (never shares ACTIONS_MCP_TOKEN)."""
    secret = os.environ.get("APPROVAL_SIGNING_SECRET", "").strip()
    is_prod = require_persistent if require_persistent is not None else is_production_mode()
    if not secret:
        if is_prod:
            raise RuntimeError("APPROVAL_SIGNING_SECRET must be configured in production mode.")
        secret = _EPHEMERAL_APPROVAL_SECRET
        os.environ.setdefault("APPROVAL_SIGNING_SECRET", secret)
    return secret


def build_canonical_action_payload(
    *,
    action: str,
    target: str,
    change_id: str = "",
    environment: str = "",
    config_key: str = "",
    expected_current_value: Any = None,
    proposed_value: Any = None,
    rollback_params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a canonical, type-preserving action parameter dictionary for integrity hashing."""
    return {
        "action": (action or "").strip().lower(),
        "target": (target or "").strip(),
        "change_id": (change_id or "").strip().upper(),
        "environment": (environment or "").strip().lower(),
        "config_key": (config_key or "").strip(),
        "expected_current_value": expected_current_value,
        "proposed_value": proposed_value,
        "rollback_params": dict(rollback_params) if isinstance(rollback_params, dict) else {},
    }


def compute_action_payload_hash(payload: Dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hex digest of a canonical action payload."""
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def issue_approval_token(
    incident_id: str,
    proposal_id: str,
    action: str,
    target_service: str,
    change_id: str = "",
    decision: str = "APPROVED",
    approver: str = "human-operator",
    ttl_seconds: int = 300,
    approval_id: Optional[str] = None,
    action_payload_hash: str = "",
) -> str:
    """Issues a short-lived HMAC-SHA256 signed approval token bound to exact proposal fields."""
    now = time.time()
    payload: Dict[str, Any] = {
        "approval_id": approval_id or str(uuid.uuid4()),
        "incident_id": (incident_id or "").strip(),
        "proposal_id": (proposal_id or "").strip(),
        "action": (action or "").strip(),
        "target_service": (target_service or "").strip(),
        "change_id": (change_id or "").strip(),
        "decision": (decision or "").strip().upper(),
        "approver": (approver or "human-operator").strip(),
        "issued_at": now,
        "expires_at": now + ttl_seconds,
    }
    ap_hash = (action_payload_hash or "").strip()
    if not ap_hash:
        ap_hash = compute_action_payload_hash(
            build_canonical_action_payload(
                action=action,
                target=target_service,
                change_id=change_id,
            )
        )
    payload["action_payload_hash"] = ap_hash
    raw_json = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    b64_payload = base64.urlsafe_b64encode(raw_json).decode("ascii").rstrip("=")
    sig = hmac.new(
        get_approval_signing_secret().encode("utf-8"),
        b64_payload.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{b64_payload}.{sig}"


def verify_approval_token(
    token: str,
    expected_incident_id: str,
    expected_proposal_id: str,
    expected_action: str,
    expected_target: str,
    expected_change_id: str = "",
    expected_action_payload_hash: str = "",
) -> Tuple[bool, Dict[str, Any], str]:
    """Verifies HMAC signature, expiration, decision, and exact proposal binding."""
    tok = (token or "").strip()
    if not tok or "." not in tok:
        return False, {}, "Approval enforcement failed: missing or malformed approval_token."

    b64_payload, provided_sig = tok.split(".", 1)
    try:
        signing_secret = get_approval_signing_secret()
    except RuntimeError as sec_err:
        return False, {}, f"Approval enforcement failed: {sec_err}"
    expected_sig = hmac.new(
        signing_secret.encode("utf-8"),
        b64_payload.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        return False, {}, "Approval enforcement failed: invalid approval_token signature."

    try:
        padded = b64_payload + "=" * (-len(b64_payload) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except Exception:
        return False, {}, "Approval enforcement failed: unreadable approval_token payload."

    if payload.get("decision") != "APPROVED":
        return False, payload, f"Approval enforcement failed: decision is '{payload.get('decision')}', not APPROVED."

    now = time.time()
    issued_at = payload.get("issued_at")
    if not isinstance(issued_at, (int, float)) or isinstance(issued_at, bool):
        return False, payload, "Approval enforcement failed: invalid approval_token issued_at."
    if issued_at > now + APPROVAL_CLOCK_SKEW_SECONDS:
        return False, payload, "Approval enforcement failed: approval_token issued_at is in the future."

    exp = payload.get("expires_at", 0)
    if not isinstance(exp, (int, float)) or isinstance(exp, bool) or now > exp:
        return False, payload, "Approval enforcement failed: approval_token has expired."

    if not payload.get("approval_id"):
        return False, payload, "Approval enforcement failed: missing approval_id."

    checks = [
        ("incident_id", payload.get("incident_id", ""), (expected_incident_id or "").strip()),
        ("proposal_id", payload.get("proposal_id", ""), (expected_proposal_id or "").strip()),
        ("action", payload.get("action", ""), (expected_action or "").strip()),
        ("target_service", payload.get("target_service", ""), (expected_target or "").strip()),
        ("change_id", payload.get("change_id", ""), (expected_change_id or "").strip()),
    ]
    for field_name, got, want in checks:
        if got != want:
            return False, payload, (
                f"Approval enforcement failed: {field_name} mismatch "
                f"(token='{got}', requested='{want}')."
            )

    tok_hash = str(payload.get("action_payload_hash") or "").strip()
    exp_hash = (expected_action_payload_hash or "").strip()
    strict_payload_hash = False
    try:
        strict_payload_hash = is_production_mode() or os.environ.get("ENFORCE_VALIDATION", "").strip() == "1"
    except RuntimeError as mode_err:
        return False, payload, f"Approval enforcement failed: {mode_err}"
    if strict_payload_hash and (not tok_hash or not exp_hash):
        return False, payload, (
            "Approval enforcement failed: action_payload_hash is required in strict mode "
            "(missing token or expected hash)."
        )
    if tok_hash or exp_hash:
        if not tok_hash or not exp_hash or not hmac.compare_digest(tok_hash, exp_hash):
            return False, payload, (
                "Approval enforcement failed: action_payload_hash mismatch "
                "(token payload does not match authorized action parameters)."
            )

    return True, payload, ""


def sanitize_evidence_text(text: str) -> str:
    """Redacts secrets, API keys, tokens, and PII from log/evidence strings before LLM or memory storage."""
    if not text:
        return text
    s = str(text)
    # Secrets / Tokens / API Keys
    s = re.sub(r"(?i)(bearer\s+)[a-zA-Z0-9_\-\.]+", r"\1***REDACTED***", s)
    s = re.sub(r"\bsk-[A-Za-z0-9_\-]{16,}\b", "***REDACTED_KEY***", s)
    s = re.sub(r"\bAIza[0-9A-Za-z_\-]{20,}\b", "***REDACTED_KEY***", s)
    s = re.sub(r"\bghp_[A-Za-z0-9]{20,}\b", "***REDACTED_KEY***", s)
    s = re.sub(r"\bAKIA[0-9A-Z]{16}\b", "***REDACTED_KEY***", s)
    s = re.sub(r"(?i)\b(password|passwd|pwd|api_key|apikey|secret|token|authorization)\s*[:=]\s*([^\s,;\"']+)", r"\1=***REDACTED***", s)
    # Database / URI connection string credentials (scheme://user:pass@host)
    s = re.sub(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^:\s/]+:)([^@\s]+)(@)", r"\1***REDACTED***\3", s)
    # PII (emails, SSNs)
    s = re.sub(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b", "[REDACTED_EMAIL]", s)
    s = re.sub(r"\b\d{3}-\d{2}-\d{4}\b", "[REDACTED_SSN]", s)
    return s


# Configurable investigation lookback window (minutes) shared across MCP and Python analysts
DEFAULT_INVESTIGATION_WINDOW_MINUTES: int = max(1, int(os.environ.get("INVESTIGATION_WINDOW_MINUTES", "240")))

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
    environment: str = ""
    config_key: str = ""
    expected_current_value: Any = None
    proposed_value: Any = None
    rollback_params: Dict[str, Any] = field(default_factory=dict)
    action_payload_hash: str = ""


@dataclass
class HumanApprovalRecord:
    decision: ApprovalDecision = ApprovalDecision.PENDING
    approver: Optional[str] = None
    decision_reason: Optional[str] = None
    original_action_id: Optional[str] = None
    edited_action: Optional[RemediationProposal] = None
    timestamp: Optional[str] = None
    incident_id: Optional[str] = None
    approved_action: Optional[str] = None
    approved_target: Optional[str] = None
    approved_change_id: Optional[str] = None
    used: bool = False
    expires_at: Optional[float] = None
    approval_id: Optional[str] = None
    approval_token: Optional[str] = None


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
    report_text: str = ""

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


