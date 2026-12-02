"""Deterministic tests for P1 durable incident timeline (v3) and read-only SQLite health checks."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.services.health_service import DependencyHealthService, _check_sqlite_db
from gateway.services.trueforge_adapter import (
    TrueForgeAdapter,
    TrueForgePausedProposal,
    TrueForgeVerificationResult,
    VerificationOutcome,
)
from storage.approval_store import SQLiteApprovalStore
from storage.gateway_store import SQLiteGatewayStore


class TestTimelineAndHealth(unittest.TestCase):
    def test_v2_to_v3_migration_preserves_data(self):
        tmp = tempfile.TemporaryDirectory()
        db_path = Path(tmp.name) / "v2.db"
        try:
            conn = sqlite3.connect(str(db_path))
            conn.executescript(
                """
                CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL, description TEXT NOT NULL);
                INSERT INTO schema_migrations VALUES (1, '2026-11-29T00:00:00Z', 'v1');
                INSERT INTO schema_migrations VALUES (2, '2026-11-29T00:00:00Z', 'v2');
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
                CREATE TABLE reconciliations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL,
                    approval_id TEXT, proposal_id TEXT, operation_id TEXT,
                    operator TEXT NOT NULL, outcome TEXT NOT NULL,
                    details_json TEXT NOT NULL, reconciled_at TEXT NOT NULL
                );
                INSERT INTO incidents VALUES ('IR-V2', 'db_conn_leak', 'ESCALATED', '{"incident_id":"IR-V2","alert_name":"a","service":"s","severity":"P1","triggered_at":"t","metric":"m","value":1.0,"threshold":0.5,"description":"d"}', NULL, NULL, NULL, 1, '2026-11-29T00:00:00Z', '2026-11-29T00:00:00Z');
                """
            )
            conn.commit()
            conn.close()

            store = SQLiteGatewayStore(db_path)
            self.assertEqual(store.get_schema_version(), SQLiteGatewayStore.LATEST_VERSION)
            self.assertEqual(len(store.load_all_incidents()), 1)
            self.assertEqual(store.load_all_incidents()[0]["incident_id"], "IR-V2")
        finally:
            tmp.cleanup()

    def test_concurrent_timeline_writes_duplicate_handling_and_sanitization(self):
        tmp = tempfile.TemporaryDirectory()
        db_path = Path(tmp.name) / "tl.db"
        try:
            store = SQLiteGatewayStore(db_path)
            # Duplicate event_id ignored
            first = store.append_timeline_event(
                event_id="ev-dup-1",
                incident_id="IR-001",
                event_type="incident.created",
                timestamp="2026-11-29T00:00:00Z",
                details={"note": "Authorization: Bearer secret_tl_token_123"},
            )
            second = store.append_timeline_event(
                event_id="ev-dup-1",
                incident_id="IR-001",
                event_type="incident.created",
                timestamp="2026-11-29T00:00:01Z",
            )
            self.assertTrue(first)
            self.assertFalse(second)

            # Concurrent writes
            barrier = threading.Barrier(4)

            def _writer(idx: int) -> None:
                barrier.wait()
                store.append_timeline_event(
                    event_id=f"ev-conc-{idx}",
                    incident_id="IR-001",
                    event_type="step.completed",
                    timestamp=f"2026-11-29T00:00:0{idx}Z",
                    outcome=f"ok-{idx}",
                )

            threads = [threading.Thread(target=_writer, args=(i,)) for i in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            items = store.load_incident_timeline("IR-001")
            self.assertEqual(len(items), 5)
            self.assertNotIn("secret_tl_token_123", json.dumps(items))
        finally:
            tmp.cleanup()

    def test_timeline_persists_across_restart_and_endpoint_requires_auth(self):
        tmp = tempfile.TemporaryDirectory()
        env = {
            "AEGIS_OPERATOR_USERNAME": "tl-op",
            "AEGIS_OPERATOR_PASSWORD": "a-unique-timeline-password-2026",
            "AEGIS_AUTH_DB_PATH": os.path.join(tmp.name, "auth.sqlite3"),
            "GATEWAY_DB_PATH": os.path.join(tmp.name, "gw.db"),
            "APPROVAL_STORE_PATH": os.path.join(tmp.name, "approvals.db"),
            "AEGIS_ENV": "development",
            "AEGIS_EXECUTION_MODE": "trueforge",
            "APPROVAL_SIGNING_SECRET": "tl-test-signing-secret-2026",
        }
        paused = TrueForgePausedProposal(
            session_id="sess-tl-1",
            turn_id="turn-tl-1",
            agent_id="agent-tl-1",
            tool_call_id="tc-tl-1",
            thread_id="main",
            tool_name="apply_fix",
            proposal_id="PROP-IR-001-TL",
            incident_id="IR-001",
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
            reason="Config regression",
            executed_tools=["search_logs", "apply_fix"],
        )
        try:
            with mock.patch.dict(os.environ, env):
                SQLiteApprovalStore(env["APPROVAL_STORE_PATH"])
                app1 = create_app()
                c1 = TestClient(app1)
                self.assertEqual(c1.get("/api/incidents/IR-001/timeline").status_code, 401)
                self.assertEqual(
                    c1.post("/api/auth/login", json={"username": "tl-op", "password": "a-unique-timeline-password-2026"}).status_code,
                    200,
                )
                csrf = {"X-CSRF-Token": c1.cookies.get("aegis_csrf")}

                def _mk_paused(alert_dict):
                    return TrueForgePausedProposal(
                        session_id="sess-tl-1",
                        turn_id="turn-tl-1",
                        agent_id="agent-tl-1",
                        tool_call_id="tc-tl-1",
                        thread_id="main",
                        tool_name="apply_fix",
                        proposal_id=f"PROP-{alert_dict['incident_id']}-TL",
                        incident_id=alert_dict["incident_id"],
                        action="revert_config",
                        target="registration-api",
                        change_id="CFG-204",
                        reason="Config regression",
                        executed_tools=["search_logs"],
                    )

                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=_mk_paused), \
                     mock.patch.object(TrueForgeAdapter, "submit_tool_approval", return_value="done"), \
                     mock.patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp", return_value={"status": "simulated_applied", "operation_id": "op-tl-1"}), \
                     mock.patch.object(
                         TrueForgeAdapter,
                         "run_verification_followup_turn",
                         return_value=TrueForgeVerificationResult(
                             outcome=VerificationOutcome.VERIFIED_RECOVERED,
                             turn_id="turn-tl-2",
                             turn_status="done",
                             executed_tools=["verify_fix"],
                             verdict="recovered",
                             reasoning="OK",
                         ),
                     ):
                    trig = c1.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf)
                    self.assertEqual(trig.status_code, 200)
                    run_id = trig.json()["id"]
                    apr_id = trig.json()["approval"]["approval_id"]
                    self.assertEqual(
                        c1.post(f"/api/approvals/{apr_id}/decision", json={"decision": "approve", "reason": "OK"}, headers=csrf).status_code,
                        200,
                    )

                # Restart Gateway and verify timeline survives
                os.environ["AEGIS_OPERATOR_PASSWORD"] = env["AEGIS_OPERATOR_PASSWORD"]
                app2 = create_app()
                c2 = TestClient(app2, cookies=c1.cookies)
                tl_res = c2.get(f"/api/incidents/{run_id}/timeline")
                self.assertEqual(tl_res.status_code, 200)
                ev_types = [e["event_type"] for e in tl_res.json()["items"]]
                for expected_ev in (
                    "incident.created",
                    "investigation.started",
                    "evidence.collection.completed",
                    "analysis.completed",
                    "remediation.proposed",
                    "approval.requested",
                    "approval.decided",
                    "remediation.started",
                    "remediation.completed",
                    "verification.completed",
                    "incident.resolved",
                ):
                    self.assertIn(expected_ev, ev_types)
                self.assertEqual(c2.get("/api/incidents/IR-NOPE/timeline").status_code, 404)

                # Verify /api/health reports all 3 DBs live without leaking filesystem paths
                h = c2.get("/api/health")
                self.assertEqual(h.status_code, 200)
                hb = h.json()
                self.assertEqual(hb["gateway"], "live")
                self.assertEqual(hb["databases"], {"gateway_db": "live", "approvals_db": "live", "auth_db": "live"})
                self.assertNotIn(tmp.name, json.dumps(hb))
        finally:
            tmp.cleanup()

    def test_database_health_distinguishes_live_degraded_and_unavailable(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            # 1. Missing / corrupt DB -> unavailable
            missing = Path(tmp.name) / "missing.db"
            corrupt = Path(tmp.name) / "corrupt.db"
            corrupt.write_bytes(b"not sqlite")
            self.assertEqual(_check_sqlite_db(missing, require_wal=True), "unavailable")
            self.assertEqual(_check_sqlite_db(corrupt, require_wal=True), "unavailable")

            # 2. Non-WAL DB when WAL required -> degraded
            non_wal = Path(tmp.name) / "delete_mode.db"
            c = sqlite3.connect(str(non_wal))
            c.execute("PRAGMA journal_mode=DELETE;")
            c.execute("CREATE TABLE t(x INT);")
            c.close()
            self.assertEqual(_check_sqlite_db(non_wal, require_wal=True), "degraded")

            # 3. Gateway health marks gateway degraded when gateway_db is unavailable
            svc = DependencyHealthService(
                tcp_checker=lambda _p: True,
                trueforge_checker=lambda: "live",
                db_paths_provider=lambda: {"gateway_db": corrupt, "approvals_db": missing, "auth_db": non_wal},
            )
            res = svc.get_health()
            self.assertEqual(res["gateway"], "degraded")
            self.assertEqual(res["databases"]["gateway_db"], "unavailable")
            self.assertEqual(res["databases"]["approvals_db"], "unavailable")
            self.assertEqual(res["databases"]["auth_db"], "live")

            # 4. Critical approvals_db / auth_db unavailability degrades overall gateway status
            wal_ok = Path(tmp.name) / "wal_ok.db"
            c2 = sqlite3.connect(str(wal_ok))
            c2.execute("PRAGMA journal_mode=WAL;")
            c2.execute("CREATE TABLE t(x INT);")
            c2.close()
            svc_dep = DependencyHealthService(
                tcp_checker=lambda _p: True,
                trueforge_checker=lambda: "live",
                db_paths_provider=lambda: {"gateway_db": wal_ok, "approvals_db": missing, "auth_db": non_wal},
            )
            res_dep = svc_dep.get_health()
            self.assertEqual(res_dep["gateway"], "degraded")
            self.assertEqual(res_dep["databases"]["gateway_db"], "live")
            self.assertEqual(res_dep["databases"]["approvals_db"], "unavailable")
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
