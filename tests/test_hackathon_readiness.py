"""Regression and concurrency tests for Hackathon Readiness Remediation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from gateway.app import GatewayController, create_app
from incident_intel_server import recall_similar_incidents
from gateway.services.trueforge_adapter import (
    TrueForgePausedProposal,
    TrueForgeVerificationResult,
    VerificationOutcome,
)


class TestHackathonReadiness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis_ready_")
        self.tmp_dir = Path(self._tmp.name)
        self.env_patcher = mock.patch.dict(
            os.environ,
            {
                "AEGIS_EXECUTION_MODE": "trueforge",
                "AEGIS_OPERATOR_USERNAME": "sec-operator",
                "AEGIS_OPERATOR_PASSWORD": "ValidOperatorPassword!245",
                "AEGIS_AUTH_DB_PATH": str(self.tmp_dir / "auth.sqlite3"),
                "GATEWAY_DB_PATH": str(self.tmp_dir / "gw.db"),
                "APPLIED_FIXES_PATH": str(self.tmp_dir / "fixes.jsonl"),
                "VALIDATIONS_PATH": str(self.tmp_dir / "validations.jsonl"),
                "APPROVAL_STORE_PATH": str(self.tmp_dir / "approvals.db"),
                "MEMORY_STORE_PATH": str(self.tmp_dir / "memory.json"),
                "AEGIS_BUDGET_DB_PATH": str(self.tmp_dir / "budget.sqlite3"),
                "ENFORCE_VALIDATION": "1",
                "ENFORCE_APPROVAL": "1",
                "PRODUCTION_MODE": "0",
            },
            clear=False,
        )
        self.env_patcher.start()

    def tearDown(self) -> None:
        self.env_patcher.stop()
        self._tmp.cleanup()

    def _login_headers(self, client: TestClient) -> dict[str, str]:
        r = client.post(
            "/api/auth/login",
            json={"username": "sec-operator", "password": "ValidOperatorPassword!245"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        return {"X-CSRF-Token": client.cookies.get("aegis_csrf", "")}

    def test_item1_trueforge_rejection_generates_and_persists_escalation_summary(self) -> None:
        """Item 1: Rejecting TrueForge approval must transition to ESCALATED, write & persist escalation summary, and emit event."""
        app = create_app()
        ctrl = app.state.controller
        client = TestClient(app)
        headers = self._login_headers(client)

        emitted_events: list[tuple[str, dict]] = []
        orig_emit = ctrl._emit

        def capture_emit(event_type: str, payload: dict) -> None:
            emitted_events.append((event_type, dict(payload)))
            orig_emit(event_type, payload)

        def fake_start(adapter_self, alert_payload, agent_name="incident-orchestrator"):
            inc_id = alert_payload["incident_id"]
            return TrueForgePausedProposal(
                session_id=f"sess-{inc_id}",
                turn_id=f"turn-{inc_id}",
                tool_call_id=f"tc-{inc_id}",
                thread_id="main",
                agent_id="agent-1",
                tool_name="apply_fix",
                incident_id=inc_id,
                proposal_id=f"PROP-{inc_id}-1",
                action="rollback_deploy",
                target="checkout-api",
                change_id="DEPLOY-087",
                reason="Rollback bad deploy DEPLOY-087",
                executed_tools=["search_logs", "query_metrics", "get_deploy_history"],
                investigation_artifacts={
                    "search_logs": {
                        "success": True,
                        "total_errors": 42,
                        "top_error": "HTTP 502 burst after DEPLOY-087",
                    },
                    "hypotheses": [
                        {"id": "H1", "label": "bad_deploy", "confidence": 0.91, "eliminated": False}
                    ],
                },
            )

        with (
            mock.patch.object(ctrl, "_emit", side_effect=capture_emit),
            mock.patch("gateway.services.trueforge_adapter.TrueForgeAdapter.start_incident_turn", new=fake_start),
            mock.patch("gateway.services.trueforge_adapter.TrueForgeAdapter.submit_tool_approval", return_value="done"),
        ):
            r_trig = client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=headers)
            self.assertEqual(r_trig.status_code, 200, r_trig.text)
            inc_id = r_trig.json()["id"]

            apprs = client.get("/api/approvals").json().get("items") or client.get("/api/approvals").json().get("approvals", [])
            apr_id = [a for a in apprs if a["incident_id"] == inc_id and a["status"] == "pending"][0]["approval_id"]

            rejection_reason = "Production change freeze active until 18:00 UTC"
            r_rej = client.post(
                f"/api/approvals/{apr_id}/decision",
                json={"decision": "reject", "approver": "sec-operator", "reason": rejection_reason},
                headers=headers,
            )
            self.assertEqual(r_rej.status_code, 200, r_rej.text)

            detail = client.get(f"/api/incidents/{inc_id}").json()
            self.assertEqual(detail["status"], "escalated")
            report_text = detail.get("report_text") or ""
            self.assertIn("INCIDENT ESCALATION BRIEF", report_text)
            self.assertIn(rejection_reason, report_text)
            self.assertIn("HTTP 502 burst after DEPLOY-087", report_text)

            # Event emitted with escalated status
            self.assertTrue(
                any(
                    ev_type == "incident.updated" and payload.get("incident_id") == inc_id and payload.get("status") == "escalated"
                    for ev_type, payload in emitted_events
                ),
                f"Expected escalated incident.updated event, got {emitted_events}",
            )

            # Persisted in SQLite across controller reload
            reloaded = GatewayController()
            reloaded_detail = reloaded.get_incident_detail(inc_id)
            self.assertEqual(reloaded_detail["status"], "escalated")
            self.assertIn(rejection_reason, reloaded_detail.get("report_text") or "")

    def test_item2_concurrent_replan_cannot_exceed_max_retries_or_duplicate_turns(self) -> None:
        """Item 2: Concurrent replan requests must allow at most 1 turn, preserve max_retries, and require approval."""
        app = create_app()
        ctrl = app.state.controller
        client = TestClient(app)
        headers = self._login_headers(client)

        def fake_start(adapter_self, alert_payload, agent_name="incident-orchestrator"):
            inc_id = alert_payload["incident_id"]
            return TrueForgePausedProposal(
                session_id=f"sess-{inc_id}",
                turn_id=f"turn-{inc_id}",
                tool_call_id=f"tc-{inc_id}",
                thread_id="main",
                agent_id="agent-1",
                tool_name="apply_fix",
                incident_id=inc_id,
                proposal_id=f"PROP-{inc_id}-1",
                action="rollback_deploy",
                target="checkout-api",
                change_id="DEPLOY-087",
                reason="Rollback DEPLOY-087",
                executed_tools=["search_logs", "query_metrics", "get_deploy_history"],
                investigation_artifacts={},
            )

        replan_calls: list[int] = []
        replan_lock = threading.Lock()

        def fake_replan(adapter_self, session_id, incident_id, failed_proposal_id, failed_action, verification_details, attempt_number=2):
            time.sleep(0.15)
            with replan_lock:
                replan_calls.append(attempt_number)
                n = len(replan_calls)
            return TrueForgePausedProposal(
                session_id=session_id,
                turn_id=f"turn-replan-{n}",
                tool_call_id=f"tc-replan-{n}",
                thread_id="main",
                agent_id="agent-1",
                tool_name="apply_fix",
                incident_id=incident_id,
                proposal_id=f"PROP-{incident_id}-R{n}",
                action="restart_service",
                target="checkout-api",
                change_id="",
                reason="Restart checkout-api after rollback failed",
                executed_tools=["rank_root_causes", "validate_proposal"],
                investigation_artifacts={},
            )

        with (
            mock.patch("gateway.services.trueforge_adapter.TrueForgeAdapter.start_incident_turn", new=fake_start),
            mock.patch("gateway.services.trueforge_adapter.TrueForgeAdapter.submit_tool_approval", return_value="done"),
            mock.patch(
                "gateway.services.trueforge_adapter.TrueForgeAdapter.execute_approved_fix_via_mcp",
                return_value={"status": "simulated_applied", "operation_id": "op-fail-1"},
            ),
            mock.patch(
                "gateway.services.trueforge_adapter.TrueForgeAdapter.run_verification_followup_turn",
                return_value=TrueForgeVerificationResult(
                    outcome=VerificationOutcome.VERIFIED_FAILED,
                    turn_id="turn-verify-fail",
                    turn_status="done",
                    verdict="not_recovered",
                    metric_checked="5xx_rate_pct",
                    post_fix_value=7.5,
                    threshold=2.0,
                    reasoning="5xx remained high after rollback",
                ),
            ),
            mock.patch("gateway.services.trueforge_adapter.TrueForgeAdapter.run_replan_turn", new=fake_replan),
        ):
            r_trig = client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=headers)
            self.assertEqual(r_trig.status_code, 200, r_trig.text)
            inc_id = r_trig.json()["id"]

            apprs = client.get("/api/approvals").json().get("items") or client.get("/api/approvals").json().get("approvals", [])
            apr_id = [a for a in apprs if a["incident_id"] == inc_id and a["status"] == "pending"][0]["approval_id"]
            r_app = client.post(
                f"/api/approvals/{apr_id}/decision",
                json={"decision": "approve", "approver": "sec-operator", "reason": "Try rollback"},
                headers=headers,
            )
            self.assertEqual(r_app.status_code, 200, r_app.text)
            self.assertEqual(ctrl.sessions[inc_id].status.value, "NOT_RECOVERED")

            statuses: list[int] = []
            st_lock = threading.Lock()
            barrier = threading.Barrier(4)

            def fire_replan() -> None:
                barrier.wait(timeout=5)
                resp = client.post(f"/api/incidents/{inc_id}/replan", headers=headers)
                with st_lock:
                    statuses.append(resp.status_code)

            threads = [threading.Thread(target=fire_replan) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15)

            self.assertEqual(len(statuses), 4)
            self.assertEqual(statuses.count(200), 1, f"Expected exactly 1 replan 200, got {statuses}")
            self.assertEqual(statuses.count(409), 3, f"Expected 3 conflict 409 rejections, got {statuses}")
            self.assertEqual(len(replan_calls), 1, f"Expected 1 replan turn, got {replan_calls}")

            st = ctrl.sessions[inc_id]
            self.assertLessEqual(st.retry_count, st.max_retries)
            self.assertEqual(st.retry_count, 1)
            self.assertEqual(st.status.value, "AWAITING_HUMAN_APPROVAL")
            self.assertIsNotNone(st.proposed_remediation)
            self.assertTrue(st.proposed_remediation.requires_approval)
            pending_apprs = [a for a in ctrl.approvals.values() if a["incident_id"] == inc_id and a["status"] == "pending"]
            self.assertEqual(len(pending_apprs), 1)

    def test_item3_seed_verified_memory_cli_and_repeat_acceleration(self) -> None:
        """Item 3: seed_verified_memory.py CLI must run standalone and produce verified provenance for repeat acceleration."""
        mem_path = self.tmp_dir / "seeded_memory.json"
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        repo_root = Path(__file__).resolve().parents[1]
        proc = subprocess.run(
            [sys.executable, str(repo_root / "scripts" / "dev" / "seed_verified_memory.py"), "--output", str(mem_path)],
            cwd=str(self.tmp_dir),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, f"seed_verified_memory.py failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        records = json.loads(mem_path.read_text(encoding="utf-8"))
        self.assertEqual(len(records), 5)
        self.assertTrue(all(r.get("verified") is True and isinstance(r.get("provenance"), dict) for r in records))

        with mock.patch.dict(os.environ, {"MEMORY_STORE_PATH": str(mem_path)}):
            recalled = recall_similar_incidents(
                incident_id="db_conn_leak_repeat",
                service="registration-api",
                symptoms="HikariPool-1 connection timeout after pool config change",
            )
        self.assertTrue(recalled.get("match_found"))
        self.assertTrue(recalled.get("trusted_provenance"))
        self.assertIsNotNone(recalled.get("fast_path_hint"))
        self.assertEqual(recalled["fast_path_hint"].get("preferred_action"), "revert_config")


if __name__ == "__main__":
    unittest.main()
