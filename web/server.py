"""
Incident Response Agent — Live Monitoring & Dashboard Server
Runs on http://127.0.0.1:8088
Provides real-time REST API, step-by-step state tracking, and static web dashboard.
"""

import csv
import json
import os
import sys
import time
from datetime import datetime, timezone
from http.server import HTTPServer, SimpleHTTPRequestHandler
import urllib.parse

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATA_DIR = os.path.join(ROOT_DIR, "data")
INCIDENTS_DIR = os.path.join(DATA_DIR, "incidents")
MEMORY_FILE = os.path.join(ROOT_DIR, "memory", "memory.json")
BASELINE_MEMORY_FILE = os.path.join(ROOT_DIR, "memory", "baseline_memory.json")
APPLIED_FIXES_FILE = os.path.join(ROOT_DIR, "applied_fixes.jsonl")

# Live in-memory system state
STATE = {
    "status": "STANDBY",  # STANDBY, TRIGGERED, IN_PROGRESS, AWAITING_APPROVAL, EXECUTED, VERIFIED, ESCALATED
    "current_scenario": "db_conn_leak",
    "step_index": -1,  # -1: Standby, 0: Alert, 1: Triage, 2: Hypotheses, 3: Approval Checkpoint, 4: Executing, 5: Verified
    "approval_status": "NONE",  # NONE, WAITING_FOR_DECISION, APPROVED, REJECTED
    "last_decision": None,
    "last_decision_timestamp": None,
    "last_action_applied": None,
    "status_message": "Standby. Select a scenario and click 'Trigger Incident' to start.",
    "escalated": False,
    "escalation_reason": None,
}

SCENARIO_METADATA = {
    "db_conn_leak": {
        "id": "IR-001",
        "title": "DB Connection Pool Exhaustion",
        "service": "registration-api",
        "severity": "P1",
        "metric": "error_rate_pct",
        "trigger_val": 21.3,
        "recovered_val": 0.35,
        "threshold": 1.0,
        "alert_name": "registration-api-error-rate-high",
        "alert_desc": "University registration portal error rate 21.3% (normal <1%). Peak course registration period.",
        "action": "revert_config",
        "target": "CFG-204",
        "risk_level": "low",
        "blast_radius": "~2-5s transient reconnect during HikariPool refresh",
        "rollback_plan": "Re-apply CFG-204 if downstream DB exhibits unmanaged connection spikes",
        "memory_hint": "HIST-101: Approver previously approved revert_config; requested rolling drain window.",
        "guardrail_status": "PASSED (onset delta 120s <= 300s window)",
        "guardrail_ok": True,
        "hypotheses": [
            {"id": "H1", "label": "Config change reduced connection pool size", "status": "SELECTED", "conf": "98%", "reason": "Onset delta 120s <= 300s; HikariPool connection timeout exceptions dominant."},
            {"id": "H2", "label": "Bad code deploy introduced connection leak", "status": "ELIMINATED", "conf": "5%", "reason": "No code deployment in last 24 hours."},
            {"id": "H3", "label": "Traffic spike exceeding database capacity", "status": "ELIMINATED", "conf": "5%", "reason": "Request volume constant at 410 rpm (well within capacity)."},
            {"id": "H4", "label": "Downstream payment gateway outage", "status": "ELIMINATED", "conf": "5%", "reason": "Timeouts occurred after HikariPool exhaustion (cascading effect)."}
        ]
    },
    "bad_deploy": {
        "id": "IR-003",
        "title": "Bad Code Deploy (NullPointerException)",
        "service": "checkout-api",
        "severity": "P1",
        "metric": "5xx_rate_pct",
        "trigger_val": 15.2,
        "recovered_val": 0.20,
        "threshold": 1.0,
        "alert_name": "checkout-api-5xx-error-rate-high",
        "alert_desc": "Checkout API 5xx error rate spiked to 15.2% immediately following deployment DEPLOY-087. Latency p99 also jumped to 2400ms.",
        "action": "rollback_deploy",
        "target": "DEPLOY-087",
        "risk_level": "medium",
        "blast_radius": "~30-60s rolling restart of checkout pods",
        "rollback_plan": "Fast-forward to hotfix branch DEPLOY-088 if rollback corrupts active sessions",
        "memory_hint": "HIST-087: Prior deploy rollback recovered checkout-api in 45 seconds.",
        "guardrail_status": "PASSED (onset delta 180s <= 300s window)",
        "guardrail_ok": True,
        "hypotheses": [
            {"id": "H1", "label": "Bad code deploy causing NPE in CartService", "status": "SELECTED", "conf": "98%", "reason": "DEPLOY-087 deployed 3 min before error spike; CartService NPE in 94% of error traces."},
            {"id": "H2", "label": "Underlying database failure causing 5xx errors", "status": "ELIMINATED", "conf": "10%", "reason": "Database health check OK; zero query timeouts reported."},
            {"id": "H3", "label": "Config change broke checkout flow", "status": "ELIMINATED", "conf": "5%", "reason": "No config changes applied in the past 48 hours."},
            {"id": "H4", "label": "Traffic spike saturation", "status": "ELIMINATED", "conf": "5%", "reason": "Request volume constant at 320 rpm."}
        ]
    },
    "memory_leak": {
        "id": "IR-004",
        "title": "Memory Leak & GC Overhead",
        "service": "notification-service",
        "severity": "P2",
        "metric": "mem_used_pct",
        "trigger_val": 94.1,
        "recovered_val": 42.0,
        "threshold": 90.0,
        "alert_name": "notification-service-memory-critical",
        "alert_desc": "notification-service heap memory at 94.1%, GC overhead limit exceeded. Gradual memory growth observed since 14:30. OOM errors beginning.",
        "action": "restart_service",
        "target": "notification-service",
        "risk_level": "low",
        "blast_radius": "~30s transient delay for outgoing push notifications",
        "rollback_plan": "Restore backup replica pod if restart fails to initialize queue workers",
        "memory_hint": "HIST-042: Service restart flushes JVM heap; root heap dump scheduled.",
        "guardrail_status": "PASSED (gradual 90-min heap ascent without recent deploy)",
        "guardrail_ok": True,
        "hypotheses": [
            {"id": "H1", "label": "Application memory leak (unbounded heap / GC)", "status": "SELECTED", "conf": "88%", "reason": "OutOfMemoryError stack traces; steady 90-min linear heap ascent; GC pause > 4000ms."},
            {"id": "H2", "label": "Recent deploy introduced memory regression", "status": "ELIMINATED", "conf": "10%", "reason": "Last deploy was 22 hours prior; no recent deploy."},
            {"id": "H3", "label": "Traffic spike causing sudden OOM", "status": "ELIMINATED", "conf": "5%", "reason": "Queue consumption rate flat; gradual growth observed."},
            {"id": "H4", "label": "Host VM noisy neighbor", "status": "ELIMINATED", "conf": "5%", "reason": "Host memory capacity healthy; container cgroup limited."}
        ]
    },
    "decoy_deploy": {
        "id": "IR-005",
        "title": "Decoy Deploy (Advisory Guardrail Triggered)",
        "service": "checkout-api",
        "severity": "P1",
        "metric": "5xx_rate_pct",
        "trigger_val": 24.6,
        "recovered_val": 24.6,
        "threshold": 2.0,
        "alert_name": "checkout-api-high-error-rate",
        "alert_desc": "checkout-api 5xx error rate spiked to 24.6% (threshold 2.0%). Customer orders failing during final payment validation step.",
        "action": "rollback_deploy (SUSPECT)",
        "target": "DEPLOY-088",
        "risk_level": "high",
        "blast_radius": "High risk of unnecessary downtime: deploy is unrelated to outage",
        "rollback_plan": "Escalate to senior on-call engineer immediately",
        "memory_hint": "GUARDRAIL ADVISORY: Change preceded error by 4955s (~83 min > 300s window).",
        "guardrail_status": "TRIPPED ADVISORY: Change preceded first error by 4955s (~83m > 300s)",
        "guardrail_ok": False,
        "hypotheses": [
            {"id": "H1", "label": "Recent deploy DEPLOY-088 caused 5xx errors", "status": "REJECTED_BY_GUARDRAIL", "conf": "35%", "reason": "Failed causal onset check: change preceded error by 4955s (83m > 300s window)."},
            {"id": "H2", "label": "Upstream payment gateway timeout", "status": "SELECTED", "conf": "92%", "reason": "Correlated error timestamps align with external provider outage."},
            {"id": "H3", "label": "Database connection saturation", "status": "ELIMINATED", "conf": "5%", "reason": "DB connections healthy at 12% capacity."},
            {"id": "H4", "label": "Pod OOM crash loop", "status": "ELIMINATED", "conf": "5%", "reason": "Container memory stable at 45%."}
        ]
    },
    "retry_path": {
        "id": "IR-006",
        "title": "Recurrent DB Pool Saturation (Elective Rush)",
        "service": "registration-api",
        "severity": "P1",
        "metric": "error_rate_pct",
        "trigger_val": 22.4,
        "recovered_val": 0.35,
        "threshold": 1.0,
        "alert_name": "registration-api-db-pool-exhausted",
        "alert_desc": "Registration portal error rate spiked to 22.4% with database connection timeouts during elective enrolment rush.",
        "action": "revert_config",
        "target": "CFG-208",
        "risk_level": "low",
        "blast_radius": "~2-5s transient reconnect during pool refresh",
        "rollback_plan": "Re-apply CFG-208 if downstream DB exhibits unmanaged connection spikes",
        "memory_hint": "HIST-101: Approver previously approved revert_config; requested rolling drain window.",
        "guardrail_status": "PASSED (onset delta 140s <= 300s window)",
        "guardrail_ok": True,
        "hypotheses": [
            {"id": "H1", "label": "Exponential retry storm amplifying downstream saturation", "status": "SELECTED", "conf": "95%", "reason": "Retry amplification factor 4.8x detected on downstream timeouts."},
            {"id": "H2", "label": "Database slow query lock", "status": "ELIMINATED", "conf": "10%", "reason": "DB lock wait time under 5ms."},
            {"id": "H3", "label": "Recent code deploy regression", "status": "ELIMINATED", "conf": "5%", "reason": "Zero deploys in past 72 hours."},
            {"id": "H4", "label": "Host network interface packet loss", "status": "ELIMINATED", "conf": "5%", "reason": "NIC packet drop rate 0.00%."}
        ]
    }
}


def get_scenario_telemetry(scenario_name):
    """Reads metric telemetry curve points from metrics.csv."""
    metrics_path = os.path.join(INCIDENTS_DIR, scenario_name, "metrics.csv")
    points = []
    if os.path.exists(metrics_path):
        try:
            with open(metrics_path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    val = None
                    for col in ["error_rate_pct", "5xx_rate_pct", "mem_used_pct", "latency_p99_ms", "value"]:
                        if col in row and row[col]:
                            try:
                                val = float(row[col])
                                break
                            except ValueError:
                                pass
                    timestamp = row.get("timestamp", "")
                    if val is not None:
                        points.append({"time": timestamp[-8:], "value": val})
        except Exception:
            pass
    if not points:
        meta = SCENARIO_METADATA.get(scenario_name, SCENARIO_METADATA["db_conn_leak"])
        base = 0.3
        peak = meta["trigger_val"]
        rec = meta["recovered_val"]
        curve_vals = [base, base, base * 1.2, base * 1.5, peak * 0.3, peak * 0.7, peak, peak * 0.98, peak * 0.95]
        if STATE["step_index"] >= 5 and STATE["approval_status"] == "APPROVED":
            curve_vals.extend([peak * 0.4, peak * 0.1, rec, rec])
        points = [{"time": f"09:{i*2:02d}", "value": v} for i, v in enumerate(curve_vals)]
    return points


def get_scenario_logs(scenario_name, max_lines=25):
    """Reads recent error logs from app.log."""
    log_path = os.path.join(INCIDENTS_DIR, scenario_name, "app.log")
    lines = []
    if os.path.exists(log_path):
        try:
            with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                all_lines = f.readlines()
                err_lines = [l.strip() for l in all_lines if "ERROR" in l or "WARN" in l or "FATAL" in l or "Exception" in l]
                if err_lines:
                    lines = err_lines[-max_lines:]
                else:
                    lines = [l.strip() for l in all_lines[-max_lines:]]
        except Exception:
            pass
    return lines


def get_applied_fixes():
    """Reads applied_fixes.jsonl."""
    records = []
    if os.path.exists(APPLIED_FIXES_FILE):
        try:
            with open(APPLIED_FIXES_FILE, "r", encoding="utf-8") as f:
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
    """Reads memory/memory.json."""
    if os.path.exists(MEMORY_FILE):
        try:
            with open(MEMORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []


class IncidentDashboardHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        web_dir = os.path.join(ROOT_DIR, "web")
        super().__init__(*args, directory=web_dir, **kwargs)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path == "/api/status":
            self.send_json_response(self.handle_api_status())
        elif path == "/api/scenarios":
            self.send_json_response(self.handle_api_scenarios())
        elif path == "/api/scenario":
            scenario_id = query.get("id", [STATE["current_scenario"]])[0]
            self.send_json_response(self.handle_api_scenario(scenario_id))
        elif path == "/api/ledger":
            self.send_json_response({"records": get_applied_fixes(), "count": len(get_applied_fixes())})
        elif path == "/api/memory":
            self.send_json_response({"episodes": get_memory_data(), "count": len(get_memory_data())})
        else:
            super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length).decode("utf-8") if content_length > 0 else "{}"
        try:
            data = json.loads(body)
        except Exception:
            data = {}

        if path == "/api/action":
            resp = self.handle_api_action(data)
            self.send_json_response(resp)
        else:
            self.send_error(404, "Endpoint not found")

    def send_json_response(self, obj, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps(obj, indent=2).encode("utf-8"))

    def handle_api_status(self):
        fixes = get_applied_fixes()
        mems = get_memory_data()
        meta = SCENARIO_METADATA.get(STATE["current_scenario"], SCENARIO_METADATA["db_conn_leak"])

        step_names = [
            "Alert Ingestion",
            "Parallel Triage (Scan)",
            "Evidence Fusion & Hypotheses",
            "Human Approval Gate",
            "MCP Remediation Execution",
            "Verification & Report"
        ]
        step_name = "Standby (Ready to Trigger)" if STATE["step_index"] < 0 else step_names[min(STATE["step_index"], 5)]

        mcp_status = {
            "evidence": {"port": 8791, "status": "ONLINE (SSE)"},
            "actions": {"port": 8792, "status": "ONLINE (Bearer Auth)"},
            "intel": {"port": 8793, "status": "ONLINE (Guardrails & Memory)"},
            "trueforge": {"port": 8790, "status": "ONLINE (Harness & UI)"}
        }

        return {
            "status": STATE["status"],
            "current_scenario": STATE["current_scenario"],
            "scenario_meta": meta,
            "step_index": STATE["step_index"],
            "step_name": step_name,
            "approval_status": STATE["approval_status"],
            "status_message": STATE["status_message"],
            "escalated": STATE["escalated"],
            "escalation_reason": STATE["escalation_reason"],
            "last_decision": STATE["last_decision"],
            "last_decision_timestamp": STATE["last_decision_timestamp"],
            "ledger_count": len(fixes),
            "memory_count": len(mems),
            "mcp_status": mcp_status,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }

    def handle_api_scenarios(self):
        return {
            "scenarios": [
                {"id": k, **v} for k, v in SCENARIO_METADATA.items()
            ]
        }

    def handle_api_scenario(self, scenario_id):
        if scenario_id not in SCENARIO_METADATA:
            scenario_id = "db_conn_leak"
        meta = SCENARIO_METADATA[scenario_id]
        telemetry = get_scenario_telemetry(scenario_id)
        logs = get_scenario_logs(scenario_id, max_lines=20)
        return {
            "scenario_id": scenario_id,
            "metadata": meta,
            "telemetry": telemetry,
            "logs": logs
        }

    def handle_api_action(self, data):
        action_type = data.get("type")
        scenario = data.get("scenario", STATE["current_scenario"])

        if action_type == "select_scenario":
            if scenario in SCENARIO_METADATA:
                STATE["current_scenario"] = scenario
                STATE["status"] = "STANDBY"
                STATE["step_index"] = -1
                STATE["approval_status"] = "NONE"
                STATE["escalated"] = False
                STATE["status_message"] = f"Selected {scenario}. Ready to trigger."
            return {"ok": True, "state": STATE}

        elif action_type == "trigger_incident":
            if scenario in SCENARIO_METADATA:
                STATE["current_scenario"] = scenario
            meta = SCENARIO_METADATA[STATE["current_scenario"]]
            STATE["status"] = "TRIGGERED"
            STATE["step_index"] = 0  # Step 1: Alert Ingestion
            STATE["approval_status"] = "NONE"
            STATE["escalated"] = False
            STATE["escalation_reason"] = None
            STATE["status_message"] = f"ALERT RECEIVED: {meta['alert_name']} on {meta['service']} (metric: {meta['trigger_val']})."
            return {"ok": True, "state": STATE}

        elif action_type == "next_step":
            if STATE["step_index"] < 0:
                STATE["step_index"] = 0
            elif STATE["step_index"] < 3:
                STATE["step_index"] += 1
            elif STATE["step_index"] == 3:
                # Can only advance past Step 3 if approved or rejected
                if STATE["approval_status"] == "APPROVED":
                    STATE["step_index"] = 4
                elif STATE["approval_status"] == "REJECTED":
                    pass  # stays escalated
            elif STATE["step_index"] == 4:
                STATE["step_index"] = 5
            return {"ok": True, "state": STATE}

        elif action_type == "prev_step":
            if STATE["step_index"] > 0:
                STATE["step_index"] -= 1
            return {"ok": True, "state": STATE}

        elif action_type == "set_step":
            new_step = max(-1, min(5, int(data.get("step", 0))))
            STATE["step_index"] = new_step
            return {"ok": True, "state": STATE}

        elif action_type == "approve":
            meta = SCENARIO_METADATA.get(STATE["current_scenario"], SCENARIO_METADATA["db_conn_leak"])
            STATE["approval_status"] = "APPROVED"
            STATE["step_index"] = 5  # Advanced to verified
            STATE["status"] = "VERIFIED"
            STATE["last_decision"] = "APPROVE"
            STATE["last_decision_timestamp"] = datetime.now(timezone.utc).isoformat()
            STATE["status_message"] = f"Remediation APPROVED! Executed {meta['action']} on {meta['target']}. Full recovery verified."

            # Append to applied_fixes.jsonl
            fix_record = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "scenario": STATE["current_scenario"],
                "incident_id": meta["id"],
                "action": meta["action"],
                "target": meta["target"],
                "status": "success",
                "verified_metric": meta["recovered_val"],
                "notes": f"Executed via Actions MCP (Port 8792) under Human Approval Gate."
            }
            with open(APPLIED_FIXES_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(fix_record) + "\n")

            return {"ok": True, "state": STATE, "fix_record": fix_record}

        elif action_type == "reject":
            meta = SCENARIO_METADATA.get(STATE["current_scenario"], SCENARIO_METADATA["db_conn_leak"])
            STATE["approval_status"] = "REJECTED"
            STATE["status"] = "ESCALATED"
            STATE["escalated"] = True
            STATE["escalation_reason"] = "Remediation rejected by human approver. Zero fixes dispatched. Ledger untouched."
            STATE["last_decision"] = "REJECT"
            STATE["last_decision_timestamp"] = datetime.now(timezone.utc).isoformat()
            STATE["status_message"] = f"REJECTED: Execution halted. Zero ledger writes. Escalation brief sent to on-call engineer."
            return {"ok": True, "state": STATE}

        elif action_type == "reset":
            STATE["status"] = "STANDBY"
            STATE["step_index"] = -1
            STATE["approval_status"] = "NONE"
            STATE["escalated"] = False
            STATE["escalation_reason"] = None
            STATE["status_message"] = "Demo state reset to standby. Ready to trigger."

            # Clear applied_fixes.jsonl
            with open(APPLIED_FIXES_FILE, "w", encoding="utf-8") as f:
                pass

            # Restore baseline memory
            if os.path.exists(BASELINE_MEMORY_FILE):
                with open(BASELINE_MEMORY_FILE, "r", encoding="utf-8") as f:
                    base_data = f.read()
                with open(MEMORY_FILE, "w", encoding="utf-8") as f:
                    f.write(base_data)

            return {"ok": True, "state": STATE}

        return {"ok": False, "error": f"Unknown action {action_type}"}


def run_server(port=8088):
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
