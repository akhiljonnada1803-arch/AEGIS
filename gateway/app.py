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
import socket
import sqlite3
import sys
import threading
import time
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

from cost_intelligence import CostTracker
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

from agents.orchestrator import IncidentOrchestrator, load_alert_from_file
from apply_fix_server import get_fixes_log_path, read_jsonl_records
from gateway.event_bus import EventBus
from memory.memory_store import MemoryStore
from state import (
    AlertDetails,
    ApprovalDecision,
    HumanApprovalRecord,
    IncidentState,
    IncidentStatus,
    RemediationExecutionRecord,
    RemediationProposal,
    VerificationResult,
    VerificationVerdict,
    issue_approval_token,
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


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class ApprovalDecisionRequest(BaseModel):
    decision: str
    reason: str = ""


class LedgerRecoveryError(RuntimeError):
    """Raised when startup or reconciliation fails to read/decrypt Actions MCP ledgers."""


class GatewayController:
    """Manages active orchestrator sessions, durable approval state, and live SSE event emission."""

    def __init__(self, store: Optional[GatewayStateStoreProtocol] = None) -> None:
        self.bus = EventBus()
        self._lock = threading.Lock()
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

    def trigger_scenario(self, scenario: str) -> Dict[str, Any]:
        inc_dir = INCIDENTS_DIR / scenario
        alert_file = inc_dir / "alert.json"
        if not alert_file.exists():
            raise HTTPException(status_code=404, detail=f"Scenario '{scenario}' not found")

        alert = load_alert_from_file(alert_file)
        incident_id = alert.incident_id
        now = datetime.now(timezone.utc).isoformat()

        with self._lock:
            existing_gate = self._approval_gates.get(incident_id)
            if existing_gate and existing_gate.get("worker") and existing_gate["worker"].is_alive():
                existing_gate["decision"] = (ApprovalDecision.REJECTED, "System", "Superseded by re-trigger", None)
                existing_gate["decision_event"].set()
                existing_gate["worker"].join(timeout=2.0)

            ready_ev = threading.Event()
            dec_ev = threading.Event()
            done_ev = threading.Event()
            gate = {
                "ready_event": ready_ev,
                "decision_event": dec_ev,
                "done_event": done_ev,
                "decision": None,
                "worker": None,
            }
            self._approval_gates[incident_id] = gate
            self.active_incident_id = incident_id
            self.scenario_by_incident[incident_id] = scenario
            self.created_at_by_incident[incident_id] = now
            self.updated_at_by_incident[incident_id] = now
            self.reconciliation_required[incident_id] = False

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
            if not dec_ev.wait(timeout=600):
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
                    enable_mcp=True,
                    cost_tracker=self.cost_tracker,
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
                with self._lock:
                    if incident_id in self.sessions:
                        self.sessions[incident_id].status = IncidentStatus.ESCALATED
                        self._update_timestamp(incident_id)
                        self._persist_incident(
                            self.sessions[incident_id],
                            audit_events=[("incident.escalated", {"reason": str(exc)})],
                        )
                self._record_timeline(incident_id, "incident.escalated", outcome="error", details={"reason": str(exc)})
                self._emit("incident.updated", {"incident_id": incident_id, "status": "escalated", "error": sanitize_log_text(exc)})
                log_event(_gw_logger, logging.ERROR, "incident.escalated", incident_id=incident_id, outcome="error", error=str(exc))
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
                    "alert_name": alert.alert_name,
                    "service": alert.service,
                    "severity": alert.severity,
                    "triggered_at": alert.triggered_at,
                    "metric": alert.metric,
                    "value": alert.value,
                    "threshold": alert.threshold,
                    "description": alert.description,
                }
                paused = adapter.start_incident_turn(alert_dict)
                proposal = RemediationProposal(
                    action_id=paused.proposal_id or f"PROP-{incident_id}-1",
                    action=paused.action,
                    target=paused.target,
                    change_id=paused.change_id,
                    description=paused.reason,
                    reason=paused.reason,
                    risk="medium",
                    requires_approval=True,
                )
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
                        "blast_radius": [proposal.target],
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

                if not dec_ev.wait(timeout=600):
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
                with self._lock:
                    if incident_id in self.sessions:
                        self.sessions[incident_id].status = IncidentStatus.ESCALATED
                        self._update_timestamp(incident_id)
                        self._persist_incident(
                            self.sessions[incident_id],
                            audit_events=[("incident.escalated", {"reason": str(exc)})],
                        )
                self._record_timeline(incident_id, "incident.escalated", outcome="error", details={"reason": str(exc)})
                self._emit("incident.updated", {"incident_id": incident_id, "status": "escalated", "error": sanitize_log_text(exc)})
                log_event(_gw_logger, logging.ERROR, "incident.escalated", incident_id=incident_id, outcome="error", error=str(exc))
            finally:
                ready_ev.set()
                done_ev.set()

        exec_mode = get_execution_mode()
        target_fn = worker_trueforge if exec_mode == "trueforge" else worker
        t = threading.Thread(
            target=run_with_current_context(target_fn),
            daemon=True,
            name=f"GatewayOrch-{exec_mode}-{incident_id}",
        )
        gate["worker"] = t
        t.start()
        ready_ev.wait(timeout=30.0 if exec_mode == "trueforge" else 10.0)
        return self.get_incident_detail(incident_id)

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

        hmac_tok = issue_approval_token(
            incident_id=paused.incident_id or st.incident_id,
            proposal_id=proposal.action_id,
            action=proposal.action,
            target_service=proposal.target,
            change_id=proposal.change_id,
            approver=dec_approver,
            approval_id=apr_id,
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
            with self._lock:
                st.execution_result = RemediationExecutionRecord(
                    operation_id="",
                    action=proposal.action,
                    target=proposal.target,
                    change_id=proposal.change_id,
                    status="rejected",
                    executed_at=datetime.now(timezone.utc).isoformat(),
                    details={"approval_id": apr_id, "proposal_id": proposal.action_id},
                    error=str(exec_res.get("reason", "Actions MCP rejected")),
                )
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

        v_res = adapter.run_verification_followup_turn(paused.session_id, st.incident_id, op_id)
        self._apply_verification_result(st, v_res, op_id, apr_id, proposal.action_id)

    def _apply_verification_result(
        self,
        st: IncidentState,
        v_res: TrueForgeVerificationResult,
        op_id: str,
        apr_id: str,
        proposal_id: str,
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
                self._update_timestamp(st.incident_id)
                self._persist_incident(
                    st,
                    audit_events=[
                        ("verification.result", {"operation_id": op_id, "verdict": "recovered", "outcome": v_res.outcome.value}),
                        ("incident.resolved", {"approval_id": apr_id, "proposal_id": proposal_id, "operation_id": op_id}),
                    ],
                )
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
                self._update_timestamp(st.incident_id)
                self._persist_incident(
                    st,
                    audit_events=[
                        ("verification.result", {"operation_id": op_id, "verdict": verdict_enum.value, "outcome": v_res.outcome.value}),
                        ("incident.escalated", {"approval_id": apr_id, "proposal_id": proposal_id, "operation_id": op_id, "reason": verdict_enum.value}),
                    ],
                )
            self.metrics.record_verification_failure(verdict_enum.value)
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
        if dec_norm == "approve":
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
            v_res = TrueForgeAdapter(metrics=self.metrics).run_verification_followup_turn(tf_session_id, incident_id, op_id)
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
        report_text = ""
        if scen:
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
    if os.environ.get("AEGIS_ENV", "development").strip().lower() == "production":
        validate_transport_config(
            url=os.environ.get("AEGIS_PUBLIC_URL", "http://127.0.0.1:8088"),
            env_mode="production",
            tls_cert_path=os.environ.get("AEGIS_TLS_CERT_PATH"),
            tls_key_path=os.environ.get("AEGIS_TLS_KEY_PATH"),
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
    if os.environ.get("AEGIS_ENV", "development").strip().lower() == "production" and not operator_auth.configured:
        raise RuntimeError("Production gateway startup requires AEGIS_OPERATOR_USERNAME and AEGIS_OPERATOR_PASSWORD.")
    app.state.operator_auth = operator_auth

    default_cors_origins = (
        os.environ.get("AEGIS_PUBLIC_URL", "").strip()
        if os.environ.get("AEGIS_ENV", "development").strip().lower() == "production"
        else "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:8088,http://localhost:8088"
    )
    cors_origins = [
        value.strip()
        for value in os.environ.get("AEGIS_CORS_ORIGINS", default_cors_origins).split(",")
        if value.strip()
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
        return ctrl.trigger_scenario(req.scenario)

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

        sub_id, queue = ctrl.bus.subscribe()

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
                        hb = ctrl.bus.publish(
                            "system.health",
                            {"gateway": "live", "execution_mode": "simulated", "heartbeat": True},
                        )
                        if hb:
                            yield hb.to_sse_dict()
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


app = create_app()


if __name__ == "__main__":
    import uvicorn

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8088
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")

