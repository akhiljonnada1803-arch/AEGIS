"""Deterministic crash-recovery, reconciliation, migration, and concurrency tests for Gateway durable state."""
from __future__ import annotations

import json
import multiprocessing
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import apply_fix_server
import incident_intel_server
from gateway.app import create_app
from gateway.services.trueforge_adapter import (
    TrueForgeAdapter,
    TrueForgePausedProposal,
    TrueForgeVerificationResult,
    VerificationOutcome,
)
from storage.approval_store import SQLiteApprovalStore
from storage.gateway_store import GatewayStoreError, SQLiteGatewayStore


class TestGatewayCrashRecovery(unittest.TestCase):
    def _make_env(self, tmp_dir: str) -> dict[str, str]:
        return {
            "AEGIS_OPERATOR_USERNAME": "recovery-op",
            "AEGIS_OPERATOR_PASSWORD": "a-unique-recovery-password-2026",
            "AEGIS_AUTH_DB_PATH": os.path.join(tmp_dir, "auth.sqlite3"),
            "GATEWAY_DB_PATH": os.path.join(tmp_dir, "gateway.db"),
            "APPLIED_FIXES_PATH": os.path.join(tmp_dir, "applied_fixes.jsonl"),
            "APPROVAL_STORE_PATH": os.path.join(tmp_dir, "consumed_approvals.db"),
            "VALIDATIONS_LOG_PATH": os.path.join(tmp_dir, "validations.jsonl"),
            "AEGIS_ENV": "development",
            "AEGIS_EXECUTION_MODE": "trueforge",
            "APPROVAL_SIGNING_SECRET": "recovery-test-signing-secret-2026",
            "ENFORCE_VALIDATION": "1",
            "ENFORCE_APPROVAL": "1",
        }

    def _paused_proposal(self, prop_id: str = "PROP-IR-001-REC", incident_id: str = "IR-001") -> TrueForgePausedProposal:
        return TrueForgePausedProposal(
            session_id="sess-rec-1",
            turn_id="turn-rec-1",
            agent_id="agent-rec-1",
            tool_call_id="tc-rec-1",
            thread_id="main",
            tool_name="apply_fix",
            proposal_id=prop_id,
            incident_id=incident_id,
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
            reason="Config regression",
            executed_tools=["search_logs", "validate_proposal", "apply_fix"],
        )

    def _paused_factory(self, prop_suffix: str):
        def _mk(alert_dict):
            inc_id = alert_dict["incident_id"]
            return self._paused_proposal(prop_id=f"PROP-{inc_id}-{prop_suffix}", incident_id=inc_id)
        return _mk

    def _login(self, client: TestClient) -> dict[str, str]:
        res = client.post(
            "/api/auth/login",
            json={"username": "recovery-op", "password": "a-unique-recovery-password-2026"},
        )
        self.assertEqual(res.status_code, 200)
        return {"X-CSRF-Token": client.cookies.get("aegis_csrf")}

    def _restart_client(self, env: dict[str, str], cookies) -> TestClient:
        os.environ["AEGIS_OPERATOR_PASSWORD"] = env["AEGIS_OPERATOR_PASSWORD"]
        return TestClient(create_app(), cookies=cookies)

    def test_01_restart_preserves_pending_approval_and_allows_decision(self):
        tmp = tempfile.TemporaryDirectory()
        env = self._make_env(tmp.name)
        try:
            with mock.patch.dict(os.environ, env):
                app1 = create_app()
                c1 = TestClient(app1)
                csrf1 = self._login(c1)
                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=self._paused_factory("PEND")):
                    trig = c1.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf1)
                    self.assertEqual(trig.status_code, 200)

                # Simulated Gateway restart (reusing persisted auth session cookies)
                c2 = self._restart_client(env, c1.cookies)
                csrf2 = csrf1
                aprs = c2.get("/api/approvals").json()["items"]
                self.assertEqual(len(aprs), 1)
                self.assertEqual(aprs[0]["status"], "pending")
                apr_id = aprs[0]["approval_id"]

                # Approve after restart
                with mock.patch.object(
                    TrueForgeAdapter,
                    "execute_approved_fix_via_mcp",
                    return_value={"status": "simulated_applied", "operation_id": "op-rec-1"},
                ) as mock_exec, mock.patch.object(
                    TrueForgeAdapter, "submit_tool_approval", return_value="done"
                ), mock.patch.object(
                    TrueForgeAdapter,
                    "run_verification_followup_turn",
                    return_value=TrueForgeVerificationResult(
                        outcome=VerificationOutcome.VERIFIED_RECOVERED,
                        turn_id="turn-rec-2",
                        turn_status="done",
                        executed_tools=["verify_fix"],
                        verdict="recovered",
                        metric_checked="error_rate",
                        post_fix_value=0.01,
                        threshold=0.05,
                        reasoning="Recovered",
                    ),
                ):
                    dec = c2.post(f"/api/approvals/{apr_id}/decision", json={"decision": "approve", "reason": "OK"}, headers=csrf2)
                    self.assertEqual(dec.status_code, 200)
                    mock_exec.assert_called_once()
                    self.assertEqual(dec.json()["incident"]["status"], "resolved")

                # 7. Duplicate approval after another restart -> 409 Conflict
                c3 = self._restart_client(env, c1.cookies)
                csrf3 = csrf1
                dup = c3.post(f"/api/approvals/{apr_id}/decision", json={"decision": "approve", "reason": "Dup"}, headers=csrf3)
                self.assertEqual(dup.status_code, 409)
        finally:
            tmp.cleanup()

    def test_02_restart_after_approval_before_mcp_execution_escalates_no_autoretry(self):
        tmp = tempfile.TemporaryDirectory()
        env = self._make_env(tmp.name)
        try:
            with mock.patch.dict(os.environ, env):
                app1 = create_app()
                c1 = TestClient(app1)
                csrf1 = self._login(c1)
                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=self._paused_factory("PREMCP")):
                    trig = c1.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf1)
                    self.assertEqual(trig.status_code, 200)
                run_id = trig.json()["id"]
                apr_id = trig.json()["approval"]["approval_id"]
                app1.state.controller.store.decide_approval_atomic(apr_id, "approved", "recovery-op", "Crash before MCP", "2026-11-29T00:00:00Z")

                with mock.patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp") as mock_exec:
                    app2 = create_app()
                    mock_exec.assert_not_called()
                    st = app2.state.controller.sessions[run_id]
                    self.assertEqual(st.status.value, "ESCALATED")
                    self.assertTrue(app2.state.controller.reconciliation_required[run_id])
        finally:
            tmp.cleanup()

    def test_03_04_05_06_crash_after_mcp_and_verification_recovery_never_replays_apply_fix(self):
        tmp = tempfile.TemporaryDirectory()
        env = self._make_env(tmp.name)
        try:
            with mock.patch.dict(os.environ, env):
                # Trigger incident so Gateway DB has run_id + pending approval
                app1 = create_app()
                c1 = TestClient(app1)
                csrf1 = self._login(c1)
                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=self._paused_factory("LEDGER")):
                    trig = c1.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf1)
                    self.assertEqual(trig.status_code, 200)
                run_id = trig.json()["id"]
                prop_id = trig.json()["proposal"]["proposal_id"]
                apr_id = trig.json()["approval"]["approval_id"]

                # Simulate Actions MCP having succeeded & committed while Gateway crashed before receiving response
                incident_intel_server.validate_proposal(
                    action="revert_config",
                    target="registration-api",
                    change_id="CFG-204",
                    incident_id=run_id,
                    proposal_id=prop_id,
                )
                from state import issue_approval_token

                tok = issue_approval_token(
                    incident_id=run_id,
                    proposal_id=prop_id,
                    action="revert_config",
                    target_service="registration-api",
                    change_id="CFG-204",
                    approver="recovery-op",
                    approval_id=apr_id,
                )
                mcp_res = apply_fix_server.apply_fix(
                    action="revert_config",
                    target="registration-api",
                    change_id="CFG-204",
                    incident_id=run_id,
                    proposal_id=prop_id,
                    approval_token=tok,
                )
                self.assertEqual(mcp_res["status"], "simulated_applied")
                op_id = mcp_res["operation_id"]

                # Restart Gateway: startup reconciliation restores operation_id and marks ESCALATED + reconciliation_required=True
                c2 = self._restart_client(env, c1.cookies)
                csrf2 = csrf1
                inc2 = c2.get(f"/api/incidents/{run_id}").json()
                self.assertEqual(inc2["status"], "escalated")
                self.assertTrue(inc2["reconciliation_required"])
                self.assertEqual(inc2["execution"]["operation_id"], op_id)

                # Reconcile without ever calling apply_fix: explicit VERIFIED_RECOVERED resolves incident
                with mock.patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp") as mock_exec, \
                     mock.patch.object(apply_fix_server, "apply_fix") as mock_apply, \
                     mock.patch.object(
                         TrueForgeAdapter,
                         "run_verification_followup_turn",
                         return_value=TrueForgeVerificationResult(
                             outcome=VerificationOutcome.VERIFIED_RECOVERED,
                             turn_id="turn-reconcile-1",
                             turn_status="done",
                             executed_tools=["verify_fix"],
                             verdict="recovered",
                             metric_checked="error_rate",
                             post_fix_value=0.01,
                             threshold=0.05,
                             reasoning="Verified post-restart",
                         ),
                     ):
                    rec = c2.post(f"/api/incidents/{run_id}/reconcile", headers=csrf2)
                    self.assertEqual(rec.status_code, 200)
                    mock_exec.assert_not_called()
                    mock_apply.assert_not_called()
                    body = rec.json()
                    self.assertEqual(body["incident"]["status"], "resolved")
                    self.assertFalse(body["incident"]["reconciliation_required"])
                    self.assertEqual(body["reconciliation"]["operation_id"], op_id)
                    self.assertEqual(body["reconciliation"]["operator"], "recovery-op")
                    self.assertEqual(len(body["history"]), 1)
        finally:
            tmp.cleanup()

    def test_08_concurrent_approval_requests_only_one_succeeds(self):
        tmp = tempfile.TemporaryDirectory()
        store = SQLiteGatewayStore(Path(tmp.name) / "gw.db")
        try:
            store.upsert_approval(
                {
                    "approval_id": "APR-CONC-1",
                    "incident_id": "IR-001",
                    "proposal_id": "PROP-CONC-1",
                    "action": "revert_config",
                    "target": "registration-api",
                    "change_id": "CFG-204",
                    "risk": "medium",
                    "blast_radius": ["registration-api"],
                    "status": "pending",
                    "execution_mode": "trueforge",
                }
            )
            results: list[bool] = []
            lock = threading.Lock()
            barrier = threading.Barrier(2)

            def _decide(idx: int) -> None:
                barrier.wait()
                ok, _, _ = store.decide_approval_atomic(
                    "APR-CONC-1", "approved", f"op-{idx}", "Race", "2026-11-29T00:00:00Z"
                )
                with lock:
                    results.append(ok)

            t1 = threading.Thread(target=_decide, args=(1,))
            t2 = threading.Thread(target=_decide, args=(2,))
            t1.start()
            t2.start()
            t1.join()
            t2.join()
            self.assertEqual(results.count(True), 1)
            self.assertEqual(results.count(False), 1)
        finally:
            tmp.cleanup()

    def test_09_corrupted_gateway_db_fails_closed(self):
        tmp = tempfile.TemporaryDirectory()
        db_path = Path(tmp.name) / "corrupt.db"
        db_path.write_bytes(b"not a valid sqlite database file at all")
        try:
            with self.assertRaises(GatewayStoreError):
                SQLiteGatewayStore(db_path)
        finally:
            tmp.cleanup()

    def test_10_database_migration_v1_to_v2_preserves_data(self):
        tmp = tempfile.TemporaryDirectory()
        db_path = Path(tmp.name) / "migrate.db"
        try:
            conn = sqlite3.connect(str(db_path))
            conn.executescript(
                """
                CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL, description TEXT NOT NULL);
                INSERT INTO schema_migrations VALUES (1, '2026-11-29T00:00:00Z', 'v1');
                CREATE TABLE incidents (
                    incident_id TEXT PRIMARY KEY, scenario TEXT NOT NULL, status TEXT NOT NULL,
                    alert_json TEXT NOT NULL, proposal_json TEXT, execution_json TEXT,
                    verification_json TEXT, reconciliation_required INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE approvals (
                    approval_id TEXT PRIMARY KEY, incident_id TEXT NOT NULL, proposal_id TEXT NOT NULL,
                    action TEXT NOT NULL, target TEXT NOT NULL, change_id TEXT, risk TEXT NOT NULL,
                    blast_radius_json TEXT NOT NULL, status TEXT NOT NULL, execution_mode TEXT NOT NULL,
                    decided_by TEXT, decision_reason TEXT, decided_at TEXT,
                    trueforge_session_id TEXT, trueforge_turn_id TEXT, trueforge_tool_call_id TEXT,
                    trueforge_thread_id TEXT, executed_tools_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL, UNIQUE(incident_id, proposal_id)
                );
                INSERT INTO incidents VALUES ('IR-MIG', 'db_conn_leak', 'ESCALATED', '{"incident_id":"IR-MIG","alert_name":"a","service":"s","severity":"P1","triggered_at":"t","metric":"m","value":1.0,"threshold":0.5,"description":"d"}', NULL, NULL, NULL, 1, '2026-11-29T00:00:00Z', '2026-11-29T00:00:00Z');
                """
            )
            conn.commit()
            conn.close()

            store = SQLiteGatewayStore(db_path)
            self.assertEqual(store.get_schema_version(), SQLiteGatewayStore.LATEST_VERSION)
            rows = store.load_all_incidents()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["incident_id"], "IR-MIG")
        finally:
            tmp.cleanup()

    def test_11_inconsistent_actions_ledger_escalates_on_startup(self):
        tmp = tempfile.TemporaryDirectory()
        env = self._make_env(tmp.name)
        try:
            with mock.patch.dict(os.environ, env):
                app1 = create_app()
                c1 = TestClient(app1)
                csrf1 = self._login(c1)
                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=self._paused_factory("INCON")):
                    trig = c1.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf1)
                    self.assertEqual(trig.status_code, 200)
                run_id = trig.json()["id"]
                prop_id = trig.json()["proposal"]["proposal_id"]
                apr_id = trig.json()["approval"]["approval_id"]

                # Consume approval in consumed_approvals.db WITHOUT writing applied_fixes.jsonl
                ok, _ = SQLiteApprovalStore(env["APPROVAL_STORE_PATH"]).consume_approval(apr_id, prop_id, run_id)
                self.assertTrue(ok)

                app2 = create_app()
                st = app2.state.controller.sessions[run_id]
                self.assertEqual(st.status.value, "ESCALATED")
                self.assertTrue(app2.state.controller.reconciliation_required[run_id])
                self.assertEqual(st.execution_result.status, "inconsistent_ledger")
        finally:
            tmp.cleanup()

    def test_12_failed_and_inconclusive_verification_after_recovery_remain_non_resolved(self):
        tmp = tempfile.TemporaryDirectory()
        env = self._make_env(tmp.name)
        try:
            with mock.patch.dict(os.environ, env):
                app1 = create_app()
                c1 = TestClient(app1)
                csrf1 = self._login(c1)
                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=self._paused_factory("POSTREC")):
                    trig = c1.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf1)
                    self.assertEqual(trig.status_code, 200)
                run_id = trig.json()["id"]
                prop_id = trig.json()["proposal"]["proposal_id"]
                apr_id = trig.json()["approval"]["approval_id"]

                # Write ledger record directly for op-post-1
                Path(env["APPLIED_FIXES_PATH"]).write_text(
                    json.dumps(
                        {
                            "operation_id": "op-post-1",
                            "time": "2026-11-29T00:00:00Z",
                            "incident_id": run_id,
                            "proposal_id": prop_id,
                            "approval_id": apr_id,
                            "action": "revert_config",
                            "target": "registration-api",
                            "change_id": "CFG-204",
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )

                c2 = self._restart_client(env, c1.cookies)
                csrf2 = csrf1

                with mock.patch.object(
                    TrueForgeAdapter,
                    "run_verification_followup_turn",
                    return_value=TrueForgeVerificationResult(
                        outcome=VerificationOutcome.VERIFIED_FAILED,
                        turn_id="t-fail",
                        turn_status="done",
                        executed_tools=["verify_fix"],
                        verdict="still_failing",
                        reasoning="Still unhealthy",
                    ),
                ):
                    r_fail = c2.post(f"/api/incidents/{run_id}/reconcile", headers=csrf2)
                    self.assertEqual(r_fail.status_code, 200)
                    self.assertNotEqual(r_fail.json()["incident"]["status"], "resolved")
                    self.assertEqual(r_fail.json()["incident"]["raw_status"], "NOT_RECOVERED")

                with mock.patch.object(
                    TrueForgeAdapter,
                    "run_verification_followup_turn",
                    return_value=TrueForgeVerificationResult(
                        outcome=VerificationOutcome.VERIFICATION_INCONCLUSIVE,
                        turn_id="t-inc",
                        turn_status="done",
                        executed_tools=[],
                        reasoning="Missing verify_fix output",
                    ),
                ):
                    r_inc = c2.post(f"/api/incidents/{run_id}/reconcile", headers=csrf2)
                    self.assertEqual(r_inc.status_code, 200)
                    self.assertEqual(r_inc.json()["incident"]["status"], "escalated")
                    self.assertTrue(r_inc.json()["incident"]["reconciliation_required"])
        finally:
            tmp.cleanup()

    def test_13_cross_process_concurrent_approval_only_one_wins(self):
        tmp = tempfile.TemporaryDirectory()
        db_path = os.path.join(tmp.name, "mp_gw.db")
        try:
            store = SQLiteGatewayStore(db_path)
            store.upsert_approval(
                {
                    "approval_id": "APR-MP-1",
                    "incident_id": "IR-001",
                    "proposal_id": "PROP-MP-1",
                    "action": "revert_config",
                    "target": "registration-api",
                    "change_id": "CFG-204",
                    "risk": "medium",
                    "blast_radius": ["registration-api"],
                    "status": "pending",
                    "execution_mode": "trueforge",
                }
            )
            ctx = multiprocessing.get_context("spawn")
            q = ctx.Queue()
            b = ctx.Barrier(2)
            p1 = ctx.Process(target=_mp_decide_worker, args=(db_path, "APR-MP-1", "proc-1", b, q))
            p2 = ctx.Process(target=_mp_decide_worker, args=(db_path, "APR-MP-1", "proc-2", b, q))
            p1.start()
            p2.start()
            p1.join(timeout=15)
            p2.join(timeout=15)
            results = [q.get(timeout=5), q.get(timeout=5)]
            self.assertEqual(results.count(True), 1)
            self.assertEqual(results.count(False), 1)
        finally:
            tmp.cleanup()

    def test_14_startup_reconciliation_idempotency_and_partial_reconcile_restart(self):
        tmp = tempfile.TemporaryDirectory()
        env = self._make_env(tmp.name)
        try:
            with mock.patch.dict(os.environ, env):
                app1 = create_app()
                c1 = TestClient(app1)
                csrf1 = self._login(c1)
                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=self._paused_factory("IDEMP")):
                    trig = c1.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf1)
                    self.assertEqual(trig.status_code, 200)
                run_id = trig.json()["id"]
                prop_id = trig.json()["proposal"]["proposal_id"]
                apr_id = trig.json()["approval"]["approval_id"]
                Path(env["APPLIED_FIXES_PATH"]).write_text(
                    json.dumps(
                        {
                            "operation_id": "op-idemp-1",
                            "time": "2026-11-29T00:00:00Z",
                            "incident_id": run_id,
                            "proposal_id": prop_id,
                            "approval_id": apr_id,
                            "action": "revert_config",
                            "target": "registration-api",
                            "change_id": "CFG-204",
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )
                # Repeated restarts remain idempotent and create 0 extra reconciliation rows
                for _ in range(3):
                    os.environ["AEGIS_OPERATOR_PASSWORD"] = env["AEGIS_OPERATOR_PASSWORD"]
                    app_r = create_app()
                    self.assertEqual(app_r.state.controller.sessions[run_id].execution_result.operation_id, "op-idemp-1")
                    self.assertEqual(len(app_r.state.controller.store.load_reconciliations(run_id)), 0)

                # Partial reconciliation (inconclusive) followed by restart preserves operation_id and allows retry without apply_fix
                c2 = self._restart_client(env, c1.cookies)
                with mock.patch.object(
                    TrueForgeAdapter,
                    "run_verification_followup_turn",
                    return_value=TrueForgeVerificationResult(
                        outcome=VerificationOutcome.VERIFICATION_INCONCLUSIVE,
                        turn_id="t-part",
                        turn_status="done",
                        reasoning="Partial",
                    ),
                ):
                    r1 = c2.post(f"/api/incidents/{run_id}/reconcile", headers=csrf1)
                    self.assertEqual(r1.status_code, 200)
                    self.assertEqual(r1.json()["incident"]["status"], "escalated")

                c3 = self._restart_client(env, c1.cookies)
                with mock.patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp") as mock_exec, \
                     mock.patch.object(
                         TrueForgeAdapter,
                         "run_verification_followup_turn",
                         return_value=TrueForgeVerificationResult(
                             outcome=VerificationOutcome.VERIFIED_RECOVERED,
                             turn_id="t-ok",
                             turn_status="done",
                             executed_tools=["verify_fix"],
                             verdict="recovered",
                             reasoning="Recovered",
                         ),
                     ):
                    r2 = c3.post(f"/api/incidents/{run_id}/reconcile", headers=csrf1)
                    self.assertEqual(r2.status_code, 200)
                    mock_exec.assert_not_called()
                    self.assertEqual(r2.json()["incident"]["status"], "resolved")
                    self.assertEqual(len(r2.json()["history"]), 2)
        finally:
            tmp.cleanup()

    def test_15_cross_incident_operation_id_substitution_blocked(self):
        tmp = tempfile.TemporaryDirectory()
        env = self._make_env(tmp.name)
        try:
            with mock.patch.dict(os.environ, env):
                app1 = create_app()
                c1 = TestClient(app1)
                csrf1 = self._login(c1)
                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=self._paused_factory("CROSS")):
                    trig = c1.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf1)
                    self.assertEqual(trig.status_code, 200)
                run_id = trig.json()["id"]
                prop_id = trig.json()["proposal"]["proposal_id"]
                # Ledger record belongs to IR-999, NOT run_id
                Path(env["APPLIED_FIXES_PATH"]).write_text(
                    json.dumps(
                        {
                            "operation_id": "op-foreign-999",
                            "time": "2026-11-29T00:00:00Z",
                            "incident_id": "IR-999",
                            "proposal_id": prop_id,
                            "approval_id": "APR-IR-999-PROP",
                            "action": "revert_config",
                            "target": "registration-api",
                            "change_id": "CFG-204",
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )
                c2 = self._restart_client(env, c1.cookies)
                rec = c2.post(f"/api/incidents/{run_id}/reconcile", headers=csrf1)
                self.assertEqual(rec.status_code, 200)
                self.assertEqual(rec.json()["reconciliation"]["outcome"], "NO_APPLIED_FIX_FOUND")
                self.assertEqual(rec.json()["incident"]["status"], "escalated")
        finally:
            tmp.cleanup()

    def test_16_persistence_write_failure_fails_closed_and_secrets_sanitized(self):
        tmp = tempfile.TemporaryDirectory()
        env = self._make_env(tmp.name)
        try:
            with mock.patch.dict(os.environ, env):
                app = create_app()
                c = TestClient(app)
                csrf = self._login(c)
                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=self._paused_factory("PRIV")):
                    trig = c.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf)
                    self.assertEqual(trig.status_code, 200)
                run_id = trig.json()["id"]

                # Simulate secret in error/description before persisting
                st = app.state.controller.sessions[run_id]
                st.alert.description = "Error with Authorization: Bearer supersecret_bearer_token_12345"
                app.state.controller._persist_incident(st)
                raw_db = Path(env["GATEWAY_DB_PATH"]).read_bytes()
                self.assertNotIn(b"supersecret_bearer_token_12345", raw_db)
                self.assertNotIn(b"a-unique-recovery-password-2026", raw_db)
                self.assertNotIn(b"recovery-test-signing-secret-2026", raw_db)

                # Write failure raises GatewayStoreError (fail closed)
                with mock.patch.object(app.state.controller.store, "save_incident", side_effect=GatewayStoreError("disk full")):
                    with self.assertRaises(GatewayStoreError):
                        app.state.controller._persist_incident(st)
        finally:
            tmp.cleanup()


def _mp_decide_worker(db_path: str, approval_id: str, operator: str, barrier, queue) -> None:
    barrier.wait()
    store = SQLiteGatewayStore(db_path)
    ok, _, _ = store.decide_approval_atomic(approval_id, "approved", operator, "MP Race", "2026-11-29T00:00:00Z")
    queue.put(ok)


if __name__ == "__main__":
    unittest.main()
