"""
Incident Response Agent — Live Monitoring & Dashboard Server
Runs on http://127.0.0.1:8088
Provides real-time REST API backed by IncidentOrchestrator, MCPClientManager,
MemoryStore, and real socket health checks. Never writes directly to applied_fixes.jsonl.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import json
import os
import socket
import sqlite3
import sys
import threading
import time
import urllib.parse
from collections import deque
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from agents.orchestrator import IncidentOrchestrator, load_alert_from_file
from apply_fix_server import get_fixes_log_path
from state import (
    ApprovalDecision,
    IncidentState,
    IncidentStatus,
    RemediationProposal,
    sanitize_evidence_text,
)

DATA_DIR = os.path.join(ROOT_DIR, "data")
INCIDENTS_DIR = os.path.join(DATA_DIR, "incidents")
MEMORY_FILE = os.path.join(ROOT_DIR, "memory", "memory.json")
BASELINE_MEMORY_FILE = os.path.join(ROOT_DIR, "memory", "baseline_memory.json")


def _check_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.15) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _load_scenarios_from_disk() -> Dict[str, Dict[str, Any]]:
    """Loads real scenario metadata from data/incidents/*/alert.json."""
    scenarios: Dict[str, Dict[str, Any]] = {}
    inc_root = Path(INCIDENTS_DIR)
    if not inc_root.is_dir():
        return scenarios
    for d in sorted(inc_root.iterdir()):
        alert_file = d / "alert.json"
        if d.is_dir() and alert_file.exists():
            try:
                data = json.loads(alert_file.read_text(encoding="utf-8"))
                scenarios[d.name] = {
                    "id": data.get("incident_id", d.name),
                    "title": data.get("alert_name", d.name),
                    "service": data.get("service", "unknown"),
                    "severity": data.get("severity", "P2"),
                    "metric": data.get("metric", "error_rate_pct"),
                    "trigger_val": float(data.get("value", 0.0)),
                    "threshold": float(data.get("threshold", 1.0)),
                    "alert_name": data.get("alert_name", d.name),
                    "alert_desc": data.get("description", ""),
                    "triggered_at": data.get("triggered_at", ""),
                }
            except Exception:
                continue
    return scenarios


class BackendSessionManager:
    """Thread-safe controller running IncidentOrchestrator with real HITL pause/resume."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.current_scenario: str = "db_conn_leak"
        self.step_index: int = -1
        self.status_message: str = "Standby. Select a scenario and click 'Trigger Incident' to start."
        self.incident_state: Optional[IncidentState] = None
        self.last_decision: Optional[str] = None
        self.last_decision_timestamp: Optional[str] = None

        self._approval_ready = threading.Event()
        self._decision_event = threading.Event()
        self._run_done = threading.Event()
        self._pending_decision: Optional[Tuple[ApprovalDecision, str, Optional[str], Optional[RemediationProposal]]] = None
        self._worker: Optional[threading.Thread] = None

    def trigger(self, scenario: str) -> Dict[str, Any]:
        inc_dir = Path(INCIDENTS_DIR) / scenario
        if not (inc_dir / "alert.json").exists():
            return {"ok": False, "error": f"Unknown scenario '{scenario}'"}

        with self._lock:
            # Unblock any stale waiting worker
            if self._worker and self._worker.is_alive():
                self._pending_decision = (ApprovalDecision.REJECTED, "System", "Superseded by new trigger", None)
                self._decision_event.set()
                self._worker.join(timeout=2.0)

            self.current_scenario = scenario
            self.step_index = 0
            self.incident_state = None
            self.last_decision = None
            self.last_decision_timestamp = None
            self.status_message = f"Running investigation for {scenario}..."
            self._approval_ready.clear()
            self._decision_event.clear()
            self._run_done.clear()
            self._pending_decision = None

            def web_approval_callback(
                proposal: RemediationProposal,
                state: IncidentState,
            ) -> Tuple[ApprovalDecision, str, Optional[str], Optional[RemediationProposal]]:
                with self._lock:
                    self.incident_state = state
                    self.status_message = f"Awaiting human decision for {proposal.action} on {proposal.target}"
                self._approval_ready.set()
                # Wait up to 10 minutes for operator decision via /api/action
                if not self._decision_event.wait(timeout=600):
                    return ApprovalDecision.REJECTED, "Web-Timeout", "Approval timed out", None
                with self._lock:
                    dec = self._pending_decision or (ApprovalDecision.REJECTED, "Web-UI", "No decision", None)
                    self._decision_event.clear()
                    return dec

            def worker() -> None:
                try:
                    inc_type = scenario.replace("_repeat", "")
                    orch = IncidentOrchestrator(
                        incident_dir=str(inc_dir),
                        incident_type=inc_type,
                        approval_callback=web_approval_callback,
                        enable_mcp=True,
                    )
                    final_state = orch.run()
                    with self._lock:
                        self.incident_state = final_state
                        self.status_message = f"Incident {final_state.incident_id} finished: {final_state.status.value}"
                except Exception as exc:
                    with self._lock:
                        self.status_message = f"Orchestrator error: {exc}"
                finally:
                    self._approval_ready.set()
                    self._run_done.set()

            self._worker = threading.Thread(target=worker, daemon=True, name="WebOrchestratorWorker")
            self._worker.start()

        # Wait briefly until orchestrator reaches approval pause or finishes (e.g. insufficient_evidence)
        self._approval_ready.wait(timeout=10.0)
        return {"ok": True, "status": self.get_status_payload()}

    def submit_decision(self, decision_type: str, approver: str = "Web-Operator", reason: str = "") -> Dict[str, Any]:
        with self._lock:
            st = self.incident_state
            if not st or st.status != IncidentStatus.AWAITING_HUMAN_APPROVAL:
                return {"ok": False, "error": "No incident is currently awaiting human approval."}

            if decision_type == "approve":
                dec = ApprovalDecision.APPROVED
                r_text = reason or "Approved via Web Dashboard"
                self.last_decision = "APPROVE"
            elif decision_type == "reject":
                dec = ApprovalDecision.REJECTED
                r_text = reason or "Rejected via Web Dashboard"
                self.last_decision = "REJECT"
            else:
                return {"ok": False, "error": f"Unsupported decision '{decision_type}'"}

            self.last_decision_timestamp = datetime.now(timezone.utc).isoformat()
            self._pending_decision = (dec, approver, r_text, None)
            self._decision_event.set()

        self._run_done.wait(timeout=15.0)
        return {"ok": True, "status": self.get_status_payload()}

    def set_step(self, step: int) -> None:
        with self._lock:
            self.step_index = max(-1, min(5, int(step)))

    def reset(self) -> Dict[str, Any]:
        with self._lock:
            if self._worker and self._worker.is_alive():
                self._pending_decision = (ApprovalDecision.REJECTED, "System", "Reset requested", None)
                self._decision_event.set()
                self._worker.join(timeout=2.0)

            self.step_index = -1
            self.incident_state = None
            self.last_decision = None
            self.last_decision_timestamp = None
            self.status_message = "Standby. Select a scenario and click 'Trigger Incident' to start."
            self._approval_ready.clear()
            self._decision_event.clear()
            self._run_done.clear()

            target_mem = os.environ.get("MEMORY_STORE_PATH", "").strip() or MEMORY_FILE
            try:
                from scripts.dev.seed_verified_memory import seed_verified_demo_memory

                seed_verified_demo_memory(Path(target_mem))
            except Exception:
                Path(target_mem).parent.mkdir(parents=True, exist_ok=True)
                with open(target_mem, "w", encoding="utf-8") as f:
                    json.dump([], f)

        return {"ok": True, "status": self.get_status_payload()}

    def get_status_payload(self) -> Dict[str, Any]:
        scenarios = _load_scenarios_from_disk()
        meta = scenarios.get(self.current_scenario, {})
        fixes = get_applied_fixes()
        mems = get_memory_data()

        mcp_status = {
            "evidence": {"port": 8791, "online": _check_port_open(8791), "status": "ONLINE (SSE)" if _check_port_open(8791) else "OFFLINE"},
            "actions": {"port": 8792, "online": _check_port_open(8792), "status": "ONLINE (Bearer Auth)" if _check_port_open(8792) else "OFFLINE"},
            "intel": {"port": 8793, "online": _check_port_open(8793), "status": "ONLINE (Guardrails & Memory)" if _check_port_open(8793) else "OFFLINE"},
            "trueforge": {"port": 8790, "online": _check_port_open(8790), "status": "ONLINE (Harness & UI)" if _check_port_open(8790) else "OFFLINE"},
        }

        st = self.incident_state
        state_payload: Optional[Dict[str, Any]] = None
        if st:
            hypotheses = [
                {
                    "id": h.id,
                    "label": h.label,
                    "status": "ELIMINATED" if h.eliminated else ("SELECTED" if st.selected_root_cause and h.id == st.selected_root_cause.id else "CANDIDATE"),
                    "conf": f"{int(h.confidence * 100)}%",
                    "reason": h.elimination_reason or "; ".join(h.supporting_evidence) or h.summary,
                }
                for h in st.root_cause_hypotheses
            ]
            prop = st.proposed_remediation
            proposal_dict = None
            if prop:
                proposal_dict = {
                    "action_id": prop.action_id,
                    "action": prop.action,
                    "target": prop.target,
                    "change_id": prop.change_id,
                    "risk": prop.risk,
                    "description": prop.description,
                    "blast_radius": prop.blast_radius,
                    "rollback_plan": prop.rollback_plan,
                }
            sb_dict = None
            if st.sandbox_results:
                sb_dict = {
                    "status": st.sandbox_results.status,
                    "warnings": st.sandbox_results.warnings,
                    "failed_checks": st.sandbox_results.failed_checks,
                }
            exec_dict = None
            if st.execution_result:
                exec_dict = {
                    "operation_id": st.execution_result.operation_id,
                    "action": st.execution_result.action,
                    "target": st.execution_result.target,
                    "change_id": st.execution_result.change_id,
                    "status": st.execution_result.status,
                    "error": st.execution_result.error,
                }
            ver_dict = None
            if st.verification_result:
                ver_dict = {
                    "verdict": st.verification_result.verdict.value,
                    "metric_checked": st.verification_result.metric_checked,
                    "post_fix_value": st.verification_result.post_fix_value,
                    "threshold": st.verification_result.threshold,
                    "details": st.verification_result.details,
                }
            inc_dir = Path(INCIDENTS_DIR) / self.current_scenario
            report_text = ""
            if st.status == IncidentStatus.CLOSED and (inc_dir / "report.md").exists():
                report_text = (inc_dir / "report.md").read_text(encoding="utf-8")
            elif st.status == IncidentStatus.ESCALATED and (inc_dir / "escalation_summary.md").exists():
                report_text = (inc_dir / "escalation_summary.md").read_text(encoding="utf-8")

            state_payload = {
                "incident_id": st.incident_id,
                "status": st.status.value,
                "severity": st.severity,
                "confidence": st.confidence,
                "hypotheses": hypotheses,
                "evidence": [{"source": e.source, "timestamp": e.timestamp, "description": e.description, "corroborating": e.is_corroborating} for e in st.all_evidence],
                "missing_evidence": st.missing_evidence,
                "proposal": proposal_dict,
                "sandbox": sb_dict,
                "approval": {
                    "decision": st.approval_status.decision.value,
                    "approver": st.approval_status.approver,
                    "reason": st.approval_status.decision_reason,
                },
                "execution": exec_dict,
                "verification": ver_dict,
                "memory_context": st.memory_context,
                "escalation_reason": st.escalation_reason,
                "errors": st.errors,
                "timeline": [{"timestamp": t.timestamp, "status": t.status.value, "actor": t.actor, "description": t.event_description} for t in st.timeline],
                "report_text": report_text,
            }

        return {
            "status": st.status.value if st else "STANDBY",
            "current_scenario": self.current_scenario,
            "scenario_meta": meta,
            "step_index": self.step_index,
            "approval_status": st.approval_status.decision.value if st else "NONE",
            "status_message": self.status_message,
            "escalated": bool(st and st.status == IncidentStatus.ESCALATED),
            "escalation_reason": st.escalation_reason if st else None,
            "last_decision": self.last_decision,
            "last_decision_timestamp": self.last_decision_timestamp,
            "ledger_count": len(fixes),
            "memory_count": len(mems),
            "mcp_status": mcp_status,
            "incident_state": state_payload,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }


SESSION_MGR = BackendSessionManager()


def get_scenario_telemetry(scenario_name: str):
    """Reads metric telemetry curve points from metrics.csv, filtered by the scenario's primary metric."""
    inc_dir = Path(INCIDENTS_DIR) / scenario_name
    metrics_path = inc_dir / "metrics.csv"
    primary_metric = ""
    if (inc_dir / "alert.json").exists():
        try:
            primary_metric = load_alert_from_file(inc_dir / "alert.json").metric
        except Exception:
            primary_metric = ""

    points = []
    if metrics_path.exists():
        try:
            with open(metrics_path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    row_metric = row.get("metric", "")
                    if primary_metric and row_metric and row_metric != primary_metric:
                        continue
                    val = None
                    for col in ["value", "error_rate_pct", "5xx_rate_pct", "mem_used_pct", "latency_p99_ms"]:
                        if col in row and row[col]:
                            try:
                                val = float(row[col])
                                break
                            except ValueError:
                                pass
                    timestamp = row.get("timestamp", "")
                    if val is not None:
                        points.append({"time": timestamp[-9:-1] if timestamp.endswith("Z") else timestamp[-8:], "value": val})
        except Exception:
            pass
    return points


def get_scenario_logs(scenario_name: str, max_lines: int = 25):
    """Streams recent error/warn log lines from app.log with secret/PII redaction."""
    log_path = os.path.join(INCIDENTS_DIR, scenario_name, "app.log")
    err_tail: deque[str] = deque(maxlen=max_lines)
    all_tail: deque[str] = deque(maxlen=max_lines)
    if os.path.exists(log_path):
        try:
            with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    clean = sanitize_evidence_text(line.strip())
                    if not clean:
                        continue
                    all_tail.append(clean)
                    if "ERROR" in clean or "WARN" in clean or "FATAL" in clean or "Exception" in clean:
                        err_tail.append(clean)
        except Exception:
            pass
    return list(err_tail) if err_tail else list(all_tail)


def get_applied_fixes():
    """Reads applied_fixes.jsonl from get_fixes_log_path()."""
    fixes_file = get_fixes_log_path()
    records = []
    if fixes_file.exists():
        try:
            with fixes_file.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            records.append(json.loads(line))
                        except json.JSONDecodeError:
                            pass
        except Exception:
            pass
    return records


def get_memory_data():
    """Reads persistent incident memory via MemoryStore (respects MEMORY_STORE_PATH)."""
    env_path = os.environ.get("MEMORY_STORE_PATH", "").strip()
    target = env_path if env_path else MEMORY_FILE
    if os.path.exists(target):
        try:
            with open(target, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []
    return []


class IncidentDashboardHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        web_dir = os.path.join(ROOT_DIR, "web")
        super().__init__(*args, directory=web_dir, **kwargs)

    @staticmethod
    def _is_legacy_web_enabled() -> bool:
        return os.environ.get("AEGIS_ENABLE_LEGACY_WEB", "").strip() == "1"

    @staticmethod
    def _is_loopback_origin(origin: str) -> bool:
        parsed = urllib.parse.urlparse(origin.strip())
        return parsed.scheme in ("http", "https") and parsed.hostname in ("127.0.0.1", "localhost")

    def _authorize_legacy_session(self) -> Tuple[Optional[str], Optional[Tuple[int, str]]]:
        """Validate authenticated operator session cookie against SQLite operator_sessions."""
        cookie_header = self.headers.get("Cookie", "")
        jar: SimpleCookie = SimpleCookie()
        try:
            jar.load(cookie_header)
        except Exception:
            return None, (401, "Authentication required.")

        session_morsel = jar.get("aegis_session")
        session_token = session_morsel.value if session_morsel else ""
        if not session_token:
            return None, (401, "Authentication required.")

        db_path = Path(os.getenv("AEGIS_AUTH_DB_PATH", os.path.join(ROOT_DIR, "data", "auth", "operator_auth.sqlite3")))
        if not db_path.is_file():
            return None, (401, "Authentication required.")

        token_hash = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
        try:
            conn = sqlite3.connect(str(db_path), timeout=5)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT csrf_hash, expires_at FROM operator_sessions WHERE token_hash=?",
                (token_hash,),
            ).fetchone()
            conn.close()
        except Exception:
            return None, (401, "Authentication required.")

        if not row or float(row["expires_at"]) <= time.time():
            return None, (401, "Session is invalid or expired.")

        return str(row["csrf_hash"]), None

    def _authorize_legacy_post(self) -> Optional[Tuple[int, str]]:
        """Enforce same-origin, authenticated operator session, and CSRF token on opt-in legacy POSTs."""
        origin = self.headers.get("Origin", "").strip()
        if origin and not self._is_loopback_origin(origin):
            return 403, "Cross-origin request rejected."
        referer = self.headers.get("Referer", "").strip()
        if referer and not self._is_loopback_origin(referer):
            return 403, "Cross-origin referer rejected."

        expected_csrf_hash, auth_err = self._authorize_legacy_session()
        if auth_err is not None:
            return auth_err

        cookie_header = self.headers.get("Cookie", "")
        jar: SimpleCookie = SimpleCookie()
        jar.load(cookie_header)
        csrf_morsel = jar.get("aegis_csrf")
        csrf_cookie = csrf_morsel.value if csrf_morsel else ""
        csrf_header = self.headers.get("X-CSRF-Token", "").strip()

        if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
            return 403, "Invalid or missing CSRF token."
        csrf_hash = hashlib.sha256(csrf_cookie.encode("utf-8")).hexdigest()
        if not expected_csrf_hash or not hmac.compare_digest(csrf_hash, expected_csrf_hash):
            return 403, "Invalid or missing CSRF token."
        return None

    def end_headers(self):
        origin = self.headers.get("Origin", "").strip() if hasattr(self, "headers") and self.headers else ""
        if origin and self._is_loopback_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-CSRF-Token")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com; style-src 'self' 'unsafe-inline' https:; object-src 'none'; base-uri 'self'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path.startswith("/api/"):
            if not self._is_legacy_web_enabled():
                self.send_json_response(
                    {
                        "ok": False,
                        "error": "Legacy web server is obsolete and disabled by default (AEGIS_ENABLE_LEGACY_WEB=1 required).",
                    },
                    status=410,
                )
                return
            _, auth_error = self._authorize_legacy_session()
            if auth_error is not None:
                status_code, msg = auth_error
                self.send_json_response({"ok": False, "error": msg}, status=status_code)
                return

        if path == "/api/status":
            self.send_json_response(SESSION_MGR.get_status_payload())
        elif path == "/api/scenarios":
            scenarios = _load_scenarios_from_disk()
            self.send_json_response({"scenarios": [{"id": k, **v} for k, v in scenarios.items()]})
        elif path == "/api/scenario":
            scenario_id = query.get("id", [SESSION_MGR.current_scenario])[0]
            scenarios = _load_scenarios_from_disk()
            if scenario_id not in scenarios:
                scenario_id = "db_conn_leak"
            self.send_json_response({
                "scenario_id": scenario_id,
                "metadata": scenarios.get(scenario_id, {}),
                "telemetry": get_scenario_telemetry(scenario_id),
                "logs": get_scenario_logs(scenario_id, max_lines=20),
            })
        elif path == "/api/ledger":
            fixes = get_applied_fixes()
            self.send_json_response({"records": fixes, "count": len(fixes)})
        elif path == "/api/memory":
            mems = get_memory_data()
            self.send_json_response({"episodes": mems, "count": len(mems)})
        else:
            super().do_GET()

    def do_POST(self):
        try:
            drain_len = min(max(int(self.headers.get("Content-Length", 0) or 0), 0), 65536)
        except ValueError:
            drain_len = 0
        raw_body = self.rfile.read(drain_len) if drain_len > 0 else b""

        if not self._is_legacy_web_enabled():
            self.send_json_response(
                {
                    "ok": False,
                    "error": "Legacy web server is obsolete and disabled by default (AEGIS_ENABLE_LEGACY_WEB=1 required).",
                },
                status=410,
            )
            return

        auth_error = self._authorize_legacy_post()
        if auth_error is not None:
            status_code, msg = auth_error
            self.send_json_response({"ok": False, "error": msg}, status=status_code)
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = raw_body.decode("utf-8", errors="replace") if raw_body else "{}"
        try:
            data = json.loads(body)
        except Exception:
            data = {}

        if path == "/api/action":
            resp = self.handle_api_action(data)
            status_code = 200 if resp.get("ok") else 400
            self.send_json_response(resp, status=status_code)
        else:
            self.send_error(404, "Endpoint not found")

    def send_json_response(self, obj, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps(obj, indent=2).encode("utf-8"))

    def handle_api_action(self, data: Dict[str, Any]) -> Dict[str, Any]:
        action_type = data.get("type")
        scenario = data.get("scenario", SESSION_MGR.current_scenario)

        if action_type == "select_scenario":
            scenarios = _load_scenarios_from_disk()
            if scenario not in scenarios:
                return {"ok": False, "error": f"Unknown scenario '{scenario}'"}
            SESSION_MGR.current_scenario = scenario
            return {"ok": True, "status": SESSION_MGR.get_status_payload()}

        elif action_type == "trigger_incident":
            return SESSION_MGR.trigger(scenario)

        elif action_type in ("approve", "reject"):
            approver = str(data.get("approver", "Web-Operator"))[:64]
            reason = str(data.get("reason", ""))[:256]
            return SESSION_MGR.submit_decision(action_type, approver=approver, reason=reason)

        elif action_type == "set_step":
            SESSION_MGR.set_step(data.get("step", 0))
            return {"ok": True, "status": SESSION_MGR.get_status_payload()}

        elif action_type == "reset":
            return SESSION_MGR.reset()

        return {"ok": False, "error": f"Unknown action '{action_type}'"}


def run_server(port=8088):
    if os.environ.get("AEGIS_ENABLE_LEGACY_WEB", "").strip() != "1":
        raise RuntimeError(
            "Legacy web/server.py is obsolete and disabled by default. "
            "Use gateway/app.py instead, or set AEGIS_ENABLE_LEGACY_WEB=1 to opt in on 127.0.0.1 only."
        )
    server_address = ("127.0.0.1", port)
    httpd = HTTPServer(server_address, IncidentDashboardHandler)
    print(f"Incident Response Live Dashboard running at http://127.0.0.1:{port}/")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
        httpd.server_close()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8088
    run_server(port)
