"""
gateway/app.py — AEGIS FastAPI Operations Command Center Gateway.

Single unified HTTP + SSE gateway bridging the React/R3F frontend with:
  - BackendSessionManager / IncidentOrchestrator
  - Evidence / Actions / Intel MCP health checks
  - TrueForge runtime availability
  - MemoryStore & Verification Engine
  - Human Approval workflow (HTTP 409 conflict enforcement, zero token leakage)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from cost_intelligence import (
    BudgetConfig,
    BudgetController,
    BudgetExhaustedError,
    CostTracker,
    ModelRouter,
    ReasoningTier,
)
from gateway.services import (
    DependencyHealthService,
    OperationalMetrics,
    TopologyProvider,
    TrueForgeAdapter,
    TrueForgeAdapterError,
    TrueForgeVerificationResult,
    VerificationOutcome,
)
from gateway.services.trueforge_adapter import TrueForgePausedProposal
from security.audit_integrity import AuditIntegrityError
from security.transport_policy import validate_transport_config
from security.operator_auth import Operator, OperatorAuth, require_operator, require_operator_csrf
from security.structured_logging import (
    get_correlation_context,
    get_structured_logger,
    log_event,
    reset_correlation_context,
    run_with_current_context,
    sanitize_log_text,
    set_correlation_context,
    validate_or_generate_request_id,
)
from storage.gateway_store import GatewayStateStoreProtocol, GatewayStoreError, SQLiteGatewayStore

_gw_logger = get_structured_logger("gateway", "aegis.gateway")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from agents.orchestrator import (
    IncidentOrchestrator,
    load_alert_from_file,
    write_escalation_summary,
    write_report_from_state,
)
from apply_fix_server import get_fixes_log_path, read_jsonl_records
from gateway.event_bus import EventBus, SubscriberLimitError
from memory.memory_store import MemoryStore
from state import (
    AlertDetails,
    AnalystExecutionResult,
    ApprovalDecision,
    EvidenceItem,
    HumanApprovalRecord,
    IncidentState,
    IncidentStatus,
    RemediationExecutionRecord,
    RemediationProposal,
    RootCauseHypothesis,
    SandboxValidationResult,
    VerificationResult,
    VerificationVerdict,
    get_approval_signing_secret,
    build_canonical_action_payload,
    compute_action_payload_hash,
    issue_approval_token,
    resolve_production_mode,
    sanitize_evidence_text,
)
from web.server import get_applied_fixes, get_memory_data, get_scenario_logs, get_scenario_telemetry

INCIDENTS_DIR = ROOT_DIR / "data" / "incidents"
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"
WEB_DIR = ROOT_DIR / "web"

INFRASTRUCTURE_NODES = [
    {"id": "tls-ingress", "name": "TLS Edge Ingress", "type": "ingress", "layer": "edge"},
    {"id": "api-gateway", "name": "API Gateway", "type": "gateway", "layer": "edge"},
    {"id": "auth-broker", "name": "Auth Broker", "type": "service", "layer": "core"},
    {"id": "ssh-service", "name": "SSH Bastion Service", "type": "service", "layer": "core"},
    {"id": "registration-api", "name": "Registration API", "type": "service", "layer": "app"},
    {"id": "checkout-api", "name": "Checkout API", "type": "service", "layer": "app"},
    {"id": "notification-service", "name": "Notification Service", "type": "service", "layer": "app"},
    {"id": "inventory-service", "name": "Inventory Service", "type": "service", "layer": "app"},
    {"id": "payment-gateway-adapter", "name": "Payment Adapter", "type": "service", "layer": "app"},
    {"id": "apache-service", "name": "Apache HTTP Service", "type": "service", "layer": "app"},
    {"id": "search-indexer", "name": "Search Indexer", "type": "worker", "layer": "data"},
    {"id": "primary-postgres", "name": "Primary PostgreSQL", "type": "database", "layer": "data"},
    {"id": "redis-session-cache", "name": "Redis Session Cache", "type": "cache", "layer": "data"},
    {"id": "kafka-event-bus", "name": "Kafka Event Bus", "type": "queue", "layer": "data"},
]

INFRASTRUCTURE_EDGES = [
    {"source": "tls-ingress", "target": "api-gateway"},
    {"source": "tls-ingress", "target": "apache-service"},
    {"source": "api-gateway", "target": "auth-broker"},
    {"source": "ssh-service", "target": "auth-broker"},
    {"source": "api-gateway", "target": "registration-api"},
    {"source": "api-gateway", "target": "checkout-api"},
    {"source": "registration-api", "target": "primary-postgres"},
    {"source": "registration-api", "target": "redis-session-cache"},
    {"source": "registration-api", "target": "kafka-event-bus"},
    {"source": "checkout-api", "target": "inventory-service"},
    {"source": "checkout-api", "target": "payment-gateway-adapter"},
    {"source": "checkout-api", "target": "primary-postgres"},
    {"source": "checkout-api", "target": "kafka-event-bus"},
    {"source": "kafka-event-bus", "target": "notification-service"},
    {"source": "kafka-event-bus", "target": "search-indexer"},
    {"source": "search-indexer", "target": "primary-postgres"},
]


_SCENARIO_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_SAFE_PROPOSAL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,127}$")
_MAX_REPORT_CHARS = 65536
_MAX_INVESTIGATION_JSON_BYTES = 131072


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _serialize_investigation_state(st: IncidentState) -> tuple[Optional[str], Optional[str], Optional[float]]:
    """Serialize sanitized, size-bounded investigation state for SQLite persistence."""
    evidence_list = [
        {
            "source": str(e.source),
            "timestamp": str(e.timestamp),
            "description": sanitize_log_text(e.description, max_len=1024),
            "is_corroborating": bool(e.is_corroborating),
            "confidence_impact": _safe_float(e.confidence_impact, 0.0),
        }
        for e in (st.all_evidence or [])[:50]
    ]
    hyp_list = [
        {
            "id": str(h.id),
            "label": sanitize_log_text(h.label, max_len=512),
            "summary": sanitize_log_text(h.summary, max_len=1024),
            "supporting_evidence": [sanitize_log_text(x, max_len=512) for x in (h.supporting_evidence or [])[:15]],
            "contradicting_evidence": [sanitize_log_text(x, max_len=512) for x in (h.contradicting_evidence or [])[:15]],
            "confidence": _safe_float(h.confidence, 0.0),
            "eliminated": bool(h.eliminated),
            "elimination_reason": sanitize_log_text(h.elimination_reason, max_len=512),
            "recommended_action": str(h.recommended_action or ""),
        }
        for h in (st.root_cause_hypotheses or [])[:20]
    ]
    sandbox_dict: Optional[Dict[str, Any]] = None
    if st.sandbox_results:
        sandbox_dict = {
            "status": str(st.sandbox_results.status),
            "checks": [
                {str(k): (sanitize_log_text(v, max_len=512) if isinstance(v, str) else v) for k, v in c.items()}
                for c in (st.sandbox_results.checks or [])[:20]
                if isinstance(c, dict)
            ],
            "warnings": [sanitize_log_text(w, max_len=512) for w in (st.sandbox_results.warnings or [])[:20]],
            "failed_checks": [sanitize_log_text(fc, max_len=512) for fc in (st.sandbox_results.failed_checks or [])[:20]],
        }
    inv_payload: Dict[str, Any] = {
        "logs_ok": bool(st.logs_findings and st.logs_findings.success),
        "metrics_ok": bool(st.metrics_findings and st.metrics_findings.success),
        "deploys_ok": bool(st.deployment_findings and st.deployment_findings.success),
        "missing_evidence": [sanitize_log_text(m, max_len=256) for m in (st.missing_evidence or [])[:20]],
        "errors": [sanitize_log_text(err, max_len=512) for err in (st.errors or [])[:20]],
        "fusion_decision": str(st.fusion_decision or ""),
        "escalation_reason": sanitize_log_text(st.escalation_reason, max_len=1024) if st.escalation_reason else "",
        "all_evidence": evidence_list,
        "root_cause_hypotheses": hyp_list,
        "sandbox_results": sandbox_dict,
    }
    inv_json = json.dumps(inv_payload)
    if len(inv_json.encode("utf-8")) > _MAX_INVESTIGATION_JSON_BYTES:
        if inv_payload.get("sandbox_results"):
            inv_payload["sandbox_results"]["checks"] = []
        inv_payload["all_evidence"] = evidence_list[:20]
        inv_payload["root_cause_hypotheses"] = hyp_list[:10]
        inv_json = json.dumps(inv_payload)

    sel_json: Optional[str] = None
    if st.selected_root_cause:
        sc = st.selected_root_cause
        sel_json = json.dumps(
            {
                "id": str(sc.id),
                "label": sanitize_log_text(sc.label, max_len=512),
                "summary": sanitize_log_text(sc.summary, max_len=1024),
                "supporting_evidence": [sanitize_log_text(x, max_len=512) for x in (sc.supporting_evidence or [])[:15]],
                "contradicting_evidence": [sanitize_log_text(x, max_len=512) for x in (sc.contradicting_evidence or [])[:15]],
                "confidence": _safe_float(sc.confidence, 0.0),
                "eliminated": bool(sc.eliminated),
                "elimination_reason": sanitize_log_text(sc.elimination_reason, max_len=512),
                "recommended_action": str(sc.recommended_action or ""),
            }
        )
    conf_val = _safe_float(st.confidence, 0.0) if st.confidence else None
    has_inv = bool(
        evidence_list
        or hyp_list
        or sandbox_dict
        or inv_payload["logs_ok"]
        or inv_payload["metrics_ok"]
        or inv_payload["deploys_ok"]
        or inv_payload["missing_evidence"]
        or inv_payload["errors"]
        or inv_payload["escalation_reason"]
    )
    return (inv_json if has_inv else None), sel_json, conf_val


def _restore_investigation_state(st: IncidentState, row: Dict[str, Any]) -> None:
    """Restore persisted report_text and structured investigation fields onto IncidentState."""
    if row.get("report_text"):
        st.report_text = str(row["report_text"])
    if row.get("confidence") is not None:
        st.confidence = _safe_float(row["confidence"], 0.0)

    sel_raw = row.get("selected_root_cause_json")
    if sel_raw:
        try:
            sd = json.loads(sel_raw)
            if isinstance(sd, dict):
                st.selected_root_cause = RootCauseHypothesis(**sd)
        except Exception:
            pass

    inv_raw = row.get("investigation_json")
    if not inv_raw:
        return
    try:
        inv = json.loads(inv_raw)
    except Exception:
        return
    if not isinstance(inv, dict):
        return

    if inv.get("logs_ok"):
        st.logs_findings = AnalystExecutionResult(analyst_name="log_analyst", success=True, duration_ms=0.0, data={})
    if inv.get("metrics_ok"):
        st.metrics_findings = AnalystExecutionResult(analyst_name="metrics_analyst", success=True, duration_ms=0.0, data={})
    if inv.get("deploys_ok"):
        st.deployment_findings = AnalystExecutionResult(analyst_name="deploy_analyst", success=True, duration_ms=0.0, data={})
    st.missing_evidence = [str(x) for x in (inv.get("missing_evidence") or [])]
    st.errors = [str(x) for x in (inv.get("errors") or [])]
    st.fusion_decision = str(inv.get("fusion_decision") or "")
    st.escalation_reason = str(inv.get("escalation_reason") or "")

    for item in inv.get("all_evidence") or []:
        if isinstance(item, dict):
            try:
                st.all_evidence.append(EvidenceItem(**item))
            except Exception:
                continue
    for item in inv.get("root_cause_hypotheses") or []:
        if isinstance(item, dict):
            try:
                st.root_cause_hypotheses.append(RootCauseHypothesis(**item))
            except Exception:
                continue
    sr = inv.get("sandbox_results")
    if isinstance(sr, dict):
        try:
            st.sandbox_results = SandboxValidationResult(**sr)
        except Exception:
            pass


def _resolve_scenario_dir(scenario: str) -> Path:
    """Safely validate and resolve a scenario folder strictly inside INCIDENTS_DIR."""
    if not isinstance(scenario, str):
        raise HTTPException(status_code=400, detail="Invalid scenario identifier.")
    raw = scenario.strip()
    decoded = urllib.parse.unquote(urllib.parse.unquote(raw)).strip()
    if (
        not raw
        or not decoded
        or "\x00" in raw
        or "\x00" in decoded
        or ".." in raw
        or ".." in decoded
        or any(sep in raw or sep in decoded for sep in ("/", "\\", ":"))
        or Path(raw).is_absolute()
        or Path(decoded).is_absolute()
        or raw != decoded
        or not _SCENARIO_NAME_RE.fullmatch(decoded)
    ):
        raise HTTPException(status_code=400, detail="Invalid scenario identifier.")

    root = INCIDENTS_DIR.resolve()
    candidate = INCIDENTS_DIR / decoded
    if candidate.is_symlink():
        raise HTTPException(status_code=400, detail="Invalid scenario identifier.")
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise HTTPException(status_code=400, detail="Invalid scenario identifier.") from exc

    if resolved == root or resolved.parent != root or not resolved.is_relative_to(root):
        raise HTTPException(status_code=400, detail="Invalid scenario identifier.")
    if not resolved.is_dir() or not (resolved / "alert.json").is_file():
        raise HTTPException(status_code=404, detail=f"Scenario '{decoded}' not found")
    return resolved


def _populate_state_from_trueforge_artifacts(
    st: IncidentState,
    proposal: Optional[RemediationProposal],
    artifacts: Dict[str, Any],
) -> None:
    """Normalizes structured tool.response outputs from TrueForge onto IncidentState."""
    if not isinstance(artifacts, dict) or not artifacts:
        return

    logs_d = artifacts.get("search_logs")
    if isinstance(logs_d, dict) and logs_d.get("success") is True:
        st.logs_findings = AnalystExecutionResult(
            analyst_name="log_analyst",
            success=True,
            duration_ms=0.0,
            data=logs_d,
        )
        total_err = _safe_int(logs_d.get("total_errors"), 0)
        top_err = str(logs_d.get("top_error") or "")
        patterns = logs_d.get("patterns") if isinstance(logs_d.get("patterns"), list) else []
        first_seen = (
            str(patterns[0].get("first_seen") or "")
            if patterns and isinstance(patterns[0], dict)
            else ""
        )
        st.all_evidence.append(
            EvidenceItem(
                source="logs",
                timestamp=first_seen or st.alert.triggered_at,
                description=(
                    f"Log analysis observed {total_err} errors; dominant signature: '{top_err}'"
                    if total_err > 0
                    else "No significant error spikes observed in application logs"
                ),
                is_corroborating=total_err > 0,
                confidence_impact=0.15 if total_err > 0 else -0.20,
            )
        )

    met_d = artifacts.get("query_metrics")
    if isinstance(met_d, dict) and met_d.get("success") is True:
        st.metrics_findings = AnalystExecutionResult(
            analyst_name="metrics_analyst",
            success=True,
            duration_ms=0.0,
            data=met_d,
        )
        anoms = met_d.get("anomalies") if isinstance(met_d.get("anomalies"), list) else []
        dict_anoms = [a for a in anoms if isinstance(a, dict)]
        if dict_anoms:
            summary = ", ".join(
                f"{a.get('metric', 'unknown')} (peak {a.get('peak_value', '?')})"
                for a in dict_anoms
            )
            st.all_evidence.append(
                EvidenceItem(
                    source="metrics",
                    timestamp=str(dict_anoms[0].get("threshold_crossed_at") or st.alert.triggered_at),
                    description=f"Metric anomaly detected: {summary}",
                    is_corroborating=True,
                    confidence_impact=0.15,
                )
            )

    dep_d = artifacts.get("get_deploy_history")
    if isinstance(dep_d, dict) and dep_d.get("success") is True:
        st.deployment_findings = AnalystExecutionResult(
            analyst_name="deploy_analyst",
            success=True,
            duration_ms=0.0,
            data=dep_d,
        )
        suspects = dep_d.get("suspect_changes") if isinstance(dep_d.get("suspect_changes"), list) else []
        for ch in suspects:
            if not isinstance(ch, dict):
                continue
            ch_type = ch.get("event_type") or ch.get("type", "unknown")
            ch_id = ch.get("event_id") or ch.get("id", "unknown")
            ch_time = str(ch.get("timestamp") or ch.get("time") or "")
            st.all_evidence.append(
                EvidenceItem(
                    source="deploys",
                    timestamp=ch_time,
                    description=f"Suspect change detected: {ch_type} [{ch_id}] at {ch_time} ('{ch.get('description', '')}')",
                    is_corroborating=True,
                    confidence_impact=0.20,
                )
            )

    rank_d = artifacts.get("rank_root_causes")
    if isinstance(rank_d, dict) and rank_d.get("success") is True and rank_d.get("templates_available") is True:
        hyps: List[RootCauseHypothesis] = []
        for item in rank_d.get("ranked_hypotheses") or []:
            if not isinstance(item, dict):
                continue
            hyps.append(
                RootCauseHypothesis(
                    id=str(item.get("id") or f"H{len(hyps) + 1}"),
                    label=str(item.get("label") or ""),
                    summary=str(item.get("label") or ""),
                    supporting_evidence=[str(x) for x in (item.get("supporting_evidence") or [])],
                    contradicting_evidence=[str(x) for x in (item.get("contradicting_evidence") or [])],
                    confidence=_safe_float(item.get("confidence"), 0.0),
                    eliminated=False,
                    recommended_action=str(item.get("recommended_action") or ""),
                )
            )
        for item in rank_d.get("eliminated_hypotheses") or []:
            if not isinstance(item, dict):
                continue
            hyps.append(
                RootCauseHypothesis(
                    id=str(item.get("id") or f"H{len(hyps) + 1}"),
                    label=str(item.get("label") or ""),
                    summary=str(item.get("label") or ""),
                    confidence=_safe_float(item.get("confidence"), 0.0),
                    eliminated=True,
                    elimination_reason=str(item.get("elimination_reason") or ""),
                    recommended_action=str(item.get("recommended_action") or ""),
                )
            )
        st.root_cause_hypotheses = hyps
        active = [h for h in hyps if not h.eliminated]
        if active:
            st.selected_root_cause = active[0]
            st.confidence = _safe_float(rank_d.get("leading_confidence"), active[0].confidence)

    val_d = artifacts.get("validate_proposal")
    if isinstance(val_d, dict) and val_d.get("success") is True:
        st.sandbox_results = SandboxValidationResult(
            status=str(val_d.get("status") or "unknown"),
            checks=[c for c in (val_d.get("checks") or []) if isinstance(c, dict)],
            warnings=[str(w) for w in (val_d.get("warnings") or [])],
            failed_checks=[str(r) for r in (val_d.get("failed_reasons") or [])],
        )
        if proposal is not None:
            if val_d.get("risk"):
                proposal.risk = str(val_d["risk"])
            if val_d.get("blast_radius"):
                proposal.blast_radius = str(val_d["blast_radius"])
            if isinstance(val_d.get("rollback_plan"), list):
                proposal.rollback_plan = [str(x) for x in val_d["rollback_plan"]]
            if isinstance(val_d.get("preconditions"), list):
                proposal.preconditions = [str(x) for x in val_d["preconditions"]]

    mem_d = artifacts.get("recall_similar_incidents")
    if isinstance(mem_d, dict) and mem_d.get("success") is True and mem_d.get("match_found") is True:
        st.memory_context = {
            "matched_incident_id": sanitize_log_text(mem_d.get("matched_incident_id"), max_len=128),
            "past_cause": sanitize_log_text(mem_d.get("past_cause"), max_len=512),
            "outcome": sanitize_log_text(mem_d.get("outcome"), max_len=128),
            "similarity_score": _safe_float(mem_d.get("similarity_score"), 0.0),
        }


def get_execution_mode() -> str:
    """Returns 'trueforge' when AEGIS_EXECUTION_MODE=trueforge, else 'stdio' (default)."""
    mode = os.environ.get("AEGIS_EXECUTION_MODE", "stdio").strip().lower()
    return "trueforge" if mode == "trueforge" else "stdio"


def _check_tcp(port: int, host: str = "127.0.0.1", timeout: float = 0.15) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _check_trueforge_status() -> str:
    for url in ("http://localhost:8790/api/v1/agents", "http://127.0.0.1:8790/api/v1/agents"):
        try:
            with urllib.request.urlopen(url, timeout=0.4) as resp:
                if resp.status == 200:
                    return "live"
        except Exception:
            continue
    return "disconnected"


def _map_severity(sev: str) -> str:
    s = (sev or "").strip().upper()
    if s in ("P1", "SEV-1", "CRITICAL"):
        return "critical"
    if s in ("P2", "SEV-2", "HIGH", "DEGRADED", "WARNING"):
        return "degraded"
    if s in ("P3", "P4", "LOW", "INFO"):
        return "healthy"
    return "unknown"


def _map_status_and_phase(st: IncidentStatus) -> tuple[str, str]:
    mapping = {
        IncidentStatus.ALERT_RECEIVED: ("investigating", "alert_ingestion"),
        IncidentStatus.INITIALIZE_INCIDENT: ("investigating", "initialization"),
        IncidentStatus.PARALLEL_INVESTIGATION: ("investigating", "evidence_collection"),
        IncidentStatus.EVIDENCE_FUSION: ("diagnosing", "evidence_fusion"),
        IncidentStatus.ROOT_CAUSE_ANALYSIS: ("diagnosing", "root_cause_analysis"),
        IncidentStatus.REMEDIATION_PLANNING: ("proposing", "remediation_planning"),
        IncidentStatus.SANDBOX_VALIDATION: ("validating", "sandbox_validation"),
        IncidentStatus.AWAITING_HUMAN_APPROVAL: ("awaiting_approval", "human_approval"),
        IncidentStatus.APPROVED: ("executing", "approved"),
        IncidentStatus.REJECTED: ("rejected", "rejected"),
        IncidentStatus.SIMULATED_EXECUTION: ("executing", "remediation_execution"),
        IncidentStatus.VERIFICATION: ("verifying", "post_fix_verification"),
        IncidentStatus.RECOVERED: ("resolved", "recovered"),
        IncidentStatus.NOT_RECOVERED: ("verifying", "not_recovered"),
        IncidentStatus.RETRYING: ("replanning", "retrying"),
        IncidentStatus.FINAL_REPORT: ("resolved", "final_report"),
        IncidentStatus.CLOSED: ("resolved", "closed"),
        IncidentStatus.ESCALATED: ("escalated", "escalated"),
    }
    return mapping.get(st, ("unknown", st.value.lower()))


class TriggerRequest(BaseModel):
    scenario: str = "bad_deploy"
    metrics_timeout: bool = False
    auto_replan: bool = False


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class ApprovalDecisionRequest(BaseModel):
    decision: str
    reason: str = ""


def _parse_pos_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
        return val if val >= 1 else default
    except ValueError:
        return default


def _parse_pos_float_env(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
        return val if val > 0.0 else default
    except ValueError:
        return default


class LedgerRecoveryError(RuntimeError):
    """Raised when startup or reconciliation fails to read/decrypt Actions MCP ledgers."""


class GatewayController:
    """Manages active orchestrator sessions, durable approval state, and live SSE event emission."""

    def __init__(self, store: Optional[GatewayStateStoreProtocol] = None) -> None:
        self.bus = EventBus()
        self._lock = threading.Lock()
        get_approval_signing_secret()
        db_path = os.environ.get("GATEWAY_DB_PATH", "").strip() or str(ROOT_DIR / "data" / "gateway_state.db")
        self.store: GatewayStateStoreProtocol = store or SQLiteGatewayStore(db_path)
        self.sessions: Dict[str, IncidentState] = {}
        self.scenario_by_incident: Dict[str, str] = {}
        self.created_at_by_incident: Dict[str, str] = {}
        self.updated_at_by_incident: Dict[str, str] = {}
        self.approvals: Dict[str, Dict[str, Any]] = {}
        self.reconciliation_required: Dict[str, bool] = {}
        self.active_incident_id: Optional[str] = None
        self.cost_tracker = CostTracker()
        self.max_concurrent_incidents = _parse_pos_int_env("AEGIS_MAX_CONCURRENT_INCIDENTS", 10)
        is_prod_mode, prod_err = resolve_production_mode()
        if prod_err:
            raise RuntimeError(prod_err)
        default_ttl_s = 600.0 if is_prod_mode else 1800.0
        self.pending_approval_ttl_seconds = _parse_pos_float_env("AEGIS_PENDING_APPROVAL_TTL_SECONDS", default_ttl_s)
        self.estimated_turn_cost_usd = _parse_pos_float_env("AEGIS_ESTIMATED_TURN_COST_USD", 0.02)
        budget_cfg = BudgetConfig(
            per_incident_usd=_parse_pos_float_env("AEGIS_PER_INCIDENT_BUDGET_USD", 0.25),
            monthly_usd=_parse_pos_float_env("AEGIS_MONTHLY_BUDGET_USD", 25.00),
            max_llm_calls=_parse_pos_int_env("AEGIS_MAX_LLM_CALLS_PER_INCIDENT", 8),
            max_reasoning_rounds=_parse_pos_int_env("AEGIS_MAX_REASONING_ROUNDS", 4),
        )
        budget_db_env = os.environ.get("AEGIS_BUDGET_DB_PATH", "").strip()
        budget_db_path = budget_db_env or str(ROOT_DIR / "data" / "budget.sqlite3")
        self.budget_controller = BudgetController(config=budget_cfg, db_path=budget_db_path)
        self.model_router = ModelRouter()
        self.metrics = OperationalMetrics()
        self.topology_provider = TopologyProvider(
            nodes=INFRASTRUCTURE_NODES,
            edges=INFRASTRUCTURE_EDGES,
            tcp_checker=_check_tcp,
            status_mapper=_map_status_and_phase,
        )
        self.health_service = DependencyHealthService(
            tcp_checker=_check_tcp,
            trueforge_checker=_check_trueforge_status,
            db_paths_provider=self._get_db_paths,
            metrics=self.metrics,
        )

        self._approval_gates: Dict[str, Dict[str, Any]] = {}
        self._reconcile_on_startup()

    @staticmethod
    def _resolve_consumed_approvals_db_path(fixes_log: Optional[Path] = None) -> Path:
        appr_env = os.environ.get("APPROVAL_STORE_PATH", "").strip()
        if appr_env:
            return Path(appr_env).resolve()
        legacy_env = os.environ.get("AEGIS_CONSUMED_APPROVALS_DB", "").strip()
        if legacy_env:
            return Path(legacy_env).resolve()
        if os.environ.get("APPLIED_FIXES_PATH", "").strip():
            log_path = fixes_log if fixes_log is not None else get_fixes_log_path()
            return log_path.with_suffix(".approvals.db")
        return ROOT_DIR / "consumed_approvals.db"

    def _get_db_paths(self) -> Dict[str, Optional[Path]]:
        gw_path = getattr(self.store, "db_path", None)
        fixes_log = get_fixes_log_path()
        appr_path = self._resolve_consumed_approvals_db_path(fixes_log)
        auth_env = os.environ.get("AEGIS_AUTH_DB_PATH", "").strip()
        auth_path = Path(auth_env).resolve() if auth_env else (ROOT_DIR / "data" / "auth" / "operator_auth.sqlite3")
        return {"gateway_db": gw_path, "approvals_db": appr_path, "auth_db": auth_path}

    def _record_timeline(
        self,
        incident_id: str,
        event_type: str,
        *,
        event_id: Optional[str] = None,
        approval_id: Optional[str] = None,
        proposal_id: Optional[str] = None,
        operation_id: Optional[str] = None,
        outcome: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        req_id, _ = get_correlation_context()
        ev_id = event_id or f"{incident_id}:{event_type}:{uuid.uuid4().hex[:12]}"
        self.store.append_timeline_event(
            event_id=ev_id,
            incident_id=incident_id,
            event_type=event_type,
            timestamp=datetime.now(timezone.utc).isoformat(),
            request_id=req_id,
            approval_id=approval_id,
            proposal_id=proposal_id,
            operation_id=operation_id,
            outcome=outcome,
            details=details or {},
        )

    def _build_incident_kwargs(self, st: IncidentState) -> Dict[str, Any]:
        inc_id = st.incident_id
        now = datetime.now(timezone.utc).isoformat()
        created = self.created_at_by_incident.get(inc_id, now)
        updated = self.updated_at_by_incident.get(inc_id, now)
        alert_d = asdict(st.alert)
        alert_d["description"] = sanitize_evidence_text(str(alert_d.get("description") or ""))
        prop_json: Optional[str] = None
        if st.proposed_remediation:
            pd = asdict(st.proposed_remediation)
            pd["description"] = sanitize_evidence_text(str(pd.get("description") or ""))
            pd["reason"] = sanitize_evidence_text(str(pd.get("reason") or ""))
            prop_json = json.dumps(pd)
        exec_json: Optional[str] = None
        if st.execution_result:
            ed = asdict(st.execution_result)
            if ed.get("error"):
                ed["error"] = sanitize_evidence_text(str(ed["error"]))
            exec_json = json.dumps(ed)
        ver_json: Optional[str] = None
        if st.verification_result:
            vd = asdict(st.verification_result)
            vd["verdict"] = st.verification_result.verdict.value
            vd["details"] = sanitize_evidence_text(str(vd.get("details") or ""))
            ver_json = json.dumps(vd)
        inv_json, sel_json, conf_val = _serialize_investigation_state(st)
        rep_text = (
            sanitize_log_text(st.report_text, max_len=_MAX_REPORT_CHARS)
            if getattr(st, "report_text", "")
            else None
        )
        return {
            "incident_id": inc_id,
            "scenario": self.scenario_by_incident.get(inc_id, ""),
            "status": st.status.value,
            "alert_json": json.dumps(alert_d),
            "proposal_json": prop_json,
            "execution_json": exec_json,
            "verification_json": ver_json,
            "reconciliation_required": self.reconciliation_required.get(inc_id, False),
            "created_at": created,
            "updated_at": updated,
            "report_text": rep_text,
            "investigation_json": inv_json,
            "selected_root_cause_json": sel_json,
            "confidence": conf_val,
        }

    def _persist_incident(
        self,
        st: IncidentState,
        audit_events: Optional[List[tuple[str, Dict[str, Any]]]] = None,
    ) -> None:
        kwargs = self._build_incident_kwargs(st)
        self.store.save_incident(**kwargs, audit_events=audit_events)

    def _persist_incident_and_approval(
        self,
        st: IncidentState,
        approval: Dict[str, Any],
        audit_events: Optional[List[tuple[str, Dict[str, Any]]]] = None,
    ) -> None:
        kwargs = self._build_incident_kwargs(st)
        self.store.save_incident_and_approval(kwargs, approval, audit_events=audit_events)

    @classmethod
    def _load_actions_ledgers(cls) -> tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], set[str], set[str]]:
        by_appr: Dict[str, Dict[str, Any]] = {}
        by_prop: Dict[str, Dict[str, Any]] = {}
        fixes_log = get_fixes_log_path()
        if fixes_log.exists():
            try:
                for rec in read_jsonl_records(fixes_log):
                    if rec.get("approval_id"):
                        by_appr[str(rec["approval_id"])] = rec
                    if rec.get("proposal_id"):
                        by_prop[str(rec["proposal_id"])] = rec
            except Exception as exc:
                log_event(_gw_logger, logging.ERROR, "recovery.ledger_load_failed", outcome="error", error=type(exc).__name__)
                raise LedgerRecoveryError(f"Failed loading applied_fixes ledger: {type(exc).__name__}") from exc

        consumed_apprs: set[str] = set()
        consumed_props: set[str] = set()
        appr_db_path = cls._resolve_consumed_approvals_db_path(fixes_log)

        if appr_db_path.exists():
            try:
                conn = sqlite3.connect(str(appr_db_path), timeout=5.0)
                try:
                    rows = conn.execute("SELECT approval_id, proposal_id FROM consumed_approvals;").fetchall()
                    for a_id, p_id in rows:
                        if a_id:
                            consumed_apprs.add(str(a_id))
                        if p_id:
                            consumed_props.add(str(p_id))
                finally:
                    conn.close()
            except Exception as exc:
                log_event(_gw_logger, logging.ERROR, "recovery.approvals_db_failed", outcome="error", error=type(exc).__name__)
                raise LedgerRecoveryError(f"Failed reading consumed_approvals store: {type(exc).__name__}") from exc
        return by_appr, by_prop, consumed_apprs, consumed_props

    def _reconcile_on_startup(self) -> None:
        inc_rows = self.store.load_all_incidents()
        apr_rows = self.store.load_all_approvals()
        if not inc_rows and not apr_rows:
            return

        by_appr, by_prop, consumed_apprs, consumed_props = self._load_actions_ledgers()
        apprs_by_inc: Dict[str, List[Dict[str, Any]]] = {}
        for apr in apr_rows:
            self.approvals[apr["approval_id"]] = apr
            apprs_by_inc.setdefault(apr["incident_id"], []).append(apr)

        for row in inc_rows:
            inc_id = row["incident_id"]
            alert_d = json.loads(row["alert_json"])
            alert_obj = AlertDetails(**alert_d)
            st = IncidentState(incident_id=inc_id, alert=alert_obj, severity=alert_obj.severity)
            st.status = IncidentStatus(row["status"])
            if row.get("proposal_json"):
                st.proposed_remediation = RemediationProposal(**json.loads(row["proposal_json"]))
            if row.get("execution_json"):
                st.execution_result = RemediationExecutionRecord(**json.loads(row["execution_json"]))
            if row.get("verification_json"):
                vd = json.loads(row["verification_json"])
                vd["verdict"] = VerificationVerdict(vd["verdict"])
                st.verification_result = VerificationResult(**vd)
            _restore_investigation_state(st, row)

            self.sessions[inc_id] = st
            self.scenario_by_incident[inc_id] = row["scenario"]
            self.created_at_by_incident[inc_id] = row["created_at"]
            self.updated_at_by_incident[inc_id] = row["updated_at"]
            self.reconciliation_required[inc_id] = bool(row.get("reconciliation_required", 0))

            inc_apprs = apprs_by_inc.get(inc_id, [])
            if not inc_apprs:
                continue
            apr = inc_apprs[-1]
            apr_id = apr["approval_id"]
            prop_id = apr["proposal_id"]
            fix_rec = by_appr.get(apr_id) or by_prop.get(prop_id)
            if fix_rec and (
                (fix_rec.get("incident_id") and str(fix_rec.get("incident_id")) != inc_id)
                or (fix_rec.get("approval_id") and str(fix_rec.get("approval_id")) != apr_id)
            ):
                fix_rec = None
            is_consumed = apr_id in consumed_apprs or prop_id in consumed_props

            if fix_rec:
                if not st.execution_result or not st.execution_result.operation_id:
                    st.execution_result = RemediationExecutionRecord(
                        operation_id=str(fix_rec.get("operation_id", "")),
                        action=str(fix_rec.get("action", apr.get("action", ""))),
                        target=str(fix_rec.get("target", apr.get("target", ""))),
                        change_id=fix_rec.get("change_id") or apr.get("change_id"),
                        status="simulated_applied",
                        executed_at=str(fix_rec.get("time", "")),
                        details={"approval_id": apr_id, "proposal_id": prop_id, "recovered_from_ledger": True},
                    )
                if apr["status"] == "pending":
                    apr["status"] = "approved"
                    self.store.upsert_approval(apr)
                is_verified_closed = (
                    st.status == IncidentStatus.CLOSED
                    and st.verification_result is not None
                    and st.verification_result.verdict == VerificationVerdict.RECOVERED
                )
                if not is_verified_closed and st.status != IncidentStatus.NOT_RECOVERED:
                    st.status = IncidentStatus.ESCALATED
                    self.reconciliation_required[inc_id] = True
                    self._persist_incident(st)
            elif is_consumed:
                st.status = IncidentStatus.ESCALATED
                self.reconciliation_required[inc_id] = True
                if not st.execution_result:
                    st.execution_result = RemediationExecutionRecord(
                        operation_id="",
                        action=str(apr.get("action", "")),
                        target=str(apr.get("target", "")),
                        change_id=apr.get("change_id"),
                        status="inconsistent_ledger",
                        executed_at=datetime.now(timezone.utc).isoformat(),
                        details={"approval_id": apr_id, "proposal_id": prop_id, "reconciliation_required": True},
                        error="Approval consumed in consumed_approvals.db without matching applied_fixes.jsonl record.",
                    )
                self._persist_incident(st)
            elif apr["status"] == "approved":
                # Approved before crash, not executed in Actions MCP: never auto-execute apply_fix
                st.status = IncidentStatus.ESCALATED
                self.reconciliation_required[inc_id] = True
                self._persist_incident(st)
            elif apr["status"] == "pending":
                st.status = IncidentStatus.AWAITING_HUMAN_APPROVAL
                self._persist_incident(st)

    def _emit(self, event_type: str, payload: Dict[str, Any], dedupe_key: Optional[str] = None) -> None:
        self.bus.publish(event_type, payload, dedupe_key=dedupe_key)

    def _update_timestamp(self, incident_id: str) -> str:
        now = datetime.now(timezone.utc).isoformat()
        self.updated_at_by_incident[incident_id] = now
        return now

    def _is_proposal_id_in_use(self, prop_id: str) -> bool:
        """Return True if prop_id is already present in memory, Gateway SQLite, or Actions ledgers."""
        with self._lock:
            if any(str(a.get("proposal_id") or "") == prop_id for a in self.approvals.values()):
                return True
        if hasattr(self.store, "proposal_exists") and self.store.proposal_exists(prop_id):
            return True
        try:
            _, by_prop, _, consumed_props = self._load_actions_ledgers()
            if prop_id in by_prop or prop_id in consumed_props:
                return True
        except LedgerRecoveryError:
            return True
        return False

    def _active_incident_count_locked(self) -> int:
        terminal = (
            IncidentStatus.CLOSED,
            IncidentStatus.ESCALATED,
            IncidentStatus.NOT_RECOVERED,
        )
        return sum(1 for st in self.sessions.values() if st.status not in terminal)

    def _expire_stale_pending_approvals_locked(self) -> None:
        """Expire stale AWAITING_HUMAN_APPROVAL incidents to ESCALATED (never auto-approve) to free slots."""
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        ttl_s = self.pending_approval_ttl_seconds
        for inc_id, st in list(self.sessions.items()):
            if st.status != IncidentStatus.AWAITING_HUMAN_APPROVAL:
                continue
            ts_raw = self.updated_at_by_incident.get(inc_id) or self.created_at_by_incident.get(inc_id) or ""
            if not ts_raw:
                continue
            try:
                ts_dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                if ts_dt.tzinfo is None:
                    ts_dt = ts_dt.replace(tzinfo=timezone.utc)
            except Exception:
                continue
            if (now_dt - ts_dt).total_seconds() < ttl_s:
                continue

            reason = f"Pending approval expired after {ttl_s:.0f}s TTL timeout."
            st.status = IncidentStatus.ESCALATED
            st.escalation_reason = reason
            if not st.report_text:
                st.report_text = write_escalation_summary(st, reason)
            self._update_timestamp(inc_id)
            self._persist_incident(
                st,
                audit_events=[("incident.escalated", {"reason": "pending_approval_ttl_expired"})],
            )
            for apr_id, apr in self.approvals.items():
                if apr.get("incident_id") == inc_id and apr.get("status") == "pending":
                    self.store.decide_approval_atomic(
                        approval_id=apr_id,
                        decision_status="rejected",
                        approver="System-TTL",
                        reason=reason,
                        decided_at=now_iso,
                        audit_event=("approval.expired", {"approval_id": apr_id, "incident_id": inc_id}),
                    )
                    apr["status"] = "rejected"
                    apr["decided_by"] = "System-TTL"
                    apr["decision_reason"] = reason
                    apr["decided_at"] = now_iso
            gate = self._approval_gates.get(inc_id)
            if gate is not None:
                gate["decision"] = (ApprovalDecision.REJECTED, "System-TTL", reason, None)
                gate["decision_event"].set()

    def _reserve_trueforge_turn_budget(
        self,
        incident_id: str,
        reasoning_round: int = 1,
    ) -> tuple[str, float, str]:
        """Route and atomically reserve budget before dispatching a TrueForge LLM turn."""
        decision = self.model_router.route(
            incident_id=incident_id,
            deterministic_confidence=0.0,
            conflicting_evidence=False,
            tracker=self.cost_tracker,
            budget_controller=self.budget_controller,
            reasoning_round=reasoning_round,
        )
        if decision.tier == ReasoningTier.TIER_3_HUMAN_ESCALATION:
            raise BudgetExhaustedError(decision.reason)
        est_cost = self.estimated_turn_cost_usd
        res_id = self.budget_controller.reserve(
            incident_id=incident_id,
            estimated_cost_usd=est_cost,
            tracker=self.cost_tracker,
            reasoning_round=reasoning_round,
        )
        return res_id, est_cost, decision.model

    def _reconcile_trueforge_turn_budget(
        self,
        res_id: Optional[str],
        incident_id: str,
        actual_cost_usd: float,
        model: str,
    ) -> None:
        if not res_id:
            return
        try:
            self.budget_controller.reconcile(
                res_id,
                actual_cost_usd=actual_cost_usd,
                incident_id=incident_id,
                is_llm=True,
            )
        finally:
            self.cost_tracker.record_usage(
                {
                    "incident_id": incident_id,
                    "provider": "trueforge",
                    "model": model,
                    "cost_usd": actual_cost_usd,
                    "is_llm": True,
                }
            )

    def _reserve_incident_run(
        self,
        template_alert: AlertDetails,
        scenario: str,
        now: str,
        *,
        gate: Optional[Dict[str, Any]] = None,
        use_cryptographic_secrets: bool = False,
    ) -> tuple[str, AlertDetails, IncidentState, Optional[str]]:
        """Atomically allocate and reserve a unique incident run ID across memory and SQLite."""
        base_incident_id = template_alert.incident_id
        with self._lock:
            self._expire_stale_pending_approvals_locked()
            if self._active_incident_count_locked() >= self.max_concurrent_incidents:
                raise HTTPException(
                    status_code=429,
                    detail=f"Maximum concurrent incidents reached ({self.max_concurrent_incidents}).",
                )
            run_id = ""
            alert: Optional[AlertDetails] = None
            st_init: Optional[IncidentState] = None
            for _ in range(16):
                suffix = secrets.token_hex(8) if use_cryptographic_secrets else uuid.uuid4().hex[:16]
                cand_id = f"{base_incident_id}-{suffix}"
                if (
                    cand_id in self.sessions
                    or cand_id in self._approval_gates
                    or cand_id in self.scenario_by_incident
                ):
                    continue
                if hasattr(self.store, "incident_exists") and self.store.incident_exists(cand_id):
                    continue
                cand_alert = AlertDetails(
                    incident_id=cand_id,
                    alert_name=template_alert.alert_name,
                    service=template_alert.service,
                    severity=template_alert.severity,
                    triggered_at=template_alert.triggered_at,
                    metric=template_alert.metric,
                    value=template_alert.value,
                    threshold=template_alert.threshold,
                    description=template_alert.description,
                )
                alert_json = json.dumps(
                    {
                        **asdict(cand_alert),
                        "description": sanitize_evidence_text(str(cand_alert.description or "")),
                    }
                )
                if hasattr(self.store, "reserve_incident_id"):
                    if not self.store.reserve_incident_id(cand_id, scenario, alert_json, now, now):
                        continue
                run_id = cand_id
                alert = cand_alert
                st_init = IncidentState(
                    incident_id=run_id,
                    alert=alert,
                    severity=alert.severity,
                    status=IncidentStatus.INITIALIZE_INCIDENT,
                )
                self.sessions[run_id] = st_init
                break

            if not run_id or alert is None or st_init is None:
                raise HTTPException(status_code=503, detail="Unable to allocate unique incident run identifier.")

            prev_active_id = self.active_incident_id
            if gate is not None:
                self._approval_gates[run_id] = gate
            self.active_incident_id = run_id
            self.scenario_by_incident[run_id] = scenario
            self.created_at_by_incident[run_id] = now
            self.updated_at_by_incident[run_id] = now
            self.reconciliation_required[run_id] = False
            return run_id, alert, st_init, prev_active_id

    def _rollback_unstarted_reservation(
        self,
        incident_id: str,
        prev_active_id: Optional[str],
        cause: Exception,
    ) -> None:
        """Roll back an unstarted reservation from memory and SQLite without affecting prior runs."""
        with self._lock:
            self.sessions.pop(incident_id, None)
            self._approval_gates.pop(incident_id, None)
            self.scenario_by_incident.pop(incident_id, None)
            self.created_at_by_incident.pop(incident_id, None)
            self.updated_at_by_incident.pop(incident_id, None)
            self.reconciliation_required.pop(incident_id, None)
            if self.active_incident_id == incident_id:
                self.active_incident_id = prev_active_id
        if hasattr(self.store, "release_reserved_incident"):
            try:
                self.store.release_reserved_incident(incident_id)
            except Exception as db_exc:
                log_event(
                    _gw_logger,
                    logging.ERROR,
                    "trigger.rollback_failed",
                    incident_id=incident_id,
                    outcome="error",
                    error=str(db_exc),
                )
        log_event(
            _gw_logger,
            logging.ERROR,
            "trigger.rolled_back",
            incident_id=incident_id,
            outcome="rolled_back",
            error=str(cause),
        )

    def trigger_scenario(
        self,
        scenario: str,
        metrics_timeout: bool = False,
        auto_replan: bool = False,
    ) -> Dict[str, Any]:
        inc_dir = _resolve_scenario_dir(scenario)
        scenario = inc_dir.name
        alert_file = inc_dir / "alert.json"

        template_alert = load_alert_from_file(alert_file)
        base_incident_id = template_alert.incident_id
        now = datetime.now(timezone.utc).isoformat()

        ready_ev = threading.Event()
        dec_ev = threading.Event()
        done_ev = threading.Event()
        gate = {
            "ready_event": ready_ev,
            "decision_event": dec_ev,
            "done_event": done_ev,
            "decision": None,
            "worker": None,
            "auto_replan": bool(auto_replan),
            "metrics_timeout": bool(metrics_timeout),
        }

        incident_id, alert, _st_init, prev_active_id = self._reserve_incident_run(
            template_alert,
            scenario,
            now,
            gate=gate,
            use_cryptographic_secrets=False,
        )

        try:
            self._emit(
                "incident.created",
                {
                    "incident_id": incident_id,
                    "scenario": scenario,
                    "source": "scenario",
                    "service": alert.service,
                    "severity": _map_severity(alert.severity),
                    "status": "investigating",
                },
            )
            log_event(_gw_logger, logging.INFO, "incident.created", incident_id=incident_id, outcome="created", scenario=scenario)
            self._record_timeline(incident_id, "incident.created", outcome="created", details={"scenario": scenario})
            log_event(_gw_logger, logging.INFO, "investigation.started", incident_id=incident_id, outcome="started", execution_mode=get_execution_mode())
            self._record_timeline(incident_id, "investigation.started", outcome="started", details={"execution_mode": get_execution_mode()})
        except Exception as exc:
            self._rollback_unstarted_reservation(incident_id, prev_active_id, exc)
            raise HTTPException(status_code=503, detail=f"Failed initializing incident run: {exc}") from exc

        def approval_cb(proposal: RemediationProposal, st: IncidentState):
            apr_id = f"APR-{st.incident_id}-{proposal.action_id}"
            with self._lock:
                self.sessions[st.incident_id] = st
                self._update_timestamp(st.incident_id)
                self.approvals[apr_id] = {
                    "approval_id": apr_id,
                    "incident_id": st.incident_id,
                    "proposal_id": proposal.action_id,
                    "action": proposal.action,
                    "target": proposal.target,
                    "change_id": proposal.change_id,
                    "risk": proposal.risk,
                    "blast_radius": [proposal.target] + ([proposal.blast_radius] if proposal.blast_radius else []),
                    "status": "pending",
                    "execution_mode": "simulated",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "evidence_summary": [e.description for e in st.all_evidence[:4]],
                }
                self._persist_incident_and_approval(
                    st,
                    self.approvals[apr_id],
                    audit_events=[
                        (
                            "approval.requested",
                            {"approval_id": apr_id, "proposal_id": proposal.action_id, "action": proposal.action, "target": proposal.target},
                        )
                    ],
                )
            self._emit("evidence.collected", {"incident_id": st.incident_id, "count": len(st.all_evidence)})
            log_event(_gw_logger, logging.INFO, "evidence.collection.completed", incident_id=st.incident_id, outcome="completed", count=len(st.all_evidence))
            self._record_timeline(
                st.incident_id,
                "evidence.collection.completed",
                event_id=f"{st.incident_id}:evidence.collection.completed:{proposal.action_id}",
                proposal_id=proposal.action_id,
                outcome="completed",
                details={"count": len(st.all_evidence)},
            )
            self._emit(
                "analysis.completed",
                {
                    "incident_id": st.incident_id,
                    "leading_cause": st.selected_root_cause.label if st.selected_root_cause else None,
                    "confidence": st.confidence,
                },
            )
            log_event(_gw_logger, logging.INFO, "analysis.completed", incident_id=st.incident_id, outcome="completed")
            self._record_timeline(
                st.incident_id,
                "analysis.completed",
                event_id=f"{st.incident_id}:analysis.completed:{proposal.action_id}",
                proposal_id=proposal.action_id,
                outcome="completed",
                details={"leading_cause": st.selected_root_cause.label if st.selected_root_cause else None},
            )
            self._emit(
                "remediation.proposed",
                {
                    "incident_id": st.incident_id,
                    "proposal_id": proposal.action_id,
                    "action": proposal.action,
                    "target": proposal.target,
                    "validation_status": st.sandbox_results.status if st.sandbox_results else "unknown",
                },
            )
            log_event(_gw_logger, logging.INFO, "remediation.proposed", incident_id=st.incident_id, proposal_id=proposal.action_id, outcome="proposed")
            self._record_timeline(
                st.incident_id,
                "remediation.proposed",
                event_id=f"{st.incident_id}:remediation.proposed:{proposal.action_id}",
                proposal_id=proposal.action_id,
                outcome="proposed",
                details={"action": proposal.action, "target": proposal.target},
            )
            self._emit(
                "approval.requested",
                {
                    "approval_id": apr_id,
                    "incident_id": st.incident_id,
                    "proposal_id": proposal.action_id,
                    "action": proposal.action,
                    "target": proposal.target,
                    "status": "pending",
                },
            )
            log_event(_gw_logger, logging.INFO, "approval.requested", incident_id=st.incident_id, approval_id=apr_id, proposal_id=proposal.action_id, outcome="pending")
            self._record_timeline(
                st.incident_id,
                "approval.requested",
                event_id=f"{st.incident_id}:approval.requested:{apr_id}",
                approval_id=apr_id,
                proposal_id=proposal.action_id,
                outcome="pending",
                details={"action": proposal.action, "target": proposal.target},
            )
            ready_ev.set()
            if not dec_ev.wait(timeout=self.pending_approval_ttl_seconds):
                return ApprovalDecision.REJECTED, "Gateway-Timeout", "Approval timed out", None
            with self._lock:
                res = gate["decision"] or (ApprovalDecision.REJECTED, "Operator", "No decision", None)
                dec_ev.clear()
                return res

        def worker():
            try:
                inc_type = scenario.replace("_repeat", "")
                orch = IncidentOrchestrator(
                    incident_dir=str(inc_dir),
                    incident_type=inc_type,
                    approval_callback=approval_cb,
                    inject_metrics_timeout=bool(metrics_timeout),
                    enable_mcp=True,
                    cost_tracker=self.cost_tracker,
                    incident_id=incident_id,
                    persist_scenario_reports=False,
                )
                final_st = orch.run()
                with self._lock:
                    self.sessions[final_st.incident_id] = final_st
                    self._update_timestamp(final_st.incident_id)
                    final_audit: List[tuple[str, Dict[str, Any]]] = []
                    op_id_final = final_st.execution_result.operation_id if final_st.execution_result else None
                    prop_id_final = final_st.proposed_remediation.action_id if final_st.proposed_remediation else None
                    if final_st.verification_result:
                        final_audit.append(
                            (
                                "verification.result",
                                {"operation_id": op_id_final, "verdict": final_st.verification_result.verdict.value},
                            )
                        )
                    if final_st.status == IncidentStatus.CLOSED:
                        final_audit.append(("incident.resolved", {"proposal_id": prop_id_final, "operation_id": op_id_final}))
                    elif final_st.status in (IncidentStatus.ESCALATED, IncidentStatus.NOT_RECOVERED):
                        final_audit.append(("incident.escalated", {"proposal_id": prop_id_final, "operation_id": op_id_final, "status": final_st.status.value}))
                    self._persist_incident(final_st, audit_events=final_audit or None)
                status_str, phase_str = _map_status_and_phase(final_st.status)
                if final_st.verification_result:
                    ev_name = (
                        "verification.completed"
                        if final_st.verification_result.verdict == VerificationVerdict.RECOVERED
                        else "verification.failed"
                    )
                    self._emit(
                        ev_name,
                        {
                            "incident_id": final_st.incident_id,
                            "verdict": final_st.verification_result.verdict.value,
                            "post_fix_value": final_st.verification_result.post_fix_value,
                            "threshold": final_st.verification_result.threshold,
                        },
                    )
                    self._record_timeline(
                        final_st.incident_id,
                        ev_name,
                        event_id=f"{final_st.incident_id}:{ev_name}:{op_id_final or prop_id_final or 'stdio'}",
                        proposal_id=prop_id_final,
                        operation_id=op_id_final,
                        outcome=final_st.verification_result.verdict.value,
                    )
                if final_st.status == IncidentStatus.CLOSED:
                    self._record_timeline(
                        final_st.incident_id,
                        "incident.resolved",
                        event_id=f"{final_st.incident_id}:incident.resolved:{op_id_final or prop_id_final or 'stdio'}",
                        proposal_id=prop_id_final,
                        operation_id=op_id_final,
                        outcome="resolved",
                    )
                elif final_st.status in (IncidentStatus.ESCALATED, IncidentStatus.NOT_RECOVERED):
                    self._record_timeline(
                        final_st.incident_id,
                        "incident.escalated",
                        event_id=f"{final_st.incident_id}:incident.escalated:{op_id_final or prop_id_final or 'stdio'}",
                        proposal_id=prop_id_final,
                        operation_id=op_id_final,
                        outcome=final_st.status.value,
                    )
                self._emit(
                    "incident.updated",
                    {
                        "incident_id": final_st.incident_id,
                        "status": status_str,
                        "phase": phase_str,
                        "raw_status": final_st.status.value,
                    },
                )
            except Exception as exc:
                self._escalate_worker_exception(incident_id, exc)
            finally:
                ready_ev.set()
                done_ev.set()

        def worker_trueforge():
            try:
                adapter = TrueForgeAdapter(metrics=self.metrics)
                st = IncidentState(
                    incident_id=incident_id,
                    alert=alert,
                    severity=alert.severity,
                    status=IncidentStatus.PARALLEL_INVESTIGATION,
                )
                with self._lock:
                    self.sessions[incident_id] = st
                    self._update_timestamp(incident_id)

                alert_dict = {
                    "incident_id": alert.incident_id,
                    "template_incident_id": base_incident_id,
                    "scenario": scenario,
                    "alert_name": alert.alert_name,
                    "service": alert.service,
                    "severity": alert.severity,
                    "triggered_at": alert.triggered_at,
                    "metric": alert.metric,
                    "value": alert.value,
                    "threshold": alert.threshold,
                    "description": alert.description,
                }
                if metrics_timeout:
                    alert_dict["inject_metrics_timeout"] = True
                    alert_dict["failure_drill"] = (
                        "FAILURE DRILL: Simulate query_metrics(inject_timeout=True). Fall back to logs+deploys "
                        "only and call rank_root_causes(..., metrics_available=False) to lower stated confidence by 15%."
                    )
                try:
                    paused = adapter.start_incident_turn(alert_dict)
                finally:
                    self._reconcile_trueforge_turn_budget(tf_res_id, incident_id, tf_est_cost, tf_model)

                def _escalate_invalid_paused(reason_msg: str, outcome_label: str, audit_details: Dict[str, Any]) -> None:
                    try:
                        adapter.submit_tool_approval(
                            paused.session_id,
                            paused.turn_id,
                            paused.tool_call_id,
                            paused.thread_id,
                            allow=False,
                            reason=reason_msg,
                        )
                    except Exception:
                        pass
                    with self._lock:
                        st.status = IncidentStatus.ESCALATED
                        st.escalation_reason = reason_msg
                        st.errors.append(reason_msg)
                        st.report_text = write_escalation_summary(st, reason_msg)
                        self.sessions[st.incident_id] = st
                        self._update_timestamp(st.incident_id)
                        self._persist_incident(
                            st,
                            audit_events=[("incident.escalated", audit_details)],
                        )
                    self._record_timeline(
                        st.incident_id,
                        "incident.escalated",
                        outcome=outcome_label,
                        details={"reason": reason_msg},
                    )
                    self._emit(
                        "incident.updated",
                        {"incident_id": st.incident_id, "status": "escalated", "raw_status": st.status.value},
                    )
                    log_event(
                        _gw_logger,
                        logging.WARNING,
                        "incident.escalated",
                        incident_id=st.incident_id,
                        outcome=outcome_label,
                        error=reason_msg,
                    )

                raw_paused_inc = (paused.incident_id or "").strip()
                if raw_paused_inc and raw_paused_inc != st.incident_id:
                    _escalate_invalid_paused(
                        f"TrueForge incident binding mismatch: expected '{st.incident_id}', received '{raw_paused_inc}'.",
                        "binding_mismatch",
                        {"reason": "incident_binding_mismatch", "expected": st.incident_id, "received": raw_paused_inc},
                    )
                    return

                paused.incident_id = st.incident_id
                raw_prop_id = (paused.proposal_id or "").strip()
                prop_err: Optional[str] = None
                if not raw_prop_id or not _SAFE_PROPOSAL_ID_RE.fullmatch(raw_prop_id):
                    prop_err = f"TrueForge returned missing or malformed proposal_id '{raw_prop_id}'."
                elif st.incident_id not in raw_prop_id:
                    prop_err = (
                        f"TrueForge proposal_id '{raw_prop_id}' is not scoped to active incident '{st.incident_id}'."
                    )
                elif self._is_proposal_id_in_use(raw_prop_id):
                    prop_err = f"TrueForge reused already-seen proposal_id '{raw_prop_id}'."

                if prop_err is not None:
                    _escalate_invalid_paused(
                        prop_err,
                        "invalid_proposal_id",
                        {"reason": "invalid_proposal_id", "proposal_id": raw_prop_id},
                    )
                    return

                _p_env = getattr(paused, "environment", "") or ""
                _p_key = getattr(paused, "config_key", "") or ""
                _p_exp = getattr(paused, "expected_current_value", None)
                _p_prop = getattr(paused, "proposed_value", None)
                _p_rb = getattr(paused, "rollback_params", None) or {}
                _p_hash = getattr(paused, "action_payload_hash", "") or ""
                if not _p_hash and any([_p_env, _p_key, _p_exp is not None, _p_prop is not None, _p_rb]):
                    _p_hash = compute_action_payload_hash(
                        build_canonical_action_payload(
                            action=paused.action,
                            target=paused.target,
                            change_id=paused.change_id,
                            environment=_p_env,
                            config_key=_p_key,
                            expected_current_value=_p_exp,
                            proposed_value=_p_prop,
                            rollback_params=_p_rb,
                        )
                    )
                proposal = RemediationProposal(
                    action_id=raw_prop_id,
                    action=paused.action,
                    target=paused.target,
                    change_id=paused.change_id,
                    description=paused.reason,
                    reason=paused.reason,
                    risk="medium",
                    requires_approval=True,
                    environment=_p_env,
                    config_key=_p_key,
                    expected_current_value=_p_exp,
                    proposed_value=_p_prop,
                    rollback_params=dict(_p_rb) if _p_rb else {},
                    action_payload_hash=_p_hash,
                )
                _populate_state_from_trueforge_artifacts(st, proposal, getattr(paused, "investigation_artifacts", {}))
                apr_id = f"APR-{st.incident_id}-{proposal.action_id}"
                with self._lock:
                    st.status = IncidentStatus.AWAITING_HUMAN_APPROVAL
                    st.proposed_remediation = proposal
                    self.sessions[st.incident_id] = st
                    self._update_timestamp(st.incident_id)
                    gate["mode"] = "trueforge"
                    gate["paused"] = paused
                    self.approvals[apr_id] = {
                        "approval_id": apr_id,
                        "incident_id": st.incident_id,
                        "proposal_id": proposal.action_id,
                        "action": proposal.action,
                        "target": proposal.target,
                        "change_id": proposal.change_id,
                        "risk": proposal.risk,
                        "blast_radius": [proposal.target] + ([proposal.blast_radius] if proposal.blast_radius else []),
                        "status": "pending",
                        "execution_mode": "trueforge",
                        "trueforge_session_id": paused.session_id,
                        "trueforge_turn_id": paused.turn_id,
                        "trueforge_tool_call_id": paused.tool_call_id,
                        "trueforge_thread_id": paused.thread_id,
                        "executed_tools": paused.executed_tools,
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    }
                    self._persist_incident_and_approval(
                        st,
                        self.approvals[apr_id],
                        audit_events=[
                            (
                                "approval.requested",
                                {"approval_id": apr_id, "proposal_id": proposal.action_id, "action": proposal.action, "target": proposal.target, "mode": "trueforge"},
                            )
                        ],
                    )

                self._record_timeline(
                    st.incident_id,
                    "evidence.collection.completed",
                    event_id=f"{st.incident_id}:evidence.collection.completed:{proposal.action_id}",
                    proposal_id=proposal.action_id,
                    outcome="completed",
                    details={"count": len(paused.executed_tools), "execution_mode": "trueforge"},
                )
                self._record_timeline(
                    st.incident_id,
                    "analysis.completed",
                    event_id=f"{st.incident_id}:analysis.completed:{proposal.action_id}",
                    proposal_id=proposal.action_id,
                    outcome="completed",
                    details={"execution_mode": "trueforge"},
                )
                self._emit(
                    "remediation.proposed",
                    {
                        "incident_id": st.incident_id,
                        "proposal_id": proposal.action_id,
                        "action": proposal.action,
                        "target": proposal.target,
                        "execution_mode": "trueforge",
                    },
                )
                self._record_timeline(
                    st.incident_id,
                    "remediation.proposed",
                    event_id=f"{st.incident_id}:remediation.proposed:{proposal.action_id}",
                    proposal_id=proposal.action_id,
                    outcome="proposed",
                    details={"action": proposal.action, "target": proposal.target, "execution_mode": "trueforge"},
                )
                self._emit(
                    "approval.requested",
                    {
                        "approval_id": apr_id,
                        "incident_id": st.incident_id,
                        "proposal_id": proposal.action_id,
                        "action": proposal.action,
                        "target": proposal.target,
                        "status": "pending",
                        "execution_mode": "trueforge",
                    },
                )
                self._record_timeline(
                    st.incident_id,
                    "approval.requested",
                    event_id=f"{st.incident_id}:approval.requested:{apr_id}",
                    approval_id=apr_id,
                    proposal_id=proposal.action_id,
                    outcome="pending",
                    details={"action": proposal.action, "target": proposal.target, "execution_mode": "trueforge"},
                )
                ready_ev.set()

                if not dec_ev.wait(timeout=self.pending_approval_ttl_seconds):
                    adapter.submit_tool_approval(
                        paused.session_id, paused.turn_id, paused.tool_call_id, paused.thread_id,
                        allow=False, reason="Gateway approval timed out",
                    )
                    with self._lock:
                        st.status = IncidentStatus.ESCALATED
                        self._update_timestamp(st.incident_id)
                        self._persist_incident(
                            st,
                            audit_events=[("incident.escalated", {"approval_id": apr_id, "proposal_id": proposal.action_id, "reason": "approval_timeout"})],
                        )
                    self._record_timeline(
                        st.incident_id,
                        "incident.escalated",
                        event_id=f"{st.incident_id}:incident.escalated:timeout:{apr_id}",
                        approval_id=apr_id,
                        proposal_id=proposal.action_id,
                        outcome="timeout",
                    )
                    return

                with self._lock:
                    res = gate["decision"] or (ApprovalDecision.REJECTED, "Operator", "No decision", None)
                    dec_ev.clear()
                enum_dec, dec_approver, dec_reason, _ = res
                self._execute_trueforge_decision(
                    adapter=adapter,
                    st=st,
                    proposal=proposal,
                    paused=paused,
                    apr_id=apr_id,
                    enum_dec=enum_dec,
                    dec_approver=dec_approver,
                    dec_reason=dec_reason or "",
                )
            except Exception as exc:
                self._escalate_worker_exception(incident_id, exc)
            finally:
                ready_ev.set()
                done_ev.set()

        tf_res_id: Optional[str] = None
        tf_est_cost: float = 0.0
        tf_model: str = ""
        exec_mode = get_execution_mode()
        if exec_mode == "trueforge":
            try:
                tf_res_id, tf_est_cost, tf_model = self._reserve_trueforge_turn_budget(
                    incident_id,
                    reasoning_round=1,
                )
            except BudgetExhaustedError as exc:
                self._rollback_unstarted_reservation(incident_id, prev_active_id, exc)
                raise HTTPException(status_code=429, detail=str(exc)) from exc

        try:
            target_fn = worker_trueforge if exec_mode == "trueforge" else worker
            t = threading.Thread(
                target=run_with_current_context(target_fn),
                daemon=True,
                name=f"GatewayOrch-{exec_mode}-{incident_id}",
            )
            gate["worker"] = t
            t.start()
        except Exception as exc:
            if tf_res_id:
                self._reconcile_trueforge_turn_budget(tf_res_id, incident_id, 0.0, tf_model)
            self._rollback_unstarted_reservation(incident_id, prev_active_id, exc)
            raise HTTPException(status_code=503, detail=f"Failed starting incident worker: {exc}") from exc
        stdio_ready_timeout_s = _parse_pos_float_env("AEGIS_STDIO_READY_TIMEOUT_S", 25.0)
        wait_timeout_s = 30.0 if exec_mode == "trueforge" else stdio_ready_timeout_s
        if not ready_ev.wait(timeout=wait_timeout_s):
            worker_alive = t.is_alive()
            log_event(
                _gw_logger,
                logging.WARNING,
                "worker.readiness_timeout" if worker_alive else "worker.startup_failed",
                incident_id=incident_id,
                execution_mode=exec_mode,
                timeout_s=wait_timeout_s,
                worker_alive=worker_alive,
            )
        return self.get_incident_detail(incident_id)

    def run_readonly_trueforge_investigation(
        self,
        scenario: str = "bad_deploy",
        model_name: str = "google-gemini/gemini-3-6-flash",
    ) -> Dict[str, Any]:
        """Execute an isolated read-only TrueForge investigation turn with zero approvals or remediation."""
        inc_dir = _resolve_scenario_dir(scenario)
        scenario = inc_dir.name
        template_alert = load_alert_from_file(inc_dir / "alert.json")
        base_incident_id = template_alert.incident_id
        now = datetime.now(timezone.utc).isoformat()

        incident_id, alert, _st_init, prev_active_id = self._reserve_incident_run(
            template_alert,
            scenario,
            now,
            gate=None,
            use_cryptographic_secrets=True,
        )

        try:
            self._emit(
                "incident.created",
                {
                    "incident_id": incident_id,
                    "scenario": scenario,
                    "source": "readonly_spike",
                    "service": alert.service,
                    "severity": _map_severity(alert.severity),
                    "status": "investigating",
                },
            )
            log_event(_gw_logger, logging.INFO, "incident.created", incident_id=incident_id, outcome="created", scenario=scenario)
            self._record_timeline(incident_id, "incident.created", outcome="created", details={"scenario": scenario, "mode": "trueforge_readonly"})
            log_event(_gw_logger, logging.INFO, "investigation.started", incident_id=incident_id, outcome="started", execution_mode="trueforge_readonly")
            self._record_timeline(incident_id, "investigation.started", outcome="started", details={"execution_mode": "trueforge_readonly"})
        except Exception as exc:
            self._rollback_unstarted_reservation(incident_id, prev_active_id, exc)
            raise HTTPException(status_code=503, detail=f"Failed initializing read-only investigation run: {exc}") from exc

        st = IncidentState(
            incident_id=incident_id,
            alert=alert,
            severity=alert.severity,
            status=IncidentStatus.PARALLEL_INVESTIGATION,
        )
        with self._lock:
            self.sessions[incident_id] = st
            self._update_timestamp(incident_id)

        def _escalate_readonly(reason_msg: str) -> Dict[str, Any]:
            bounded_reason = sanitize_log_text(reason_msg, max_len=1024)
            with self._lock:
                st.status = IncidentStatus.ESCALATED
                st.proposed_remediation = None
                st.escalation_reason = bounded_reason
                if bounded_reason not in st.errors:
                    st.errors.append(bounded_reason)
                st.report_text = sanitize_log_text(
                    write_escalation_summary(st, bounded_reason),
                    max_len=_MAX_REPORT_CHARS,
                )
                self.sessions[incident_id] = st
                self._update_timestamp(incident_id)
                try:
                    self._persist_incident(
                        st,
                        audit_events=[
                            (
                                "incident.escalated",
                                {"mode": "trueforge_readonly", "reason": bounded_reason},
                            )
                        ],
                    )
                except Exception as persist_exc:
                    log_event(
                        _gw_logger,
                        logging.ERROR,
                        "readonly_spike.escalation_persist_failed",
                        incident_id=incident_id,
                        outcome="error",
                        error=str(persist_exc),
                    )
            try:
                self._record_timeline(
                    incident_id,
                    "incident.escalated",
                    outcome="error",
                    details={"mode": "trueforge_readonly", "reason": bounded_reason},
                )
            except Exception:
                pass
            self._emit(
                "incident.updated",
                {
                    "incident_id": incident_id,
                    "status": "escalated",
                    "raw_status": st.status.value,
                    "mode": "trueforge_readonly",
                    "error": bounded_reason,
                },
            )
            log_event(
                _gw_logger,
                logging.ERROR,
                "incident.escalated",
                incident_id=incident_id,
                outcome="error",
                error=bounded_reason,
            )
            return self.get_incident_detail(incident_id)

        ro_res_id: Optional[str] = None
        ro_est_cost: float = 0.0
        ro_model: str = ""
        try:
            ro_res_id, ro_est_cost, ro_model = self._reserve_trueforge_turn_budget(incident_id, reasoning_round=1)
        except BudgetExhaustedError as exc:
            self._rollback_unstarted_reservation(incident_id, prev_active_id, exc)
            raise HTTPException(status_code=429, detail=str(exc)) from exc

        try:
            adapter = TrueForgeAdapter(metrics=self.metrics)
            alert_dict = {
                "incident_id": alert.incident_id,
                "template_incident_id": base_incident_id,
                "scenario": scenario,
                "alert_name": alert.alert_name,
                "service": alert.service,
                "severity": alert.severity,
                "triggered_at": alert.triggered_at,
                "metric": alert.metric,
                "value": alert.value,
                "threshold": alert.threshold,
                "description": alert.description,
            }
            try:
                tf_res = adapter.run_readonly_investigation_turn(alert_dict, model_name=model_name)
            finally:
                self._reconcile_trueforge_turn_budget(ro_res_id, incident_id, ro_est_cost, ro_model)
            if tf_res.incident_id != incident_id:
                raise TrueForgeAdapterError(
                    f"Read-only investigation incident mismatch: expected '{incident_id}', got '{tf_res.incident_id}'."
                )

            raw_bytes = len(json.dumps(tf_res.artifacts).encode("utf-8"))
            if raw_bytes > _MAX_INVESTIGATION_JSON_BYTES:
                raise TrueForgeAdapterError(
                    f"Investigation artifacts exceed size limit ({raw_bytes} > {_MAX_INVESTIGATION_JSON_BYTES} bytes)."
                )

            _populate_state_from_trueforge_artifacts(st, None, tf_res.artifacts)
            has_structured = bool(
                st.all_evidence
                or st.root_cause_hypotheses
                or (st.logs_findings and st.logs_findings.success)
                or (st.metrics_findings and st.metrics_findings.success)
                or (st.deployment_findings and st.deployment_findings.success)
            )
            if not has_structured:
                raise TrueForgeAdapterError(
                    "Read-only investigation artifacts failed to populate structured Gateway findings."
                )

            with self._lock:
                st.proposed_remediation = None
                st.status = IncidentStatus.ROOT_CAUSE_ANALYSIS
                inv_json, _sel_json, _conf_val = _serialize_investigation_state(st)
                if not inv_json or len(inv_json.encode("utf-8")) > _MAX_INVESTIGATION_JSON_BYTES:
                    raise TrueForgeAdapterError("Serialized investigation state missing or exceeds size limit.")
                base_report = write_report_from_state(st)
                if tf_res.assistant_summary:
                    combined_report = f"{base_report}\n\n── TRUEFORGE DIAGNOSTIC SUMMARY ──────────────────────────────────\n{tf_res.assistant_summary}"
                else:
                    combined_report = base_report
                st.report_text = sanitize_log_text(combined_report, max_len=_MAX_REPORT_CHARS)
                self.sessions[incident_id] = st
                self._update_timestamp(incident_id)
                self._persist_incident(
                    st,
                    audit_events=[
                        (
                            "investigation.completed",
                            {
                                "mode": "trueforge_readonly",
                                "model": model_name,
                                "evidence_tools": tf_res.evidence_tools_succeeded,
                                "intel_tools": tf_res.intel_tools_succeeded,
                            },
                        )
                    ],
                )

            self._record_timeline(
                incident_id,
                "investigation.completed",
                outcome="completed",
                details={
                    "mode": "trueforge_readonly",
                    "evidence_tools": tf_res.evidence_tools_succeeded,
                    "intel_tools": tf_res.intel_tools_succeeded,
                    "identity_limitations": tf_res.identity_limitations,
                },
            )
            self._emit(
                "incident.updated",
                {
                    "incident_id": incident_id,
                    "status": "diagnosing",
                    "raw_status": st.status.value,
                    "mode": "trueforge_readonly",
                },
            )
            log_event(
                _gw_logger,
                logging.INFO,
                "investigation.completed",
                incident_id=incident_id,
                outcome="completed",
                execution_mode="trueforge_readonly",
            )
            return self.get_incident_detail(incident_id)
        except Exception as exc:
            return _escalate_readonly(str(exc))

    def _execute_trueforge_decision(
        self,
        adapter: TrueForgeAdapter,
        st: IncidentState,
        proposal: RemediationProposal,
        paused: TrueForgePausedProposal,
        apr_id: str,
        enum_dec: ApprovalDecision,
        dec_approver: str,
        dec_reason: str,
    ) -> None:
        alert = st.alert
        if enum_dec != ApprovalDecision.APPROVED:
            try:
                adapter.submit_tool_approval(
                    paused.session_id, paused.turn_id, paused.tool_call_id, paused.thread_id,
                    allow=False, reason=f"Rejected by {dec_approver}: {dec_reason}",
                )
            except Exception:
                pass
            with self._lock:
                st.approval_status = HumanApprovalRecord(
                    decision=ApprovalDecision.REJECTED,
                    approver=dec_approver,
                    decision_reason=dec_reason or "",
                    incident_id=st.incident_id,
                    original_action_id=proposal.action_id,
                    approval_id=apr_id,
                )
                st.status = IncidentStatus.ESCALATED
                rej_reason = (dec_reason or "").strip() or f"Rejected by {dec_approver}"
                st.escalation_reason = rej_reason
                st.add_timeline_event(f"Approval rejected by {dec_approver}: {rej_reason}")
                st.report_text = sanitize_log_text(
                    write_escalation_summary(st, f"Approval rejected by {dec_approver}: {rej_reason}"),
                    max_len=_MAX_REPORT_CHARS,
                )
                self._update_timestamp(st.incident_id)
                self._persist_incident(
                    st,
                    audit_events=[("incident.escalated", {"approval_id": apr_id, "proposal_id": proposal.action_id, "reason": "rejected"})],
                )
            self._record_timeline(
                st.incident_id,
                "incident.escalated",
                event_id=f"{st.incident_id}:incident.escalated:{apr_id}",
                approval_id=apr_id,
                proposal_id=proposal.action_id,
                outcome="rejected",
            )
            self._emit("incident.updated", {"incident_id": st.incident_id, "status": "escalated", "raw_status": st.status.value})
            return

        raw_paused_inc = (paused.incident_id or "").strip()
        if raw_paused_inc and raw_paused_inc != st.incident_id:
            with self._lock:
                st.status = IncidentStatus.ESCALATED
                st.escalation_reason = f"Incident binding mismatch at approval execution ('{raw_paused_inc}' != '{st.incident_id}')."
                self._update_timestamp(st.incident_id)
                self._persist_incident(st, audit_events=[("incident.escalated", {"reason": "incident_binding_mismatch"})])
            return
        paused.incident_id = st.incident_id

        hmac_tok = issue_approval_token(
            incident_id=st.incident_id,
            proposal_id=proposal.action_id,
            action=proposal.action,
            target_service=proposal.target,
            change_id=proposal.change_id,
            approver=dec_approver,
            approval_id=apr_id,
            action_payload_hash=getattr(proposal, "action_payload_hash", "") or "",
        )
        try:
            exec_res = adapter.execute_approved_fix_via_mcp(paused, hmac_tok)
        except TrueForgeAdapterError as exc:
            try:
                adapter.submit_tool_approval(
                    paused.session_id, paused.turn_id, paused.tool_call_id, paused.thread_id,
                    allow=False, reason=f"Actions MCP outcome ambiguous/failed: {exc}",
                )
            except Exception:
                pass
            with self._lock:
                st.approval_status = HumanApprovalRecord(
                    decision=ApprovalDecision.APPROVED,
                    approver=dec_approver,
                    decision_reason=dec_reason or "",
                    incident_id=st.incident_id,
                    original_action_id=proposal.action_id,
                    approved_action=proposal.action,
                    approved_target=proposal.target,
                    approved_change_id=proposal.change_id,
                    used=False,
                    approval_id=apr_id,
                )
                st.execution_result = RemediationExecutionRecord(
                    operation_id="",
                    action=proposal.action,
                    target=proposal.target,
                    change_id=proposal.change_id,
                    status="ambiguous_or_failed",
                    executed_at=datetime.now(timezone.utc).isoformat(),
                    details={
                        "approval_id": apr_id,
                        "proposal_id": proposal.action_id,
                        "reconciliation_required": True,
                    },
                    error=(
                        f"Remediation outcome unverified (reconcile against Actions MCP "
                        f"applied_fixes.jsonl and consumed_approvals.db before any retry): {exc}"
                    ),
                )
                st.status = IncidentStatus.ESCALATED
                self.reconciliation_required[st.incident_id] = True
                err_reason = (st.execution_result.error if st.execution_result else None) or str(exc)
                st.escalation_reason = err_reason
                if not st.report_text:
                    st.report_text = write_escalation_summary(st, err_reason)
                self._update_timestamp(st.incident_id)
                self._persist_incident(
                    st,
                    audit_events=[("incident.escalated", {"approval_id": apr_id, "proposal_id": proposal.action_id, "reason": "actions_mcp_ambiguous_or_failed"})],
                )
            self._record_timeline(
                st.incident_id,
                "incident.escalated",
                event_id=f"{st.incident_id}:incident.escalated:mcp:{apr_id}",
                approval_id=apr_id,
                proposal_id=proposal.action_id,
                outcome="ambiguous_or_failed",
            )
            self._emit(
                "incident.updated",
                {
                    "incident_id": st.incident_id,
                    "status": "escalated",
                    "raw_status": st.status.value,
                    "reconciliation_required": True,
                    "approval_id": apr_id,
                    "proposal_id": proposal.action_id,
                },
            )
            return

        if exec_res.get("status") != "simulated_applied":
            try:
                adapter.submit_tool_approval(
                    paused.session_id, paused.turn_id, paused.tool_call_id, paused.thread_id,
                    allow=False, reason=f"Actions MCP rejected: {exec_res.get('reason', 'unknown')}",
                )
            except Exception:
                pass
            op_id_partial = str(exec_res.get("operation_id") or "")
            needs_recon = bool(exec_res.get("reconciliation_required") or op_id_partial)
            with self._lock:
                st.execution_result = RemediationExecutionRecord(
                    operation_id=op_id_partial,
                    action=proposal.action,
                    target=proposal.target,
                    change_id=proposal.change_id,
                    status="rejected",
                    executed_at=datetime.now(timezone.utc).isoformat(),
                    details={
                        "approval_id": apr_id,
                        "proposal_id": proposal.action_id,
                        "state_transition_failed": bool(exec_res.get("state_transition_failed")),
                    },
                    error=str(exec_res.get("reason", "Actions MCP rejected")),
                )
                if needs_recon:
                    self.reconciliation_required[st.incident_id] = True
                st.status = IncidentStatus.ESCALATED
                self._update_timestamp(st.incident_id)
                self._persist_incident(
                    st,
                    audit_events=[("incident.escalated", {"approval_id": apr_id, "proposal_id": proposal.action_id, "reason": "rejected"})],
                )
            self._record_timeline(
                st.incident_id,
                "incident.escalated",
                event_id=f"{st.incident_id}:incident.escalated:{apr_id}",
                approval_id=apr_id,
                proposal_id=proposal.action_id,
                outcome="rejected",
            )
            self._emit("incident.updated", {"incident_id": st.incident_id, "status": "escalated", "raw_status": st.status.value})
            return

        op_id = str(exec_res.get("operation_id", ""))
        with self._lock:
            st.approval_status = HumanApprovalRecord(
                decision=ApprovalDecision.APPROVED,
                approver=dec_approver,
                decision_reason=dec_reason or "",
                incident_id=st.incident_id,
                original_action_id=proposal.action_id,
                approved_action=proposal.action,
                approved_target=proposal.target,
                approved_change_id=proposal.change_id,
                used=True,
                approval_id=apr_id,
            )
            st.execution_result = RemediationExecutionRecord(
                operation_id=op_id,
                action=proposal.action,
                target=proposal.target,
                change_id=proposal.change_id,
                status="simulated_applied",
                executed_at=str(exec_res.get("host_clock_recorded_at", "")),
                details={"approval_id": apr_id, "proposal_id": proposal.action_id},
            )
            self.reconciliation_required[st.incident_id] = True
            self._update_timestamp(st.incident_id)
            self._persist_incident(
                st,
                audit_events=[
                    (
                        "remediation.executed",
                        {"approval_id": apr_id, "proposal_id": proposal.action_id, "operation_id": op_id, "status": "simulated_applied"},
                    )
                ],
            )

        try:
            adapter.submit_tool_approval(
                paused.session_id, paused.turn_id, paused.tool_call_id, paused.thread_id,
                allow=False, reason=f"Executed via Gateway-authorized Actions MCP operation_id={op_id}",
            )
        except TrueForgeAdapterError as exc:
            with self._lock:
                st.verification_result = VerificationResult(
                    verdict=VerificationVerdict.VERIFICATION_FAILED,
                    metric_checked=alert.metric,
                    post_fix_value=0.0,
                    threshold=alert.threshold,
                    details=f"Remediation applied (operation_id={op_id}) but TrueForge pause closure failed: {exc}",
                    timestamp=datetime.now(timezone.utc).isoformat(),
                )
                st.status = IncidentStatus.ESCALATED
                self.reconciliation_required[st.incident_id] = True
                if not st.report_text:
                    st.report_text = write_escalation_summary(st, st.verification_result.details)
                self._update_timestamp(st.incident_id)
                self._persist_incident(
                    st,
                    audit_events=[
                        ("verification.result", {"operation_id": op_id, "verdict": "verification_failed", "reason": "pause_closure_failed"}),
                        ("incident.escalated", {"approval_id": apr_id, "proposal_id": proposal.action_id, "operation_id": op_id, "reason": "pause_closure_failed"}),
                    ],
                )
            self._emit(
                "verification.failed",
                {"incident_id": st.incident_id, "operation_id": op_id, "reconciliation_required": True},
            )
            self._record_timeline(
                st.incident_id,
                "verification.failed",
                event_id=f"{st.incident_id}:verification.failed:{op_id}",
                approval_id=apr_id,
                proposal_id=proposal.action_id,
                operation_id=op_id,
                outcome="verification_failed",
            )
            self._emit("incident.updated", {"incident_id": st.incident_id, "status": "escalated", "raw_status": st.status.value})
            self._record_timeline(
                st.incident_id,
                "incident.escalated",
                event_id=f"{st.incident_id}:incident.escalated:{op_id}",
                approval_id=apr_id,
                proposal_id=proposal.action_id,
                operation_id=op_id,
                outcome="escalated",
            )
            return

        try:
            vf_res_id, vf_est_cost, vf_model = self._reserve_trueforge_turn_budget(st.incident_id, reasoning_round=2)
        except BudgetExhaustedError as exc:
            v_res = TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_ERROR,
                turn_id="budget-exhausted",
                turn_status="error",
                error=str(exc),
            )
        else:
            try:
                v_res = adapter.run_verification_followup_turn(paused.session_id, st.incident_id, op_id)
            finally:
                self._reconcile_trueforge_turn_budget(vf_res_id, st.incident_id, vf_est_cost, vf_model)
        self._apply_verification_result(
            st,
            v_res,
            op_id,
            apr_id,
            proposal.action_id,
            session_id=paused.session_id,
            adapter=adapter,
        )

    def _apply_verification_result(
        self,
        st: IncidentState,
        v_res: TrueForgeVerificationResult,
        op_id: str,
        apr_id: str,
        proposal_id: str,
        *,
        session_id: Optional[str] = None,
        adapter: Optional[TrueForgeAdapter] = None,
    ) -> None:
        alert = st.alert
        now_iso = datetime.now(timezone.utc).isoformat()
        if v_res.outcome == VerificationOutcome.VERIFIED_RECOVERED:
            with self._lock:
                st.verification_result = VerificationResult(
                    verdict=VerificationVerdict.RECOVERED,
                    metric_checked=v_res.metric_checked or alert.metric,
                    post_fix_value=v_res.post_fix_value if v_res.post_fix_value is not None else alert.threshold,
                    threshold=v_res.threshold if v_res.threshold is not None else alert.threshold,
                    details=v_res.reasoning or f"Verified via TrueForge turn {v_res.turn_id}",
                    timestamp=now_iso,
                )
                st.status = IncidentStatus.CLOSED
                self.reconciliation_required[st.incident_id] = False
                if not st.report_text:
                    st.report_text = write_report_from_state(st)
                self._update_timestamp(st.incident_id)
                self._persist_incident(
                    st,
                    audit_events=[
                        ("verification.result", {"operation_id": op_id, "verdict": "recovered", "outcome": v_res.outcome.value}),
                        ("incident.resolved", {"approval_id": apr_id, "proposal_id": proposal_id, "operation_id": op_id}),
                    ],
                )
            if os.environ.get("MEMORY_STORE_PATH", "").strip() or (
                "pytest" not in sys.modules and "unittest" not in sys.modules
            ):
                try:
                    scenario_key = (self.scenario_by_incident.get(st.incident_id) or st.alert.alert_name).replace("_repeat", "")
                    active_hyps = [h for h in (st.root_cause_hypotheses or []) if not h.eliminated]
                    top_label = (
                        st.selected_root_cause.label
                        if st.selected_root_cause and st.selected_root_cause.label
                        else (
                            active_hyps[0].label
                            if active_hyps and active_hyps[0].label
                            else (
                                st.proposed_remediation.description
                                if st.proposed_remediation and st.proposed_remediation.description
                                else (st.alert.description or st.alert.alert_name)
                            )
                        )
                    )
                    fix_act = st.execution_result.action if st.execution_result else (st.proposed_remediation.action if st.proposed_remediation else "")
                    note = st.approval_status.decision_reason if st.approval_status else ""
                    if fix_act:
                        recorded_verified = False
                        if op_id:
                            import incident_intel_server

                            rec_res = incident_intel_server.record_incident_resolution(
                                incident_id=st.incident_id,
                                service=alert.service,
                                top_cause=top_label,
                                fix_applied=fix_act,
                                approver_edit=note or "",
                                operation_id=op_id,
                                proposal_id=proposal_id,
                                execution_id=op_id,
                            )
                            recorded_verified = bool(rec_res.get("saved"))
                        if not recorded_verified:
                            MemoryStore().save({
                                "signature": f"{scenario_key} {alert.service} {alert.metric}",
                                "incident_id": st.incident_id,
                                "top_cause": top_label,
                                "fix_applied": fix_act,
                                "approver_edit": note or "",
                                "outcome": "unverified",
                                "verified": False,
                                "service": alert.service,
                            })
                except Exception:
                    pass
            self._emit(
                "verification.completed",
                {
                    "incident_id": st.incident_id,
                    "verdict": "recovered",
                    "operation_id": op_id,
                    "trueforge_turn_id": v_res.turn_id,
                },
            )
            log_event(_gw_logger, logging.INFO, "verification.completed", incident_id=st.incident_id, approval_id=apr_id, proposal_id=proposal_id, operation_id=op_id, outcome="recovered")
            self._record_timeline(st.incident_id, "verification.completed", event_id=f"{st.incident_id}:verification.completed:{op_id}", approval_id=apr_id, proposal_id=proposal_id, operation_id=op_id, outcome="recovered")
            self._emit("incident.updated", {"incident_id": st.incident_id, "status": "resolved", "raw_status": st.status.value})
            log_event(_gw_logger, logging.INFO, "incident.resolved", incident_id=st.incident_id, approval_id=apr_id, proposal_id=proposal_id, operation_id=op_id, outcome="resolved")
            self._record_timeline(st.incident_id, "incident.resolved", event_id=f"{st.incident_id}:incident.resolved:{op_id}", approval_id=apr_id, proposal_id=proposal_id, operation_id=op_id, outcome="resolved")
        elif v_res.outcome == VerificationOutcome.VERIFIED_FAILED:
            verdict_enum = (
                VerificationVerdict.PARTIALLY_RECOVERED
                if v_res.verdict == "partially_recovered"
                else VerificationVerdict.STILL_FAILING
            )
            with self._lock:
                st.verification_result = VerificationResult(
                    verdict=verdict_enum,
                    metric_checked=v_res.metric_checked or alert.metric,
                    post_fix_value=v_res.post_fix_value if v_res.post_fix_value is not None else alert.value,
                    threshold=v_res.threshold if v_res.threshold is not None else alert.threshold,
                    details=v_res.reasoning or f"Verification reported {verdict_enum.value} (operation_id={op_id})",
                    timestamp=now_iso,
                )
                st.status = IncidentStatus.NOT_RECOVERED
                self.reconciliation_required[st.incident_id] = False
                if not st.report_text:
                    st.report_text = write_escalation_summary(st, st.verification_result.details)
                self._update_timestamp(st.incident_id)
                self._persist_incident(
                    st,
                    audit_events=[
                        ("verification.result", {"operation_id": op_id, "verdict": verdict_enum.value, "outcome": v_res.outcome.value}),
                        ("incident.escalated", {"approval_id": apr_id, "proposal_id": proposal_id, "operation_id": op_id, "reason": verdict_enum.value}),
                    ],
                )
            self.metrics.record_verification_failure(verdict_enum.value)
            gate_ref = self._approval_gates.get(st.incident_id)
            want_replan = bool(
                (gate_ref and gate_ref.get("auto_replan"))
                or os.environ.get("AEGIS_TRUEFORGE_AUTO_REPLAN", "").strip() == "1"
            )
            if want_replan and st.retry_count < st.max_retries and session_id:
                try:
                    self._trigger_trueforge_replan(
                        st=st,
                        session_id=session_id,
                        failed_proposal_id=proposal_id,
                        failed_action=st.proposed_remediation.action if st.proposed_remediation else "",
                        verification_details=st.verification_result.details if st.verification_result else "",
                        adapter=adapter,
                    )
                    return
                except Exception as replan_exc:
                    log_event(
                        _gw_logger,
                        logging.WARNING,
                        "trueforge.replan.failed",
                        incident_id=st.incident_id,
                        error=str(replan_exc),
                    )
            self.metrics.record_escalation("verification_failed")
            self._emit(
                "verification.failed",
                {
                    "incident_id": st.incident_id,
                    "verdict": verdict_enum.value,
                    "operation_id": op_id,
                    "trueforge_turn_id": v_res.turn_id,
                },
            )
            log_event(_gw_logger, logging.WARNING, "verification.failed", incident_id=st.incident_id, approval_id=apr_id, proposal_id=proposal_id, operation_id=op_id, outcome=verdict_enum.value)
            self._record_timeline(st.incident_id, "verification.failed", event_id=f"{st.incident_id}:verification.failed:{op_id}", approval_id=apr_id, proposal_id=proposal_id, operation_id=op_id, outcome=verdict_enum.value)
            self._emit("incident.updated", {"incident_id": st.incident_id, "status": "escalated", "raw_status": st.status.value})
            log_event(_gw_logger, logging.WARNING, "incident.escalated", incident_id=st.incident_id, approval_id=apr_id, proposal_id=proposal_id, operation_id=op_id, outcome="not_recovered")
            self._record_timeline(st.incident_id, "incident.escalated", event_id=f"{st.incident_id}:incident.escalated:{op_id}", approval_id=apr_id, proposal_id=proposal_id, operation_id=op_id, outcome="not_recovered")
        else:
            with self._lock:
                st.verification_result = VerificationResult(
                    verdict=VerificationVerdict.VERIFICATION_FAILED,
                    metric_checked=v_res.metric_checked or alert.metric,
                    post_fix_value=v_res.post_fix_value if v_res.post_fix_value is not None else 0.0,
                    threshold=v_res.threshold if v_res.threshold is not None else alert.threshold,
                    details=(
                        f"[{v_res.outcome.value}] {v_res.error or v_res.reasoning} "
                        f"(remediation executed operation_id={op_id}, approval_id={apr_id}, proposal_id={proposal_id}; recovery unverified)"
                    ),
                    timestamp=now_iso,
                )
                st.status = IncidentStatus.ESCALATED
                self.reconciliation_required[st.incident_id] = True
                if not st.report_text:
                    st.report_text = write_escalation_summary(st, st.verification_result.details)
                self._update_timestamp(st.incident_id)
                self._persist_incident(
                    st,
                    audit_events=[
                        ("verification.result", {"operation_id": op_id, "verdict": "verification_failed", "outcome": v_res.outcome.value}),
                        ("incident.escalated", {"approval_id": apr_id, "proposal_id": proposal_id, "operation_id": op_id, "reason": v_res.outcome.value}),
                    ],
                )
            self.metrics.record_verification_failure("inconclusive" if v_res.outcome == VerificationOutcome.VERIFICATION_INCONCLUSIVE else "error")
            self.metrics.record_escalation("verification_failed")
            self._emit(
                "verification.failed",
                {
                    "incident_id": st.incident_id,
                    "verdict": "verification_failed",
                    "outcome": v_res.outcome.value,
                    "operation_id": op_id,
                    "approval_id": apr_id,
                    "proposal_id": proposal_id,
                    "reconciliation_required": True,
                    "trueforge_turn_id": v_res.turn_id,
                },
            )
            self._record_timeline(st.incident_id, "verification.failed", event_id=f"{st.incident_id}:verification.failed:{op_id}", approval_id=apr_id, proposal_id=proposal_id, operation_id=op_id, outcome=v_res.outcome.value)
            self._emit("incident.updated", {"incident_id": st.incident_id, "status": "escalated", "raw_status": st.status.value})
            self._record_timeline(st.incident_id, "incident.escalated", event_id=f"{st.incident_id}:incident.escalated:{op_id}", approval_id=apr_id, proposal_id=proposal_id, operation_id=op_id, outcome="escalated")

    def _escalate_worker_exception(self, incident_id: str, exc: Exception) -> None:
        """Finalize escalated status and non-empty failure report when a background worker aborts."""
        err_clean = sanitize_log_text(exc, max_len=1024) or type(exc).__name__
        with self._lock:
            st = self.sessions.get(incident_id)
            if st is not None:
                last_stage = st.status.value
                st.status = IncidentStatus.ESCALATED
                st.escalation_reason = err_clean
                if err_clean not in st.errors:
                    st.errors.append(err_clean)
                st.add_timeline_event(f"Aborted at stage {last_stage}: {err_clean}")
                if not st.all_evidence and not st.missing_evidence:
                    st.missing_evidence.append(f"Investigation halted at stage '{last_stage}' before evidence capture completed.")
                if not st.report_text:
                    st.report_text = sanitize_log_text(
                        write_escalation_summary(st, f"[{last_stage}] {err_clean}"),
                        max_len=_MAX_REPORT_CHARS,
                    )
                self._update_timestamp(incident_id)
                self._persist_incident(
                    st,
                    audit_events=[("incident.escalated", {"reason": err_clean, "last_stage": last_stage})],
                )
        self._record_timeline(incident_id, "incident.escalated", outcome="error", details={"reason": err_clean})
        self._emit("incident.updated", {"incident_id": incident_id, "status": "escalated", "error": err_clean})
        log_event(_gw_logger, logging.ERROR, "incident.escalated", incident_id=incident_id, outcome="error", error=err_clean)

    def _trigger_trueforge_replan(
        self,
        st: IncidentState,
        session_id: str,
        failed_proposal_id: str,
        failed_action: str,
        verification_details: str,
        adapter: Optional[TrueForgeAdapter] = None,
    ) -> Dict[str, Any]:
        """Run a follow-up TrueForge re-plan turn targeting the next candidate root cause."""
        tf = adapter or TrueForgeAdapter(metrics=self.metrics)
        attempt_num = st.retry_count + 2
        try:
            rp_res_id, rp_est_cost, rp_model = self._reserve_trueforge_turn_budget(
                st.incident_id,
                reasoning_round=min(attempt_num + 1, self.budget_controller.config.max_reasoning_rounds),
            )
        except BudgetExhaustedError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        try:
            paused = tf.run_replan_turn(
                session_id=session_id,
                incident_id=st.incident_id,
                failed_proposal_id=failed_proposal_id,
                failed_action=failed_action,
                verification_details=verification_details,
                attempt_number=attempt_num,
            )
        finally:
            self._reconcile_trueforge_turn_budget(rp_res_id, st.incident_id, rp_est_cost, rp_model)
        raw_prop_id = (paused.proposal_id or "").strip()
        if (
            not raw_prop_id
            or not _SAFE_PROPOSAL_ID_RE.fullmatch(raw_prop_id)
            or st.incident_id not in raw_prop_id
            or self._is_proposal_id_in_use(raw_prop_id)
        ):
            raise HTTPException(status_code=409, detail=f"Invalid or reused re-plan proposal_id '{raw_prop_id}'.")

        _rp_env = getattr(paused, "environment", "") or ""
        _rp_key = getattr(paused, "config_key", "") or ""
        _rp_exp = getattr(paused, "expected_current_value", None)
        _rp_prop = getattr(paused, "proposed_value", None)
        _rp_rb = getattr(paused, "rollback_params", None) or {}
        _rp_hash = getattr(paused, "action_payload_hash", "") or ""
        if not _rp_hash and any([_rp_env, _rp_key, _rp_exp is not None, _rp_prop is not None, _rp_rb]):
            _rp_hash = compute_action_payload_hash(
                build_canonical_action_payload(
                    action=paused.action,
                    target=paused.target,
                    change_id=paused.change_id,
                    environment=_rp_env,
                    config_key=_rp_key,
                    expected_current_value=_rp_exp,
                    proposed_value=_rp_prop,
                    rollback_params=_rp_rb,
                )
            )
        proposal = RemediationProposal(
            action_id=raw_prop_id,
            action=paused.action,
            target=paused.target,
            change_id=paused.change_id,
            description=paused.reason,
            reason=paused.reason,
            risk="medium",
            requires_approval=True,
            environment=_rp_env,
            config_key=_rp_key,
            expected_current_value=_rp_exp,
            proposed_value=_rp_prop,
            rollback_params=dict(_rp_rb) if _rp_rb else {},
            action_payload_hash=_rp_hash,
        )
        apr_id = f"APR-{st.incident_id}-{proposal.action_id}"

        with self._lock:
            if st.proposed_remediation:
                st.remediation_history.append(st.proposed_remediation)
            _populate_state_from_trueforge_artifacts(st, proposal, getattr(paused, "investigation_artifacts", {}))
            self._approval_gates.pop(st.incident_id, None)
            st.retry_count += 1
            st.status = IncidentStatus.AWAITING_HUMAN_APPROVAL
            st.proposed_remediation = proposal
            st.report_text = ""
            self.reconciliation_required[st.incident_id] = False
            self.sessions[st.incident_id] = st
            self._update_timestamp(st.incident_id)
            self.approvals[apr_id] = {
                "approval_id": apr_id,
                "incident_id": st.incident_id,
                "proposal_id": proposal.action_id,
                "action": proposal.action,
                "target": proposal.target,
                "change_id": proposal.change_id,
                "risk": proposal.risk,
                "blast_radius": [proposal.target] + ([proposal.blast_radius] if proposal.blast_radius else []),
                "status": "pending",
                "execution_mode": "trueforge",
                "trueforge_session_id": paused.session_id,
                "trueforge_turn_id": paused.turn_id,
                "trueforge_tool_call_id": paused.tool_call_id,
                "trueforge_thread_id": paused.thread_id,
                "executed_tools": paused.executed_tools,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            self._persist_incident_and_approval(
                st,
                self.approvals[apr_id],
                audit_events=[
                    (
                        "remediation.replanned",
                        {"previous_proposal_id": failed_proposal_id, "new_proposal_id": proposal.action_id, "attempt": attempt_num},
                    ),
                    (
                        "approval.requested",
                        {"approval_id": apr_id, "proposal_id": proposal.action_id, "action": proposal.action, "target": proposal.target, "mode": "trueforge", "attempt": attempt_num},
                    ),
                ],
            )
        self._emit(
            "remediation.proposed",
            {
                "incident_id": st.incident_id,
                "proposal_id": proposal.action_id,
                "action": proposal.action,
                "target": proposal.target,
                "execution_mode": "trueforge",
                "attempt": attempt_num,
            },
        )
        self._record_timeline(
            st.incident_id,
            "remediation.proposed",
            event_id=f"{st.incident_id}:remediation.proposed:{proposal.action_id}",
            proposal_id=proposal.action_id,
            outcome="replanned",
            details={"previous_proposal_id": failed_proposal_id, "action": proposal.action, "attempt": attempt_num},
        )
        self._emit(
            "approval.requested",
            {
                "approval_id": apr_id,
                "incident_id": st.incident_id,
                "proposal_id": proposal.action_id,
                "action": proposal.action,
                "target": proposal.target,
                "status": "pending",
                "execution_mode": "trueforge",
                "attempt": attempt_num,
            },
        )
        self._record_timeline(
            st.incident_id,
            "approval.requested",
            event_id=f"{st.incident_id}:approval.requested:{apr_id}",
            approval_id=apr_id,
            proposal_id=proposal.action_id,
            outcome="pending",
            details={"action": proposal.action, "target": proposal.target, "attempt": attempt_num},
        )
        self._emit("incident.updated", {"incident_id": st.incident_id, "status": "awaiting_approval", "raw_status": st.status.value})
        return self.approvals[apr_id]

    def replan_incident(self, incident_id: str, operator: str = "operator") -> Dict[str, Any]:
        """Trigger a candidate-cause TrueForge re-plan for a failed verification incident."""
        with self._lock:
            st = self.sessions.get(incident_id)
            if not st:
                raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found")
            if st.status not in (IncidentStatus.NOT_RECOVERED, IncidentStatus.ESCALATED):
                raise HTTPException(status_code=409, detail=f"Incident '{incident_id}' is in state '{st.status.value}' and cannot re-plan.")
            if st.retry_count >= st.max_retries:
                raise HTTPException(status_code=409, detail=f"Incident '{incident_id}' exhausted max retries ({st.max_retries}).")
            inc_apprs = [a for a in self.approvals.values() if a.get("incident_id") == incident_id and a.get("trueforge_session_id")]
            if not inc_apprs:
                raise HTTPException(status_code=400, detail="TrueForge session not found for incident re-plan.")
            latest_apr = inc_apprs[-1]
            sess_id = str(latest_apr["trueforge_session_id"])
            failed_prop = str(latest_apr.get("proposal_id") or "")
            failed_act = str(latest_apr.get("action") or "")
            ver_details = st.verification_result.details if st.verification_result else "Previous remediation failed verification."
            prev_status = st.status
            st.status = IncidentStatus.RETRYING
            self._update_timestamp(incident_id)

        try:
            self._trigger_trueforge_replan(
                st=st,
                session_id=sess_id,
                failed_proposal_id=failed_prop,
                failed_action=failed_act,
                verification_details=ver_details,
            )
        except Exception:
            with self._lock:
                if st.status == IncidentStatus.RETRYING:
                    st.status = prev_status
                    self._update_timestamp(incident_id)
            raise
        return self.get_incident_detail(incident_id)

    def decide_approval(
        self,
        approval_id: str,
        decision: str,
        reason: str,
        approver: str,
    ) -> Dict[str, Any]:
        dec_norm = (decision or "").strip().lower()
        if dec_norm not in ("approve", "reject"):
            raise HTTPException(status_code=400, detail="decision must be 'approve' or 'reject'")

        new_status = "approved" if dec_norm == "approve" else "rejected"
        decided_at = datetime.now(timezone.utc).isoformat()
        enum_dec = ApprovalDecision.APPROVED if dec_norm == "approve" else ApprovalDecision.REJECTED

        with self._lock:
            self._expire_stale_pending_approvals_locked()
            apr = self.approvals.get(approval_id)
            if not apr:
                raise HTTPException(status_code=404, detail=f"Approval '{approval_id}' not found")
            if apr["status"] != "pending":
                raise HTTPException(
                    status_code=409,
                    detail=f"Approval '{approval_id}' is already '{apr['status']}' and cannot be decided again.",
                )

            inc_id = apr["incident_id"]
            st = self.sessions.get(inc_id)
            gate = self._approval_gates.get(inc_id)
            is_recovered_trueforge = (
                gate is None
                and apr.get("execution_mode") == "trueforge"
                and bool(apr.get("trueforge_session_id"))
                and bool(apr.get("trueforge_tool_call_id"))
            )
            if not st or st.status != IncidentStatus.AWAITING_HUMAN_APPROVAL or (gate is None and not is_recovered_trueforge and apr.get("execution_mode") == "trueforge"):
                raise HTTPException(
                    status_code=409,
                    detail=f"Incident '{inc_id}' is not awaiting approval (current state: {st.status.value if st else 'none'}).",
                )
            if not st.proposed_remediation or st.proposed_remediation.action_id != apr["proposal_id"]:
                raise HTTPException(
                    status_code=409,
                    detail=f"Stale proposal conflict: approval targets '{apr['proposal_id']}', active proposal is '{st.proposed_remediation.action_id if st.proposed_remediation else 'none'}'.",
                )

            ok_db, db_reason, updated_apr = self.store.decide_approval_atomic(
                approval_id=approval_id,
                decision_status=new_status,
                approver=approver,
                reason=reason,
                decided_at=decided_at,
                audit_event=(
                    "approval.decided",
                    {"approval_id": approval_id, "proposal_id": apr["proposal_id"], "decision": new_status, "approver": approver},
                ),
            )
            if not ok_db:
                if updated_apr is not None:
                    self.approvals[approval_id] = updated_apr
                raise HTTPException(
                    status_code=409,
                    detail=f"Approval '{approval_id}' is already decided ({db_reason}) and cannot be decided again.",
                )

            apr["status"] = new_status
            apr["decided_by"] = approver
            apr["decision_reason"] = reason
            apr["decided_at"] = decided_at

            if gate is not None:
                gate["decision"] = (enum_dec, approver, reason or f"{dec_norm} via Gateway", None)
                gate["done_event"].clear()
                gate["decision_event"].set()
                done_ev = gate["done_event"]
            elif is_recovered_trueforge:
                done_ev = threading.Event()
                paused = TrueForgePausedProposal(
                    session_id=str(apr["trueforge_session_id"]),
                    turn_id=str(apr.get("trueforge_turn_id") or ""),
                    agent_id="",
                    tool_call_id=str(apr["trueforge_tool_call_id"]),
                    thread_id=str(apr.get("trueforge_thread_id") or "main"),
                    tool_name="apply_fix",
                    proposal_id=str(apr["proposal_id"]),
                    incident_id=inc_id,
                    action=str(apr["action"]),
                    target=str(apr["target"]),
                    change_id=str(apr.get("change_id") or ""),
                    reason=str(st.proposed_remediation.reason or ""),
                    executed_tools=list(apr.get("executed_tools") or []),
                    environment=str(getattr(st.proposed_remediation, "environment", "") or ""),
                    config_key=str(getattr(st.proposed_remediation, "config_key", "") or ""),
                    expected_current_value=getattr(st.proposed_remediation, "expected_current_value", None),
                    proposed_value=getattr(st.proposed_remediation, "proposed_value", None),
                    rollback_params=dict(getattr(st.proposed_remediation, "rollback_params", None) or {}),
                    action_payload_hash=str(getattr(st.proposed_remediation, "action_payload_hash", "") or ""),
                )
                adapter = TrueForgeAdapter(metrics=self.metrics)

                def _recovered_worker() -> None:
                    try:
                        self._execute_trueforge_decision(
                            adapter=adapter,
                            st=st,
                            proposal=st.proposed_remediation,  # type: ignore[arg-type]
                            paused=paused,
                            apr_id=approval_id,
                            enum_dec=enum_dec,
                            dec_approver=approver,
                            dec_reason=reason or "",
                        )
                    except Exception as exc:
                        with self._lock:
                            st.status = IncidentStatus.ESCALATED
                            st.escalation_reason = str(exc)
                            self.reconciliation_required[inc_id] = True
                            if not st.report_text:
                                st.report_text = write_escalation_summary(st, str(exc))
                            self._update_timestamp(inc_id)
                            self._persist_incident(
                                st,
                                audit_events=[("incident.escalated", {"approval_id": approval_id, "reason": str(exc)})],
                            )
                        self._record_timeline(inc_id, "incident.escalated", approval_id=approval_id, outcome="error", details={"reason": str(exc)})
                        self._emit("incident.updated", {"incident_id": inc_id, "status": "escalated", "error": sanitize_log_text(exc)})
                        log_event(_gw_logger, logging.ERROR, "incident.escalated", incident_id=inc_id, approval_id=approval_id, outcome="error", error=str(exc))
                    finally:
                        done_ev.set()

                threading.Thread(
                    target=run_with_current_context(_recovered_worker),
                    daemon=True,
                    name=f"GatewayRecover-{inc_id}",
                ).start()
            else:
                # Persisted stdio pending approval after Gateway restart: worker thread died, escalate safely
                done_ev = threading.Event()
                st.status = IncidentStatus.ESCALATED
                self.reconciliation_required[inc_id] = True
                self._update_timestamp(inc_id)
                self._persist_incident(st)
                done_ev.set()

        stdio_post_restart_escalated = st.status == IncidentStatus.ESCALATED and bool(self.reconciliation_required.get(inc_id))

        self._emit(
            "approval.updated",
            {
                "approval_id": approval_id,
                "incident_id": inc_id,
                "proposal_id": apr["proposal_id"],
                "status": apr["status"],
                "approver": approver,
            },
        )
        log_event(
            _gw_logger,
            logging.INFO,
            "approval.decided",
            incident_id=inc_id,
            approval_id=approval_id,
            proposal_id=apr["proposal_id"],
            outcome=apr["status"],
            approver=approver,
        )
        self._record_timeline(
            inc_id,
            "approval.decided",
            event_id=f"{inc_id}:approval.decided:{approval_id}",
            approval_id=approval_id,
            proposal_id=apr["proposal_id"],
            outcome=apr["status"],
            details={"approver": approver},
        )
        if dec_norm == "approve" and not stdio_post_restart_escalated:
            self._emit("remediation.started", {"incident_id": inc_id, "proposal_id": apr["proposal_id"], "execution_mode": "simulated"})
            log_event(_gw_logger, logging.INFO, "remediation.started", incident_id=inc_id, approval_id=approval_id, proposal_id=apr["proposal_id"], outcome="started")
            self._record_timeline(inc_id, "remediation.started", event_id=f"{inc_id}:remediation.started:{approval_id}", approval_id=approval_id, proposal_id=apr["proposal_id"], outcome="started")

        done_ev.wait(timeout=15.0)
        detail = self.get_incident_detail(inc_id)
        if dec_norm == "approve" and detail.get("execution"):
            self._emit(
                "remediation.completed",
                {
                    "incident_id": inc_id,
                    "operation_id": detail["execution"].get("operation_id"),
                    "status": detail["execution"].get("status"),
                    "execution_mode": "simulated",
                },
            )
            log_event(
                _gw_logger,
                logging.INFO,
                "remediation.completed",
                incident_id=inc_id,
                approval_id=approval_id,
                proposal_id=apr["proposal_id"],
                operation_id=detail["execution"].get("operation_id"),
                outcome=detail["execution"].get("status"),
            )
            self._record_timeline(
                inc_id,
                "remediation.completed",
                event_id=f"{inc_id}:remediation.completed:{approval_id}",
                approval_id=approval_id,
                proposal_id=apr["proposal_id"],
                operation_id=detail["execution"].get("operation_id"),
                outcome=detail["execution"].get("status"),
            )
        return {"approval": apr, "incident": detail}

    def reconcile_incident(self, incident_id: str, operator: str) -> Dict[str, Any]:
        """Authenticated, auditable verification recovery for an already-executed remediation (never calls apply_fix)."""
        t0 = time.monotonic()
        log_event(_gw_logger, logging.INFO, "reconciliation.started", incident_id=incident_id, outcome="started", operator=operator)
        with self._lock:
            st = self.sessions.get(incident_id)
            if not st:
                raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found")
            already_closed = st.status == IncidentStatus.CLOSED and not self.reconciliation_required.get(incident_id, False)
            inc_apprs = [a for a in self.approvals.values() if a["incident_id"] == incident_id]
            apr = inc_apprs[-1] if inc_apprs else None

        if already_closed:
            history = self.store.load_reconciliations(incident_id)
            if history:
                return {
                    "incident": self.get_incident_detail(incident_id),
                    "reconciliation": history[-1],
                    "history": history,
                    "idempotent_replay": True,
                }

        apr_id = apr["approval_id"] if apr else None
        prop_id = (
            apr["proposal_id"]
            if apr
            else (st.proposed_remediation.action_id if st.proposed_remediation else None)
        )
        by_appr, by_prop, consumed_apprs, consumed_props = self._load_actions_ledgers()
        fix_rec = (by_appr.get(apr_id) if apr_id else None) or (by_prop.get(prop_id) if prop_id else None)
        if fix_rec and (
            (fix_rec.get("incident_id") and str(fix_rec.get("incident_id")) != incident_id)
            or (apr_id and fix_rec.get("approval_id") and str(fix_rec.get("approval_id")) != apr_id)
        ):
            fix_rec = None

        op_id = ""
        if st.execution_result and st.execution_result.operation_id:
            op_id = st.execution_result.operation_id
        elif fix_rec and fix_rec.get("operation_id"):
            op_id = str(fix_rec["operation_id"])
            with self._lock:
                st.execution_result = RemediationExecutionRecord(
                    operation_id=op_id,
                    action=str(fix_rec.get("action", st.proposed_remediation.action if st.proposed_remediation else "")),
                    target=str(fix_rec.get("target", st.proposed_remediation.target if st.proposed_remediation else "")),
                    change_id=fix_rec.get("change_id"),
                    status="simulated_applied",
                    executed_at=str(fix_rec.get("time", "")),
                    details={"approval_id": apr_id, "proposal_id": prop_id, "reconciled_from_ledger": True},
                )
                self._update_timestamp(incident_id)
                self._persist_incident(st)

        now_iso = datetime.now(timezone.utc).isoformat()
        if not op_id:
            is_consumed = bool((apr_id and apr_id in consumed_apprs) or (prop_id and prop_id in consumed_props))
            outcome_label = "INCONSISTENT_LEDGER_NO_OPERATION_ID" if is_consumed else "NO_APPLIED_FIX_FOUND"
            with self._lock:
                st.status = IncidentStatus.ESCALATED
                self.reconciliation_required[incident_id] = True
                self._update_timestamp(incident_id)
                self._persist_incident(st)
            self.store.record_reconciliation(
                incident_id=incident_id,
                approval_id=apr_id,
                proposal_id=prop_id,
                operation_id=None,
                operator=operator,
                outcome=outcome_label,
                details={"consumed": is_consumed, "reason": "No operation_id found in Gateway state or applied_fixes.jsonl"},
                reconciled_at=now_iso,
                audit_event=(
                    "reconciliation.recorded",
                    {"approval_id": apr_id, "proposal_id": prop_id, "operation_id": None, "operator": operator, "outcome": outcome_label},
                ),
            )
            self.metrics.record_reconciliation(False)
            self.metrics.observe_latency("reconciliation", (time.monotonic() - t0) * 1000.0)
            log_event(
                _gw_logger,
                logging.WARNING,
                "reconciliation.failed",
                incident_id=incident_id,
                approval_id=apr_id,
                proposal_id=prop_id,
                outcome=outcome_label,
                duration_ms=(time.monotonic() - t0) * 1000.0,
            )
            self._record_timeline(
                incident_id,
                "reconciliation.failed",
                approval_id=apr_id,
                proposal_id=prop_id,
                outcome=outcome_label,
                details={"consumed": is_consumed},
            )
            return {
                "incident": self.get_incident_detail(incident_id),
                "reconciliation": {"outcome": outcome_label, "operator": operator, "operation_id": None, "reconciled_at": now_iso},
                "history": self.store.load_reconciliations(incident_id),
            }

        tf_session_id = str(apr.get("trueforge_session_id") or "") if apr else ""
        if tf_session_id:
            try:
                rec_res_id, rec_est_cost, rec_model = self._reserve_trueforge_turn_budget(incident_id, reasoning_round=2)
            except BudgetExhaustedError as exc:
                raise HTTPException(status_code=429, detail=str(exc)) from exc
            try:
                v_res = TrueForgeAdapter(metrics=self.metrics).run_verification_followup_turn(tf_session_id, incident_id, op_id)
            finally:
                self._reconcile_trueforge_turn_budget(rec_res_id, incident_id, rec_est_cost, rec_model)
        else:
            import incident_intel_server

            raw_vf = incident_intel_server.verify_fix(incident_id=incident_id, operation_id=op_id)
            if not raw_vf.get("success"):
                v_res = TrueForgeVerificationResult(
                    outcome=VerificationOutcome.VERIFICATION_ERROR,
                    turn_id="reconcile-direct",
                    turn_status="error",
                    error=str(raw_vf.get("error") or "verify_fix failed"),
                )
            else:
                verdict_str = str(raw_vf.get("verdict") or "").strip().lower()
                if verdict_str == "recovered":
                    out_enum = VerificationOutcome.VERIFIED_RECOVERED
                elif verdict_str in ("still_failing", "partially_recovered", "not_recovered", "failed"):
                    out_enum = VerificationOutcome.VERIFIED_FAILED
                else:
                    out_enum = VerificationOutcome.VERIFICATION_INCONCLUSIVE
                v_res = TrueForgeVerificationResult(
                    outcome=out_enum,
                    turn_id="reconcile-direct",
                    turn_status="done",
                    executed_tools=["verify_fix"],
                    verdict=verdict_str or None,
                    metric_checked=raw_vf.get("metric_checked"),
                    post_fix_value=raw_vf.get("post_fix_value"),
                    threshold=raw_vf.get("threshold"),
                    reasoning=str(raw_vf.get("reasoning") or ""),
                    raw_output=raw_vf,
                )

        self._apply_verification_result(st, v_res, op_id, apr_id or "", prop_id or "")
        self.store.record_reconciliation(
            incident_id=incident_id,
            approval_id=apr_id,
            proposal_id=prop_id,
            operation_id=op_id,
            operator=operator,
            outcome=v_res.outcome.value,
            details={"verdict": v_res.verdict, "reasoning": v_res.reasoning, "error": v_res.error},
            reconciled_at=now_iso,
            audit_event=(
                "reconciliation.recorded",
                {"approval_id": apr_id, "proposal_id": prop_id, "operation_id": op_id, "operator": operator, "outcome": v_res.outcome.value},
            ),
        )
        self.metrics.record_reconciliation(v_res.outcome == VerificationOutcome.VERIFIED_RECOVERED)
        self.metrics.observe_latency("reconciliation", (time.monotonic() - t0) * 1000.0)
        rec_ev = "reconciliation.completed" if v_res.outcome == VerificationOutcome.VERIFIED_RECOVERED else "reconciliation.failed"
        log_event(
            _gw_logger,
            logging.INFO if v_res.outcome == VerificationOutcome.VERIFIED_RECOVERED else logging.WARNING,
            rec_ev,
            incident_id=incident_id,
            approval_id=apr_id,
            proposal_id=prop_id,
            operation_id=op_id,
            outcome=v_res.outcome.value,
            duration_ms=(time.monotonic() - t0) * 1000.0,
            error=v_res.error,
        )
        self._record_timeline(
            incident_id,
            rec_ev,
            approval_id=apr_id,
            proposal_id=prop_id,
            operation_id=op_id,
            outcome=v_res.outcome.value,
        )
        return {
            "incident": self.get_incident_detail(incident_id),
            "reconciliation": {"outcome": v_res.outcome.value, "operator": operator, "operation_id": op_id, "reconciled_at": now_iso},
            "history": self.store.load_reconciliations(incident_id),
        }

    def list_incidents(self) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        items: List[Dict[str, Any]] = []
        seen_ids = set()

        with self._lock:
            for inc_id, st in self.sessions.items():
                seen_ids.add(inc_id)
                status_str, phase_str = _map_status_and_phase(st.status)
                items.append({
                    "id": inc_id,
                    "scenario": self.scenario_by_incident.get(inc_id, ""),
                    "source": "scenario",
                    "severity": _map_severity(st.severity),
                    "status": status_str,
                    "raw_status": st.status.value,
                    "phase": phase_str,
                    "affected_services": [st.alert.service],
                    "created_at": self.created_at_by_incident.get(inc_id, st.alert.triggered_at),
                    "updated_at": self.updated_at_by_incident.get(inc_id, now),
                })

        if INCIDENTS_DIR.is_dir():
            for d in sorted(INCIDENTS_DIR.iterdir()):
                af = d / "alert.json"
                if d.is_dir() and af.exists():
                    try:
                        a = load_alert_from_file(af)
                        if a.incident_id in seen_ids:
                            continue
                        items.append({
                            "id": a.incident_id,
                            "scenario": d.name,
                            "source": "scenario",
                            "severity": _map_severity(a.severity),
                            "status": "standby",
                            "raw_status": "STANDBY",
                            "phase": "ready_to_trigger",
                            "affected_services": [a.service],
                            "created_at": a.triggered_at,
                            "updated_at": a.triggered_at,
                        })
                    except Exception:
                        continue

        return {"items": items, "updated_at": now}

    def get_incident_detail(self, incident_id: str) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            st = self.sessions.get(incident_id)
            scen = self.scenario_by_incident.get(incident_id)

        if not st:
            # Look up scenario on disk for standby inspection
            if INCIDENTS_DIR.is_dir():
                for d in sorted(INCIDENTS_DIR.iterdir()):
                    af = d / "alert.json"
                    if d.is_dir() and af.exists():
                        a = load_alert_from_file(af)
                        if a.incident_id == incident_id or d.name == incident_id:
                            return {
                                "id": a.incident_id,
                                "scenario": d.name,
                                "source": "scenario",
                                "severity": _map_severity(a.severity),
                                "status": "standby",
                                "phase": "ready_to_trigger",
                                "execution_mode": "simulated",
                                "metadata": {
                                    "alert_name": a.alert_name,
                                    "service": a.service,
                                    "metric": a.metric,
                                    "value": a.value,
                                    "threshold": a.threshold,
                                    "description": a.description,
                                    "triggered_at": a.triggered_at,
                                },
                                "evidence": [],
                                "hypotheses": [],
                                "proposal": None,
                                "validation": None,
                                "approval": None,
                                "execution": None,
                                "verification": None,
                                "historical_references": [],
                                "telemetry": get_scenario_telemetry(d.name),
                                "logs": get_scenario_logs(d.name, max_lines=30),
                                "updated_at": now,
                            }
            raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found")

        status_str, phase_str = _map_status_and_phase(st.status)
        report_text = getattr(st, "report_text", "") or ""
        if not report_text and scen and not self.scenario_by_incident.get(st.incident_id):
            inc_dir = INCIDENTS_DIR / scen
            if st.status == IncidentStatus.CLOSED and (inc_dir / "report.md").exists():
                report_text = (inc_dir / "report.md").read_text(encoding="utf-8")
            elif st.status == IncidentStatus.ESCALATED and (inc_dir / "escalation_summary.md").exists():
                report_text = (inc_dir / "escalation_summary.md").read_text(encoding="utf-8")

        return {
            "id": st.incident_id,
            "scenario": scen,
            "source": "scenario",
            "severity": _map_severity(st.severity),
            "status": status_str,
            "raw_status": st.status.value,
            "phase": phase_str,
            "execution_mode": "simulated",
            "metadata": {
                "alert_name": st.alert.alert_name,
                "service": st.alert.service,
                "metric": st.alert.metric,
                "value": st.alert.value,
                "threshold": st.alert.threshold,
                "description": st.alert.description,
                "triggered_at": st.alert.triggered_at,
            },
            "investigation": {
                "logs_ok": bool(st.logs_findings and st.logs_findings.success),
                "metrics_ok": bool(st.metrics_findings and st.metrics_findings.success),
                "deploys_ok": bool(st.deployment_findings and st.deployment_findings.success),
                "missing_evidence": st.missing_evidence,
                "errors": st.errors,
            },
            "evidence": [
                {
                    "source": e.source,
                    "timestamp": e.timestamp,
                    "description": e.description,
                    "corroborating": e.is_corroborating,
                    "provenance": "confirmed_telemetry",
                }
                for e in st.all_evidence
            ],
            "hypotheses": [
                {
                    "id": h.id,
                    "label": h.label,
                    "confidence": h.confidence,
                    "summary": h.summary,
                    "supporting_evidence": h.supporting_evidence,
                    "contradicting_evidence": h.contradicting_evidence,
                    "eliminated": h.eliminated,
                    "elimination_reason": h.elimination_reason,
                    "recommended_action": h.recommended_action,
                    "provenance": "deterministic_template" if st.root_cause_hypotheses else "ai_hypothesis",
                }
                for h in st.root_cause_hypotheses
            ],
            "proposal": {
                "proposal_id": st.proposed_remediation.action_id,
                "action": st.proposed_remediation.action,
                "target": st.proposed_remediation.target,
                "change_id": st.proposed_remediation.change_id,
                "risk": st.proposed_remediation.risk,
                "description": st.proposed_remediation.description,
                "blast_radius": st.proposed_remediation.blast_radius,
                "rollback_plan": st.proposed_remediation.rollback_plan,
                "execution_mode": "simulated",
            }
            if st.proposed_remediation
            else None,
            "validation": {
                "status": st.sandbox_results.status,
                "warnings": st.sandbox_results.warnings,
                "failed_checks": st.sandbox_results.failed_checks,
            }
            if st.sandbox_results
            else None,
            "approval": {
                "approval_id": f"APR-{st.incident_id}-{st.proposed_remediation.action_id}" if st.proposed_remediation else None,
                "decision": st.approval_status.decision.value,
                "approver": st.approval_status.approver,
                "reason": st.approval_status.decision_reason,
            },
            "execution": {
                "operation_id": st.execution_result.operation_id,
                "action": st.execution_result.action,
                "target": st.execution_result.target,
                "change_id": st.execution_result.change_id,
                "status": st.execution_result.status,
                "executed_at": st.execution_result.executed_at,
                "execution_mode": "simulated",
                "error": st.execution_result.error,
            }
            if st.execution_result
            else None,
            "verification": {
                "verdict": st.verification_result.verdict.value,
                "metric_checked": st.verification_result.metric_checked,
                "post_fix_value": st.verification_result.post_fix_value,
                "threshold": st.verification_result.threshold,
                "details": st.verification_result.details,
                "timestamp": st.verification_result.timestamp,
            }
            if st.verification_result
            else None,
            "historical_references": [st.memory_context] if st.memory_context else [],
            "timeline": (
                [
                    {"timestamp": t.timestamp, "status": t.status.value, "actor": t.actor, "description": t.event_description}
                    for t in st.timeline
                ]
                if st.timeline
                else [
                    {
                        "timestamp": ev["timestamp"],
                        "status": ev.get("outcome") or ev["event_type"],
                        "actor": ev.get("request_id") or "gateway",
                        "description": ev["event_type"],
                        "event_id": ev["event_id"],
                    }
                    for ev in self.store.load_incident_timeline(st.incident_id)
                ]
            ),
            "telemetry": get_scenario_telemetry(scen) if scen else [],
            "logs": get_scenario_logs(scen, max_lines=30) if scen else [],
            "report_text": report_text,
            "reconciliation_required": self.reconciliation_required.get(st.incident_id, False),
            "updated_at": self.updated_at_by_incident.get(st.incident_id, now),
        }

    def get_topology(self) -> Dict[str, Any]:
        with self._lock:
            sessions_copy = dict(self.sessions)
        return self.topology_provider.build_topology(sessions_copy)

    def get_health(self) -> Dict[str, Any]:
        return self.health_service.get_health()

    def get_metrics(self) -> Dict[str, Any]:
        snap = self.metrics.snapshot()
        snap["durable_summary"] = self.store.get_durable_counts()
        return snap

    def verify_audit_chain(self) -> Dict[str, Any]:
        try:
            return self.store.verify_audit_chain()
        except AuditIntegrityError as exc:
            return {"valid": False, "error": str(exc)}

    def get_incident_timeline(self, incident_id: str) -> Dict[str, Any]:
        items = self.store.load_incident_timeline(incident_id)
        with self._lock:
            exists = incident_id in self.sessions or bool(items)
        if not exists:
            raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found")
        return {"incident_id": incident_id, "items": items, "count": len(items)}


def create_app(controller: Optional[GatewayController] = None) -> FastAPI:
    is_prod, prod_err = resolve_production_mode()
    if prod_err:
        raise RuntimeError(prod_err)
    if is_prod or os.environ.get("AEGIS_ENCRYPT_AT_REST", "").strip() == "1":
        from security.key_manager import validate_production_encryption_preflight
        validate_production_encryption_preflight()
    if os.environ.get("AEGIS_ENV", "development").strip().lower() == "production":
        validate_transport_config(
            url=os.environ.get("AEGIS_PUBLIC_URL", "http://127.0.0.1:8088"),
            env_mode="production",
            tls_cert_path=os.environ.get("AEGIS_TLS_CERT_PATH"),
            tls_key_path=os.environ.get("AEGIS_TLS_KEY_PATH"),
            allow_internal_loopback=False,
        )
    ctrl = controller or GatewayController()
    app = FastAPI(title="AEGIS Operations Command Center Gateway", version="2.1.0")
    app.state.controller = ctrl

    @app.middleware("http")
    async def request_correlation_middleware(request: Request, call_next):
        req_id = validate_or_generate_request_id(request.headers.get("x-request-id"))
        tokens = set_correlation_context(req_id, req_id)
        t0 = time.monotonic()
        log_event(_gw_logger, logging.INFO, "request.received", method=request.method, path=request.url.path)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = req_id
            log_event(
                _gw_logger,
                logging.INFO,
                "request.completed",
                outcome=str(response.status_code),
                duration_ms=(time.monotonic() - t0) * 1000.0,
                method=request.method,
                path=request.url.path,
            )
            return response
        except Exception as exc:
            log_event(
                _gw_logger,
                logging.ERROR,
                "request.failed",
                outcome="error",
                duration_ms=(time.monotonic() - t0) * 1000.0,
                error=str(exc),
                method=request.method,
                path=request.url.path,
            )
            raise
        finally:
            reset_correlation_context(tokens)
    operator_auth = OperatorAuth()
    if (is_prod or os.environ.get("AEGIS_ENV", "development").strip().lower() == "production") and not operator_auth.configured:
        raise RuntimeError("Production gateway startup requires AEGIS_OPERATOR_USERNAME and AEGIS_OPERATOR_PASSWORD.")
    app.state.operator_auth = operator_auth

    from security.operator_auth import normalize_origin

    canonical_public_origin = normalize_origin(os.environ.get("AEGIS_PUBLIC_URL", ""))
    default_cors_origins = (
        canonical_public_origin
        if os.environ.get("AEGIS_ENV", "development").strip().lower() == "production"
        else ",".join(
            o
            for o in (
                "http://127.0.0.1:5173",
                "http://localhost:5173",
                "http://127.0.0.1:8088",
                "http://localhost:8088",
                canonical_public_origin,
            )
            if o
        )
    )
    cors_origins = [
        norm
        for value in os.environ.get("AEGIS_CORS_ORIGINS", default_cors_origins).split(",")
        if (norm := normalize_origin(value))
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.post("/api/auth/login")
    def api_auth_login(payload: LoginRequest, request: Request, response: Response):
        app.state.operator_auth.validate_origin(request)
        client_ip = request.client.host if request.client else "unknown"
        session_token, csrf_token, operator = app.state.operator_auth.login(
            payload.username, payload.password, client_ip
        )
        app.state.operator_auth.set_session_cookies(response, session_token, csrf_token)
        return {"authenticated": True, "operator": {"username": operator.username, "role": operator.role}}

    @app.get("/api/auth/me")
    def api_auth_me(operator: Operator = Depends(require_operator)):
        return {"authenticated": True, "operator": {"username": operator.username, "role": operator.role}}

    @app.post("/api/auth/logout", dependencies=[Depends(require_operator_csrf)])
    def api_auth_logout(request: Request, response: Response):
        app.state.operator_auth.revoke(request)
        app.state.operator_auth.clear_session_cookies(response)
        return {"authenticated": False}

    @app.get("/api/health/live")
    def api_health_live():
        return {"status": "ok", "service": "aegis-gateway", "timestamp": datetime.now(timezone.utc).isoformat()}

    @app.get("/api/health", dependencies=[Depends(require_operator)])
    def api_health():
        return ctrl.get_health()

    @app.get("/api/metrics", dependencies=[Depends(require_operator)])
    def api_metrics():
        return ctrl.get_metrics()

    @app.get("/api/audit/verify", dependencies=[Depends(require_operator)])
    def api_audit_verify():
        return ctrl.verify_audit_chain()

    @app.get("/api/topology", dependencies=[Depends(require_operator)])
    def api_topology():
        return ctrl.get_topology()

    @app.get("/api/incidents", dependencies=[Depends(require_operator)])
    def api_incidents():
        return ctrl.list_incidents()

    @app.get("/api/incidents/{incident_id}", dependencies=[Depends(require_operator)])
    def api_incident_detail(incident_id: str):
        return ctrl.get_incident_detail(incident_id)

    @app.get("/api/incidents/{incident_id}/timeline", dependencies=[Depends(require_operator)])
    def api_incident_timeline(incident_id: str):
        return ctrl.get_incident_timeline(incident_id)

    @app.post("/api/incidents/trigger", dependencies=[Depends(require_operator_csrf)])
    def api_trigger_incident(req: TriggerRequest):
        return ctrl.trigger_scenario(
            req.scenario,
            metrics_timeout=req.metrics_timeout,
            auto_replan=req.auto_replan,
        )

    @app.post("/api/incidents/{incident_id}/replan")
    def api_replan_incident(
        incident_id: str,
        operator: Operator = Depends(require_operator_csrf),
    ):
        return ctrl.replan_incident(incident_id, operator.username)

    @app.post("/api/incidents/{incident_id}/reconcile")
    def api_reconcile_incident(
        incident_id: str,
        operator: Operator = Depends(require_operator_csrf),
    ):
        return ctrl.reconcile_incident(incident_id, operator.username)

    @app.get("/api/approvals", dependencies=[Depends(require_operator)])
    def api_approvals():
        with ctrl._lock:
            items = list(ctrl.approvals.values())
        return {"items": items, "execution_mode": "simulated", "updated_at": datetime.now(timezone.utc).isoformat()}

    @app.post("/api/approvals/{approval_id}/decision")
    def api_approval_decision(
        approval_id: str,
        req: ApprovalDecisionRequest,
        operator: Operator = Depends(require_operator_csrf),
    ):
        return ctrl.decide_approval(approval_id, req.decision, req.reason, operator.username)

    @app.get("/api/memory", dependencies=[Depends(require_operator)])
    def api_memory():
        episodes = get_memory_data()
        return {"episodes": episodes, "count": len(episodes), "source": "memorystore"}

    @app.get("/api/ledger", dependencies=[Depends(require_operator)])
    def api_ledger():
        records = get_applied_fixes()
        return {"records": records, "count": len(records), "execution_mode": "simulated"}

    @app.get("/api/cost/summary", dependencies=[Depends(require_operator)])
    def api_cost_summary():
        return ctrl.cost_tracker.get_summary()

    @app.get("/api/cost/incidents/{incident_id}", dependencies=[Depends(require_operator)])
    def api_cost_incident(incident_id: str):
        return ctrl.cost_tracker.get_incident_summary(incident_id)

    @app.get("/api/security/status", dependencies=[Depends(require_operator)])
    def api_security_status():
        return ctrl.health_service.get_security_status()

    # Compatibility routes for Rohit's web/index.html and web/dashboard.html
    @app.get("/api/status", dependencies=[Depends(require_operator)])
    def api_legacy_status():
        return ctrl.get_health()

    @app.get("/api/scenarios", dependencies=[Depends(require_operator)])
    def api_legacy_scenarios():
        return ctrl.list_incidents()

    @app.get("/api/scenario", dependencies=[Depends(require_operator)])
    def api_legacy_scenario(id: Optional[str] = None):
        if id:
            return ctrl.get_incident_detail(id)
        return ctrl.list_incidents()

    @app.post("/api/action", dependencies=[Depends(require_operator_csrf)])
    def api_legacy_action(
        payload: Dict[str, Any],
        request: Request,
        operator: Operator = Depends(require_operator_csrf),
    ):
        action_type = str(payload.get("type", "")).strip().lower()
        if action_type == "trigger_incident":
            scenario = str(payload.get("scenario", "bad_deploy")).strip()
            return ctrl.trigger_scenario(scenario)
        if action_type in ("approve", "reject"):
            apr_id = str(payload.get("approval_id", "")).strip()
            if not apr_id:
                raise HTTPException(status_code=400, detail="approval_id is required.")
            return ctrl.decide_approval(apr_id, action_type, str(payload.get("reason", "")), operator.username)
        return {"status": "ok", "type": action_type}

    @app.get("/api/events", dependencies=[Depends(require_operator)])
    async def api_events(request: Request, last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID")):
        parsed_last: Optional[int] = None
        if last_event_id is not None and last_event_id.strip().isdigit():
            parsed_last = int(last_event_id.strip())

        try:
            sub_id, queue = ctrl.bus.subscribe()
        except SubscriberLimitError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc

        async def event_generator():
            try:
                replay_events, gap = ctrl.bus.replay_since(parsed_last)
                if gap:
                    yield {
                        "id": "0",
                        "event": "snapshot.required",
                        "data": json.dumps({"reason": "Last-Event-ID outside retained 500-event buffer; fetch fresh snapshot."}),
                    }
                for ev in replay_events:
                    yield ev.to_sse_dict()

                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(queue.get(), timeout=5.0)
                        yield ev.to_sse_dict()
                    except asyncio.TimeoutError:
                        yield {
                            "event": "system.health",
                            "data": json.dumps({"gateway": "live", "execution_mode": "simulated", "heartbeat": True}),
                        }
            finally:
                ctrl.bus.unsubscribe(sub_id)

        return EventSourceResponse(event_generator())

    if FRONTEND_DIST.is_dir():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/command-center")
    def serve_command_center():
        index_file = FRONTEND_DIST / "index.html"
        if index_file.exists():
            return FileResponse(str(index_file))
        raise HTTPException(status_code=404, detail="Command Center build not found")

    @app.get("/dashboard")
    @app.get("/dashboard.html")
    def serve_rohit_dashboard():
        index_file = FRONTEND_DIST / "index.html"
        if index_file.exists():
            return FileResponse(str(index_file))
        raise HTTPException(status_code=404, detail="Dashboard not found")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API route not found")
        if full_path == "":
            landing = WEB_DIR / "index.html"
            if landing.exists():
                return FileResponse(str(landing))
        if full_path in ("hero.html", "syntra.html", "anime.umd.js", "Hero.css"):
            candidate = WEB_DIR / full_path
            if candidate.exists():
                return FileResponse(str(candidate))
        index_file = FRONTEND_DIST / "index.html"
        if index_file.exists():
            return FileResponse(str(index_file))
        raise HTTPException(status_code=404, detail="Frontend build not found")

    return app


class _LazyGatewayApp:
    """Defer GatewayController startup reconciliation until ASGI invocation so module import has no side effects."""

    def __init__(self) -> None:
        self._app: Optional[FastAPI] = None
        self._lock = threading.Lock()

    def get_app(self) -> FastAPI:
        if self._app is None:
            with self._lock:
                if self._app is None:
                    self._app = create_app()
        return self._app

    def reset_for_testing(self) -> None:
        with self._lock:
            self._app = None

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        asgi_app = self.get_app()
        await asgi_app(scope, receive, send)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.get_app(), name)


app = _LazyGatewayApp()


if __name__ == "__main__":
    import uvicorn

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8088
    uvicorn.run(app.get_app(), host="127.0.0.1", port=port, log_level="info")

