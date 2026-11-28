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
import os
import socket
import sys
import threading
import time
import urllib.request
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
from gateway.services import DependencyHealthService, TopologyProvider
from security.transport_policy import validate_transport_config
from security.operator_auth import Operator, OperatorAuth, require_operator, require_operator_csrf

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from agents.orchestrator import IncidentOrchestrator, load_alert_from_file
from apply_fix_server import get_fixes_log_path
from gateway.event_bus import EventBus
from memory.memory_store import MemoryStore
from state import (
    ApprovalDecision,
    IncidentState,
    IncidentStatus,
    RemediationProposal,
    VerificationVerdict,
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


class GatewayController:
    """Manages active orchestrator sessions, approval state, and live SSE event emission."""

    def __init__(self) -> None:
        self.bus = EventBus()
        self._lock = threading.Lock()
        self.sessions: Dict[str, IncidentState] = {}
        self.scenario_by_incident: Dict[str, str] = {}
        self.created_at_by_incident: Dict[str, str] = {}
        self.updated_at_by_incident: Dict[str, str] = {}
        self.approvals: Dict[str, Dict[str, Any]] = {}
        self.active_incident_id: Optional[str] = None
        self.cost_tracker = CostTracker()
        self.topology_provider = TopologyProvider(
            nodes=INFRASTRUCTURE_NODES,
            edges=INFRASTRUCTURE_EDGES,
            tcp_checker=_check_tcp,
            status_mapper=_map_status_and_phase,
        )
        self.health_service = DependencyHealthService(
            tcp_checker=_check_tcp,
            trueforge_checker=_check_trueforge_status,
        )

        self._approval_gates: Dict[str, Dict[str, Any]] = {}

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
            self._emit("evidence.collected", {"incident_id": st.incident_id, "count": len(st.all_evidence)})
            self._emit(
                "analysis.completed",
                {
                    "incident_id": st.incident_id,
                    "leading_cause": st.selected_root_cause.label if st.selected_root_cause else None,
                    "confidence": st.confidence,
                },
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
                self._emit("incident.updated", {"incident_id": incident_id, "status": "escalated", "error": str(exc)})
            finally:
                ready_ev.set()
                done_ev.set()

        t = threading.Thread(target=worker, daemon=True, name=f"GatewayOrch-{incident_id}")
        gate["worker"] = t
        t.start()
        ready_ev.wait(timeout=10.0)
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
            if not st or st.status != IncidentStatus.AWAITING_HUMAN_APPROVAL or not gate:
                raise HTTPException(
                    status_code=409,
                    detail=f"Incident '{inc_id}' is not awaiting approval (current state: {st.status.value if st else 'none'}).",
                )
            if not st.proposed_remediation or st.proposed_remediation.action_id != apr["proposal_id"]:
                raise HTTPException(
                    status_code=409,
                    detail=f"Stale proposal conflict: approval targets '{apr['proposal_id']}', active proposal is '{st.proposed_remediation.action_id if st.proposed_remediation else 'none'}'.",
                )

            apr["status"] = "approved" if dec_norm == "approve" else "rejected"
            apr["decided_by"] = approver
            apr["decision_reason"] = reason
            apr["decided_at"] = datetime.now(timezone.utc).isoformat()

            enum_dec = ApprovalDecision.APPROVED if dec_norm == "approve" else ApprovalDecision.REJECTED
            gate["decision"] = (enum_dec, approver, reason or f"{dec_norm} via Gateway", None)
            gate["done_event"].clear()
            gate["decision_event"].set()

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
        if dec_norm == "approve":
            self._emit("remediation.started", {"incident_id": inc_id, "proposal_id": apr["proposal_id"], "execution_mode": "simulated"})

        gate["done_event"].wait(timeout=15.0)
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
        return {"approval": apr, "incident": detail}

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
            "timeline": [
                {"timestamp": t.timestamp, "status": t.status.value, "actor": t.actor, "description": t.event_description}
                for t in st.timeline
            ],
            "telemetry": get_scenario_telemetry(scen) if scen else [],
            "logs": get_scenario_logs(scen, max_lines=30) if scen else [],
            "report_text": report_text,
            "updated_at": self.updated_at_by_incident.get(st.incident_id, now),
        }

    def get_topology(self) -> Dict[str, Any]:
        with self._lock:
            sessions_copy = dict(self.sessions)
        return self.topology_provider.build_topology(sessions_copy)

    def get_health(self) -> Dict[str, Any]:
        return self.health_service.get_health()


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

    @app.get("/api/topology", dependencies=[Depends(require_operator)])
    def api_topology():
        return ctrl.get_topology()

    @app.get("/api/incidents", dependencies=[Depends(require_operator)])
    def api_incidents():
        return ctrl.list_incidents()

    @app.get("/api/incidents/{incident_id}", dependencies=[Depends(require_operator)])
    def api_incident_detail(incident_id: str):
        return ctrl.get_incident_detail(incident_id)

    @app.post("/api/incidents/trigger", dependencies=[Depends(require_operator_csrf)])
    def api_trigger_incident(req: TriggerRequest):
        return ctrl.trigger_scenario(req.scenario)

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

