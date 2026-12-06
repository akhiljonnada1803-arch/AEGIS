"""Deterministic tests for P2 operational metrics and tamper-evident SQLite audit chain."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.services.metrics_service import OperationalMetrics
from gateway.services.trueforge_adapter import TrueForgeAdapter, TrueForgeAdapterError
from security.audit_integrity import AuditIntegrityError
from storage.gateway_store import GatewayStoreError, SQLiteGatewayStore


class TestMetricsAndAuditChain(unittest.TestCase):
    def test_operational_metrics_counters_concurrency_and_bounded_labels(self):
        m = OperationalMetrics()
        # Bounded labels: arbitrary incident_id/tool strings collapse to 'other'
        m.record_mcp_request("arbitrary-incident-IR-999", "arbitrary-outcome")
        m.record_mcp_tool_failure("actions-mcp", "custom_unlisted_tool")
        m.record_gemini_rate_limit()
        m.record_actions_execution("simulated_applied")
        m.record_verification_failure("still_failing")
        m.record_reconciliation(True)
        m.record_reconciliation(False)
        m.record_escalation("timeout")
        m.record_db_degradation("gateway_db")
        m.observe_latency("trueforge_turn", 120.5)
        m.observe_latency("trueforge_turn", 80.5)

        snap = m.snapshot()
        self.assertEqual(snap["scope"], "process_local")
        self.assertIn("other,other", snap["counters"]["mcp_requests_total"])
        self.assertIn("actions-mcp,other", snap["counters"]["mcp_tool_failures_total"])
        self.assertEqual(snap["counters"]["gemini_rate_limits_total"]["google-gemini"], 1)
        self.assertEqual(snap["latencies_ms"]["trueforge_turn"]["count"], 2)
        self.assertEqual(snap["latencies_ms"]["trueforge_turn"]["avg_ms"], 100.5)

        # Concurrent updates
        barrier = threading.Barrier(4)

        def _worker():
            barrier.wait()
            for _ in range(25):
                m.record_reconciliation(True)

        threads = [threading.Thread(target=_worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(m.snapshot()["counters"]["reconciliations_total"]["success"], 101)

    def test_trueforge_failure_timeout_and_gemini_429_classification(self):
        m = OperationalMetrics()
        adapter = TrueForgeAdapter(base_url="http://127.0.0.1:59999", timeout_s=1.0, metrics=m)

        # 1. Gemini 429 -> increments gemini_rate_limits_total + rate_limited
        with mock.patch.object(adapter, "_request", side_effect=TrueForgeAdapterError("HTTP 429 RESOURCE_EXHAUSTED")):
            with self.assertRaises(TrueForgeAdapterError):
                adapter.start_incident_turn({"incident_id": "IR-001"})

        # 2. Timeout -> increments timeout, NOT gemini_rate_limits_total
        with mock.patch.object(adapter, "_request", side_effect=TrueForgeAdapterError("Timed out after 180s")):
            with self.assertRaises(TrueForgeAdapterError):
                adapter.start_incident_turn({"incident_id": "IR-001"})

        # 3. Unrelated failure -> increments failure, NOT gemini_rate_limits_total
        with mock.patch.object(adapter, "_request", side_effect=TrueForgeAdapterError("Connection refused")):
            with self.assertRaises(TrueForgeAdapterError):
                adapter.start_incident_turn({"incident_id": "IR-001"})

        snap = m.snapshot()["counters"]
        self.assertEqual(snap["gemini_rate_limits_total"]["google-gemini"], 1)
        self.assertEqual(snap["trueforge_turns_total"]["rate_limited"], 1)
        self.assertEqual(snap["trueforge_turns_total"]["timeout"], 1)
        self.assertEqual(snap["trueforge_turns_total"]["failure"], 1)

    def test_audit_chain_append_verify_tamper_delete_reorder_and_concurrency(self):
        tmp = tempfile.TemporaryDirectory()
        db_path = Path(tmp.name) / "audit.db"
        try:
            store = SQLiteGatewayStore(db_path)
            self.assertEqual(store.get_schema_version(), SQLiteGatewayStore.LATEST_VERSION)

            # Concurrent appends
            barrier = threading.Barrier(4)

            def _append(idx: int) -> None:
                barrier.wait()
                store.append_audit_event("IR-001", "approval.decided", {"idx": idx, "token": "Bearer secret_123"})

            threads = [threading.Thread(target=_append, args=(i,)) for i in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            res = store.verify_audit_chain()
            self.assertTrue(res["valid"])
            self.assertEqual(res["count"], 4)
            self.assertNotIn(b"secret_123", db_path.read_bytes())

            # Tamper detection (modify body_json of seq 2)
            conn = sqlite3.connect(str(db_path))
            conn.execute("UPDATE audit_chain SET body_json = '{\"idx\":999}' WHERE seq = 2;")
            conn.commit()
            conn.close()
            with self.assertRaises(AuditIntegrityError):
                store.verify_audit_chain()

            # Restore fresh store to test deletion/reordering detection
            db2 = Path(tmp.name) / "audit2.db"
            store2 = SQLiteGatewayStore(db2)
            store2.append_audit_event("IR-001", "a", {"k": 1})
            store2.append_audit_event("IR-001", "b", {"k": 2})
            store2.append_audit_event("IR-001", "c", {"k": 3})
            conn2 = sqlite3.connect(str(db2))
            conn2.execute("DELETE FROM audit_chain WHERE seq = 2;")
            conn2.commit()
            conn2.close()
            with self.assertRaises(AuditIntegrityError):
                store2.verify_audit_chain()
        finally:
            tmp.cleanup()

    def test_audit_chain_fail_closed_and_endpoints_require_auth_and_survive_restart(self):
        tmp = tempfile.TemporaryDirectory()
        env = {
            "AEGIS_OPERATOR_USERNAME": "p2-op",
            "AEGIS_OPERATOR_PASSWORD": "a-unique-p2-password-2026",
            "AEGIS_AUTH_DB_PATH": os.path.join(tmp.name, "auth.sqlite3"),
            "GATEWAY_DB_PATH": os.path.join(tmp.name, "gw.db"),
            "AEGIS_ENV": "development",
        }
        try:
            with mock.patch.dict(os.environ, env):
                app1 = create_app()
                c1 = TestClient(app1)
                self.assertEqual(c1.get("/api/metrics").status_code, 401)
                self.assertEqual(c1.get("/api/audit/verify").status_code, 401)
                self.assertEqual(
                    c1.post("/api/auth/login", json={"username": "p2-op", "password": "a-unique-p2-password-2026"}).status_code,
                    200,
                )

                app1.state.controller.store.append_audit_event("IR-001", "approval.requested", {"approval_id": "APR-1"})
                m_res = c1.get("/api/metrics")
                self.assertEqual(m_res.status_code, 200)
                self.assertEqual(m_res.json()["scope"], "process_local")
                self.assertEqual(m_res.json()["durable_summary"]["audit_chain_count"], 1)
                self.assertNotIn(tmp.name, m_res.text)

                # Restart Gateway and verify audit chain
                os.environ["AEGIS_OPERATOR_PASSWORD"] = env["AEGIS_OPERATOR_PASSWORD"]
                app2 = create_app()
                c2 = TestClient(app2, cookies=c1.cookies)
                v_res = c2.get("/api/audit/verify")
                self.assertEqual(v_res.status_code, 200)
                self.assertTrue(v_res.json()["valid"])
                self.assertEqual(v_res.json()["count"], 1)

                # Fail closed on write error
                with mock.patch.object(app2.state.controller.store, "_connect", side_effect=GatewayStoreError("db down")):
                    with self.assertRaises(GatewayStoreError):
                        app2.state.controller.store.append_audit_event("IR-001", "x", {})
        finally:
            tmp.cleanup()

    def test_atomic_rollback_on_audit_failure(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            store = SQLiteGatewayStore(Path(tmp.name) / "gw.db")
            now = "2026-11-29T00:00:00+00:00"
            store.save_incident(
                incident_id="IR-ATOM-1",
                scenario="db_conn_leak",
                status="investigating",
                alert_json='{"incident_id":"IR-ATOM-1"}',
                proposal_json=None,
                execution_json=None,
                verification_json=None,
                reconciliation_required=False,
                created_at=now,
                updated_at=now,
            )
            store.upsert_approval(
                {
                    "approval_id": "APR-ATOM-1",
                    "incident_id": "IR-ATOM-1",
                    "proposal_id": "PROP-ATOM-1",
                    "action": "restart_pod",
                    "target": "db-pool",
                    "status": "pending",
                    "execution_mode": "trueforge",
                    "created_at": now,
                }
            )

            with mock.patch.object(store, "_append_audit_in_tx", side_effect=RuntimeError("injected audit failure")):
                with self.assertRaises(GatewayStoreError):
                    store.decide_approval_atomic(
                        "APR-ATOM-1",
                        "approved",
                        "tester",
                        "reason",
                        now,
                        audit_event=("approval.decided", {"approval_id": "APR-ATOM-1"}),
                    )
                with self.assertRaises(GatewayStoreError):
                    store.record_reconciliation(
                        "IR-ATOM-1",
                        "APR-ATOM-1",
                        "PROP-ATOM-1",
                        "op-1",
                        "tester",
                        "VERIFIED_RECOVERED",
                        {},
                        now,
                        audit_event=("reconciliation.recorded", {"operation_id": "op-1"}),
                    )
                with self.assertRaises(GatewayStoreError):
                    store.save_incident(
                        incident_id="IR-ATOM-1",
                        scenario="db_conn_leak",
                        status="closed",
                        alert_json='{"incident_id":"IR-ATOM-1"}',
                        proposal_json=None,
                        execution_json=None,
                        verification_json=None,
                        reconciliation_required=False,
                        created_at=now,
                        updated_at=now,
                        audit_events=[("incident.resolved", {"incident_id": "IR-ATOM-1"})],
                    )

            apprs = {a["approval_id"]: a for a in store.load_all_approvals()}
            self.assertEqual(apprs["APR-ATOM-1"]["status"], "pending")
            self.assertEqual(len(store.load_reconciliations("IR-ATOM-1")), 0)
            incs = {i["incident_id"]: i for i in store.load_all_incidents()}
            self.assertEqual(incs["IR-ATOM-1"]["status"], "investigating")
            self.assertEqual(store.verify_audit_chain()["count"], 0)
        finally:
            tmp.cleanup()

    def test_reconcile_missing_operation_id_is_observable(self):
        from gateway.app import create_app
        from gateway.services.trueforge_adapter import (
            TrueForgeAdapter,
            TrueForgePausedProposal,
            TrueForgeVerificationResult,
            VerificationOutcome,
        )

        tmp = tempfile.TemporaryDirectory()
        try:
            env = {
                "AEGIS_OPERATOR_USERNAME": "audit-op",
                "AEGIS_OPERATOR_PASSWORD": "audit-op-password-123",
                "AEGIS_AUTH_DB_PATH": os.path.join(tmp.name, "auth.db"),
                "GATEWAY_DB_PATH": os.path.join(tmp.name, "gw.db"),
                "AEGIS_ENV": "development",
                "AEGIS_EXECUTION_MODE": "trueforge",
                "AEGIS_ALLOW_INSECURE_SIMULATION": "1",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                app = create_app()
                c = TestClient(app)
                self.assertEqual(c.post("/api/auth/login", json={"username": "audit-op", "password": env["AEGIS_OPERATOR_PASSWORD"]}).status_code, 200)
                csrf = {"X-CSRF-Token": c.cookies.get("aegis_csrf")}

                def _mk_paused(alert_dict):
                    return TrueForgePausedProposal(
                        session_id="s-rec",
                        turn_id="t-rec",
                        agent_id="ag-rec",
                        tool_call_id="tc-rec",
                        thread_id="main",
                        tool_name="apply_fix",
                        proposal_id=f"PROP-{alert_dict['incident_id']}-REC",
                        incident_id=alert_dict["incident_id"],
                        action="restart_pod",
                        target="db-pool",
                        change_id="CHG-REC",
                        reason="Pool leak",
                    )

                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=_mk_paused):
                    trig = c.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf)
                    self.assertEqual(trig.status_code, 200)
                    run_id = trig.json()["id"]
                    apr_id = trig.json()["approval"]["approval_id"]
                    prop_id = trig.json()["proposal"]["proposal_id"]

                with mock.patch.object(app.state.controller, "_load_actions_ledgers", return_value=({}, {}, set(), set())):
                    rec = c.post(f"/api/incidents/{run_id}/reconcile", headers=csrf)
                self.assertEqual(rec.status_code, 200)
                self.assertEqual(rec.json()["reconciliation"]["outcome"], "NO_APPLIED_FIX_FOUND")

                m = c.get("/api/metrics").json()
                self.assertEqual(m["counters"]["reconciliations_total"].get("failure"), 1)

                v = c.get("/api/audit/verify").json()
                self.assertTrue(v["valid"])
                self.assertGreaterEqual(v["count"], 2)

                tl = c.get(f"/api/incidents/{run_id}/timeline").json()
                self.assertIn("reconciliation.failed", [e["event_type"] for e in tl["items"]])

                # Verify retrying reconciliation after resolution is idempotent (no duplicate metrics/audit)
                with mock.patch.object(
                    app.state.controller,
                    "_load_actions_ledgers",
                    return_value=({apr_id: {"operation_id": "op-rec-2", "incident_id": run_id, "approval_id": apr_id, "proposal_id": prop_id}}, {}, set(), set()),
                ), mock.patch.object(
                    TrueForgeAdapter,
                    "run_verification_followup_turn",
                    return_value=TrueForgeVerificationResult(
                        outcome=VerificationOutcome.VERIFIED_RECOVERED,
                        turn_id="t-rec-ok",
                        turn_status="done",
                        executed_tools=["verify_fix"],
                        verdict="recovered",
                        reasoning="Recovered",
                    ),
                ):
                    r_ok = c.post(f"/api/incidents/{run_id}/reconcile", headers=csrf)
                    self.assertEqual(r_ok.status_code, 200)
                    count_after_ok = c.get("/api/audit/verify").json()["count"]
                    m_ok = c.get("/api/metrics").json()["counters"]["reconciliations_total"]

                    r_dup = c.post(f"/api/incidents/{run_id}/reconcile", headers=csrf)
                    self.assertEqual(r_dup.status_code, 200)
                    self.assertTrue(r_dup.json().get("idempotent_replay"))
                    self.assertEqual(c.get("/api/audit/verify").json()["count"], count_after_ok)
                    self.assertEqual(c.get("/api/metrics").json()["counters"]["reconciliations_total"], m_ok)
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
