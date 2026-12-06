"""Regression and concurrency tests for Hackathon Readiness Remediation."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from gateway.app import GatewayController, create_app
from gateway.services.trueforge_adapter import TrueForgePausedProposal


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


if __name__ == "__main__":
    unittest.main()
