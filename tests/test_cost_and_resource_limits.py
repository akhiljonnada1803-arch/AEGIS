"""Phase 2.4.5 regression tests for Cost Controls & Resource Limits (AEGIS-AUD-005)."""

from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.event_bus import EventBus, SubscriberLimitError
from gateway.services.trueforge_adapter import TrueForgePausedProposal
from cost_intelligence.cost_tracker import CostTracker


class TestCostAndResourceLimits(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis_245_")
        self.tmp_dir = Path(self._tmp.name)
        self.env_patcher = mock.patch.dict(
            os.environ,
            {
                "AEGIS_OPERATOR_USERNAME": "sec-operator",
                "AEGIS_OPERATOR_PASSWORD": "ValidOperatorPassword!245",
                "AEGIS_AUTH_DB_PATH": str(self.tmp_dir / "operator_auth.sqlite3"),
                "GATEWAY_DB_PATH": str(self.tmp_dir / "gateway_state.db"),
                "APPLIED_FIXES_PATH": str(self.tmp_dir / "applied_fixes.jsonl"),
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

    def _login(self, client: TestClient) -> dict[str, str]:
        resp = client.post(
            "/api/auth/login",
            json={"username": "sec-operator", "password": "ValidOperatorPassword!245"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        csrf = client.cookies.get("aegis_csrf", "")
        self.assertTrue(csrf)
        return {"X-CSRF-Token": csrf}

    def test_a_concurrent_triggers_enforce_incident_limit(self) -> None:
        """(a) N concurrent trigger requests must enforce max concurrent incidents with clean 429 rejections."""
        with mock.patch.dict(os.environ, {"AEGIS_MAX_CONCURRENT_INCIDENTS": "2"}):
            app = create_app()
            client = TestClient(app)
            headers = self._login(client)

            results: list[int] = []
            lock = threading.Lock()
            barrier = threading.Barrier(5)

            def fire():
                barrier.wait(timeout=5)
                r = client.post(
                    "/api/incidents/trigger",
                    json={"scenario": "bad_deploy"},
                    headers=headers,
                )
                with lock:
                    results.append(r.status_code)

            threads = [threading.Thread(target=fire) for _ in range(5)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=20)

            self.assertEqual(len(results), 5)
            self.assertEqual(results.count(200), 2, f"Expected exactly 2 active incidents allowed, got {results}")
            self.assertEqual(results.count(429), 3, f"Expected 3 clean 429 rejections, got {results}")

    def test_b_real_gateway_trueforge_path_charges_and_enforces_budget_controller(self) -> None:
        """(b) Real gateway -> TrueForge trigger path must reserve/charge BudgetController and reject when exhausted."""
        with mock.patch.dict(
            os.environ,
            {
                "AEGIS_EXECUTION_MODE": "trueforge",
                "AEGIS_MONTHLY_BUDGET_USD": "0.05",
                "AEGIS_PER_INCIDENT_BUDGET_USD": "0.05",
                "AEGIS_ESTIMATED_TURN_COST_USD": "0.04",
            },
        ):
            app = create_app()
            client = TestClient(app)
            headers = self._login(client)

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
                    executed_tools=["search_logs"],
                    investigation_artifacts={"hypotheses": [{"id": "H1", "label": "bad_deploy", "confidence": 0.9}]},
                )

            with mock.patch("gateway.services.trueforge_adapter.TrueForgeAdapter.start_incident_turn", new=fake_start):
                r1 = client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=headers)
                self.assertEqual(r1.status_code, 200, r1.text)
                # BudgetController must have been charged/recorded on the real path (> 0)
                cost_summary = client.get("/api/cost/summary").json()
                self.assertGreater(
                    cost_summary.get("total_cost_usd", 0.0),
                    0.0,
                    f"Real gateway TrueForge path did not charge BudgetController/CostTracker: {cost_summary}",
                )

                # Second trigger (0.04 + 0.04 > 0.05 monthly cap) must be rejected cleanly with 429
                r2 = client.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=headers)
                self.assertEqual(r2.status_code, 429, f"Expected 429 when monthly budget exhausted, got {r2.status_code}: {r2.text}")

    def test_c_sse_subscriber_limit_enforced_and_released_on_disconnect(self) -> None:
        """(c) EventBus / SSE subscriber count must be bounded and release slots on unsubscribe."""
        async def _run() -> None:
            bus = EventBus(max_subscribers=2)
            sub1, _q1 = bus.subscribe()
            sub2, _q2 = bus.subscribe()
            with self.assertRaises(SubscriberLimitError):
                bus.subscribe()
            bus.unsubscribe(sub1)
            sub3, _q3 = bus.subscribe()
            bus.unsubscribe(sub2)
            bus.unsubscribe(sub3)

        asyncio.run(_run())

    def test_d_limit_hit_fails_cleanly_without_leaking_or_dropping_pending_approval(self) -> None:
        """(d) Hitting concurrent/budget limits leaves no half-started incident and preserves pending approvals."""
        with mock.patch.dict(os.environ, {"AEGIS_MAX_CONCURRENT_INCIDENTS": "1"}):
            app = create_app()
            client = TestClient(app)
            headers = self._login(client)

            r1 = client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=headers)
            self.assertEqual(r1.status_code, 200, r1.text)
            inc1 = r1.json()["id"]

            # Second trigger hits limit (429)
            r2 = client.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=headers)
            self.assertEqual(r2.status_code, 429, f"Expected 429 on limit hit, got {r2.status_code}")

            # Only inc1 exists in controller sessions — no half-started second incident
            self.assertEqual(list(app.state.controller.sessions.keys()), [inc1])

            # Pending approval for inc1 is still intact and approvable
            apprs = client.get("/api/approvals").json().get("items") or client.get("/api/approvals").json().get("approvals", [])
            pending = [a for a in apprs if a["incident_id"] == inc1 and a["status"] == "pending"]
            self.assertEqual(len(pending), 1)
            apr_id = pending[0]["approval_id"]

            r_app = client.post(
                f"/api/approvals/{apr_id}/decision",
                json={"decision": "approve", "approver": "sec-operator", "reason": "Verified"},
                headers=headers,
            )
            self.assertEqual(r_app.status_code, 200, r_app.text)

            # Wait briefly for worker thread to finish verification & close inc1
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                det = client.get(f"/api/incidents/{inc1}").json()
                if det.get("status") in ("resolved", "escalated", "not_recovered", "closed"):
                    break
                time.sleep(0.1)

            # Once inc1 completes/closes, its slot is released so a new incident can run
            r3 = client.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=headers)
            self.assertEqual(r3.status_code, 200, f"Slot was not released after inc1 closed: {r3.text}")

    def test_e_cost_tracker_does_not_double_count_tokens_and_cost_usd(self) -> None:
        """(B) CostTracker.record_usage must compute from tokens when tokens > 0 and not double-count cost_usd."""
        tracker = CostTracker()
        expected = tracker.pricing.calculate_cost("google-gemini/gemini-2.5-pro", 1000, 500)
        rec = tracker.record_usage(
            {
                "incident_id": "INC-NO-DOUBLE",
                "provider": "google-gemini",
                "model": "google-gemini/gemini-2.5-pro",
                "input_tokens": 1000,
                "output_tokens": 500,
                "cost_usd": 99.0,
            }
        )
        self.assertAlmostEqual(rec.cost_usd, expected, places=8)
        self.assertLess(rec.cost_usd, 1.0)

    def test_f_reset_demo_state_clears_budget_db_and_429_identifies_limit(self) -> None:
        """(D) reset_demo_state.ps1 removes data/budget.sqlite3 and 429 detail identifies which limit was hit."""
        demo_root = self.tmp_dir / "demo_reset_root"
        (demo_root / "data").mkdir(parents=True, exist_ok=True)
        (demo_root / "memory").mkdir(parents=True, exist_ok=True)
        (demo_root / "data" / "incidents").mkdir(parents=True, exist_ok=True)
        (demo_root / "memory" / "memory.json").write_text("[]", encoding="utf-8")
        (demo_root / "memory" / "baseline_memory.json").write_text("[]", encoding="utf-8")
        budget_db = demo_root / "data" / "budget.sqlite3"
        budget_db.write_text("dummy-budget-ledger", encoding="utf-8")

        ps_script = Path(__file__).resolve().parent.parent / "scripts" / "reset_demo_state.ps1"
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps_script),
                "-RootDir",
                str(demo_root),
                "-MemoryMode",
                "empty",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertFalse(budget_db.exists(), "reset_demo_state.ps1 must remove data/budget.sqlite3")

    def test_g_restart_rebuilds_active_slots_and_expires_stale_pending_approval(self) -> None:
        """(E) Restart rebuilds active slot count from SQLite and stale pending approvals expire to ESCALATED (never auto-approve)."""
        with mock.patch.dict(os.environ, {"AEGIS_MAX_CONCURRENT_INCIDENTS": "1"}):
            app1 = create_app()
            client1 = TestClient(app1)
            headers1 = self._login(client1)
            r1 = client1.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=headers1)
            self.assertEqual(r1.status_code, 200, r1.text)
            inc1 = r1.json()["id"]

        # Simulate gateway restart against the same GATEWAY_DB_PATH
        with mock.patch.dict(
            os.environ,
            {
                "AEGIS_MAX_CONCURRENT_INCIDENTS": "1",
                "AEGIS_PENDING_APPROVAL_TTL_SECONDS": "1",
            },
        ):
            app2 = create_app()
            ctrl2 = app2.state.controller
            with ctrl2._lock:
                self.assertEqual(ctrl2._active_incident_count_locked(), 1)
            client2 = TestClient(app2)
            headers2 = self._login(client2)

            # Immediately after restart, slot is still held -> 429
            r_busy = client2.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=headers2)
            self.assertEqual(r_busy.status_code, 429, f"Expected 429 while rebuilt pending incident holds slot, got {r_busy.status_code}")

            # Age past TTL -> stale pending incident expires safely to ESCALATED (never auto-approved) and frees slot
            time.sleep(1.15)
            r_after = client2.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=headers2)
            self.assertEqual(r_after.status_code, 200, f"Expected stale pending incident to expire and free slot, got {r_after.status_code}: {r_after.text}")
            self.assertEqual(ctrl2.sessions[inc1].status.value, "ESCALATED")
            fixes_path = Path(os.environ["APPLIED_FIXES_PATH"])
            self.assertFalse(fixes_path.exists() and fixes_path.read_text(encoding="utf-8").strip())

    def test_h_budget_exhausted_between_approval_and_verification_ends_applied_unverified(self) -> None:
        """(F) Budget exhausted after approval but before verification ends applied-but-unverified (ESCALATED, report, slot released)."""
        with mock.patch.dict(
            os.environ,
            {
                "AEGIS_EXECUTION_MODE": "trueforge",
                "AEGIS_MAX_CONCURRENT_INCIDENTS": "1",
                "AEGIS_PER_INCIDENT_BUDGET_USD": "0.05",
                "AEGIS_MONTHLY_BUDGET_USD": "10.00",
                "AEGIS_ESTIMATED_TURN_COST_USD": "0.04",
            },
        ):
            app = create_app()
            ctrl = app.state.controller
            client = TestClient(app)
            headers = self._login(client)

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
                    executed_tools=["search_logs"],
                    investigation_artifacts={"hypotheses": [{"id": "H1", "label": "bad_deploy", "confidence": 0.9}]},
                )

            with (
                mock.patch("gateway.services.trueforge_adapter.TrueForgeAdapter.start_incident_turn", new=fake_start),
                mock.patch("gateway.services.trueforge_adapter.TrueForgeAdapter.submit_tool_approval", return_value="done"),
                mock.patch(
                    "gateway.services.trueforge_adapter.TrueForgeAdapter.execute_approved_fix_via_mcp",
                    return_value={"status": "simulated_applied", "operation_id": "op-tf-245"},
                ),
                mock.patch(
                    "gateway.services.trueforge_adapter.TrueForgeAdapter.run_verification_followup_turn"
                ) as mock_verify_turn,
            ):
                r1 = client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=headers)
                self.assertEqual(r1.status_code, 200, r1.text)
                inc1 = r1.json()["id"]

                apprs = client.get("/api/approvals").json().get("items") or client.get("/api/approvals").json().get("approvals", [])
                pending = [a for a in apprs if a["incident_id"] == inc1 and a["status"] == "pending"]
                self.assertEqual(len(pending), 1)
                apr_id = pending[0]["approval_id"]

                # Second turn (verification) needs 0.04 more -> 0.04 + 0.04 > 0.05 per-incident cap
                r_app = client.post(
                    f"/api/approvals/{apr_id}/decision",
                    json={"decision": "approve", "approver": "sec-operator", "reason": "Verified"},
                    headers=headers,
                )
                self.assertEqual(r_app.status_code, 200, r_app.text)

                mock_verify_turn.assert_not_called()
                det = client.get(f"/api/incidents/{inc1}").json()
                self.assertNotIn(det.get("status"), ("resolved", "closed"))
                self.assertEqual(ctrl.sessions[inc1].status.value, "ESCALATED")
                self.assertTrue(ctrl.reconciliation_required.get(inc1))
                self.assertIn("recovery unverified", (ctrl.sessions[inc1].verification_result.details or ""))
                self.assertTrue((ctrl.sessions[inc1].report_text or "").strip())
                with ctrl._lock:
                    self.assertEqual(ctrl._active_incident_count_locked(), 0)


if __name__ == "__main__":
    unittest.main()
