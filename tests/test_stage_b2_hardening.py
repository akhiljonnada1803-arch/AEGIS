"""Stage B2 safety & security hardening regression suite."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

import apply_fix_server
import evidence_mcp_server
import gateway.app as gw_app
import incident_intel_server
import state as aegis_state
from gateway.services.trueforge_adapter import (
    TrueForgeAdapter,
    TrueForgeAdapterError,
    TrueForgePausedProposal,
    TrueForgeVerificationResult,
    VerificationOutcome,
)
from security.operator_auth import OperatorAuth

ROOT_DIR = Path(__file__).resolve().parent.parent
INCIDENTS_DIR = ROOT_DIR / "data" / "incidents"


def _login_client(client: TestClient, username: str = "stage_b2_admin", password: str = "StageB2SecurePassword!99") -> dict:
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
        headers={"Origin": "http://testserver"},
    )
    assert resp.status_code == 200, resp.text
    csrf_token = client.cookies.get("aegis_csrf", "")
    assert csrf_token
    return {"Origin": "http://testserver", "X-CSRF-Token": csrf_token}


class TestP0StartupEnforcementPolicy(unittest.TestCase):
    def test_startup_defaults_enforced_without_env_vars(self):
        apply_fix_server.validate_actions_mcp_startup("sse", "tok-123", env={})
        enforce_val, enforce_apr, err = apply_fix_server.resolve_enforcement_policy({})
        self.assertTrue(enforce_val)
        self.assertTrue(enforce_apr)
        self.assertIsNone(err)

    def test_startup_rejects_opt_out_in_production_mode(self):
        with self.assertRaises(RuntimeError):
            apply_fix_server.validate_actions_mcp_startup(
                "sse",
                "tok-123",
                env={"PRODUCTION_MODE": "1", "ENFORCE_VALIDATION": "0"},
            )
        with self.assertRaises(RuntimeError):
            apply_fix_server.validate_actions_mcp_startup(
                "sse",
                "tok-123",
                env={
                    "AEGIS_ENV": "production",
                    "ALLOW_UNENFORCED_DEV": "1",
                    "ENFORCE_APPROVAL": "0",
                },
            )

    def test_startup_allows_explicit_nonprod_dev_opt_out(self):
        env = {
            "ALLOW_UNENFORCED_DEV": "1",
            "ENFORCE_VALIDATION": "0",
            "ENFORCE_APPROVAL": "0",
        }
        apply_fix_server.validate_actions_mcp_startup("sse", "tok-123", env=env)
        enforce_val, enforce_apr, err = apply_fix_server.resolve_enforcement_policy(env)
        self.assertFalse(enforce_val)
        self.assertFalse(enforce_apr)
        self.assertIsNone(err)

    def test_malformed_env_values_fail_closed(self):
        enforce_val, enforce_apr, err = apply_fix_server.resolve_enforcement_policy(
            {
                "ENFORCE_VALIDATION": "disabled-typo",
                "ENFORCE_APPROVAL": "false",
                "ALLOW_UNENFORCED_DEV": "yes",
            }
        )
        self.assertTrue(enforce_val)
        self.assertTrue(enforce_apr)
        self.assertIsNone(err)


class TestP1ScenarioPathTraversal(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmpdir.name) / "gw.db"
        self.auth_db = Path(self.tmpdir.name) / "auth.db"
        self.ctrl = gw_app.GatewayController(store=gw_app.SQLiteGatewayStore(str(self.db_path)))
        self.test_app = gw_app.create_app(controller=self.ctrl)
        self.test_app.state.operator_auth = OperatorAuth(
            db_path=str(self.auth_db),
            username="stage_b2_admin",
            password="StageB2SecurePassword!99",
            secure_cookie=False,
        )
        self.client = TestClient(self.test_app)
        self.headers = _login_client(self.client)

    def tearDown(self):
        self.client.close()
        self.tmpdir.cleanup()

    def test_every_valid_scenario_dir_resolves(self):
        valid = sorted(
            d.name for d in INCIDENTS_DIR.iterdir()
            if d.is_dir() and (d / "alert.json").exists()
        )
        self.assertGreaterEqual(len(valid), 1)
        for name in valid:
            resolved = gw_app._resolve_scenario_dir(name)
            self.assertEqual(resolved.name, name)
            self.assertTrue((resolved / "alert.json").exists())

    def test_traversal_and_malformed_scenarios_rejected_with_400_or_404(self):
        bad_inputs = [
            "",
            "../",
            "../../etc",
            "a/../../b",
            "/etc/passwd",
            "C:\\Windows",
            "%2e%2e%2f",
            "%252e%252e%252f",
            "bad_deploy\x00",
            "bad_deploy/alert.json",
            "nonexistent_scenario_xyz",
        ]
        for bad in bad_inputs:
            with self.subTest(scenario=bad):
                with self.assertRaises(HTTPException) as ctx:
                    gw_app._resolve_scenario_dir(bad)
                self.assertIn(ctx.exception.status_code, (400, 404))

                resp = self.client.post(
                    "/api/incidents/trigger",
                    json={"scenario": bad},
                    headers=self.headers,
                )
                self.assertIn(resp.status_code, (400, 404))

    def test_symlink_escape_rejected(self):
        outside_dir = Path(self.tmpdir.name) / "outside_secret"
        outside_dir.mkdir()
        (outside_dir / "alert.json").write_text('{"incident_id": "OUTSIDE-1"}', encoding="utf-8")

        fake_incidents = Path(self.tmpdir.name) / "incidents"
        fake_incidents.mkdir()
        sym_dir = fake_incidents / "escaped_case"

        symlink_created = False
        try:
            os.symlink(outside_dir, sym_dir, target_is_directory=True)
            symlink_created = True
        except OSError:
            symlink_created = False

        if symlink_created:
            with patch.object(gw_app, "INCIDENTS_DIR", fake_incidents):
                with self.assertRaises(HTTPException) as ctx:
                    gw_app._resolve_scenario_dir("escaped_case")
                self.assertEqual(ctx.exception.status_code, 400)

        # Also assert symlink rejection deterministically even on unprivileged Windows hosts.
        target = fake_incidents / "sym_guard"
        target.mkdir()
        (target / "alert.json").write_text('{"incident_id": "SYM-1"}', encoding="utf-8")
        with patch.object(gw_app, "INCIDENTS_DIR", fake_incidents), patch.object(
            Path, "is_symlink", return_value=True
        ):
            with self.assertRaises(HTTPException) as ctx:
                gw_app._resolve_scenario_dir("sym_guard")
            self.assertEqual(ctx.exception.status_code, 400)


class TestP1TrueForgeConfigAndAuthParity(unittest.TestCase):
    def test_mcp_servers_example_and_docs_use_bearer_auth(self):
        cfg = json.loads((ROOT_DIR / "config" / "trueforge" / "mcp_servers.example.json").read_text(encoding="utf-8"))
        by_name = {srv["manifest"]["name"]: srv["manifest"] for srv in cfg["mcp_servers"]}

        expected = {
            "incident-actions": "Bearer REPLACE_WITH_ACTIONS_MCP_TOKEN",
            "incident-evidence": "Bearer REPLACE_WITH_EVIDENCE_MCP_TOKEN",
            "incident-intel": "Bearer REPLACE_WITH_INTEL_MCP_TOKEN",
        }
        for name, header_val in expected.items():
            self.assertIn(name, by_name)
            manifest = by_name[name]
            self.assertEqual(manifest["type"], "remote")
            self.assertNotIn("auth_type", manifest)
            self.assertNotIn("header_value_template", manifest)
            self.assertEqual(manifest["auth"]["type"], "header")
            self.assertEqual(manifest["auth"]["headers"]["Authorization"], header_val)

        docs = (ROOT_DIR / "docs" / "SETUP_TRUEFORGE.md").read_text(encoding="utf-8")
        self.assertIn("EVIDENCE_MCP_TOKEN", docs)
        self.assertIn("start_all.ps1", docs)
        self.assertNotIn("Auth Type: None", docs)
        self.assertNotIn("Auth Type: `None`", docs)
        self.assertNotIn("**Auth Type**: None", docs)

    def test_evidence_mcp_startup_and_bearer_middleware_enforce_token(self):
        with self.assertRaises(RuntimeError):
            evidence_mcp_server.validate_evidence_mcp_startup("sse", "")
        evidence_mcp_server.validate_evidence_mcp_startup("sse", "ev-secret-token")

        async def _ok_app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        wrapped = evidence_mcp_server.BearerAuthMiddleware(_ok_app, "ev-secret-token")

        async def _call(auth_header: str | None) -> int:
            status_holder = {}
            headers = []
            if auth_header is not None:
                headers.append((b"authorization", auth_header.encode("utf-8")))
            scope = {"type": "http", "method": "GET", "path": "/sse", "headers": headers}

            async def _receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def _send(msg):
                if msg["type"] == "http.response.start":
                    status_holder["status"] = msg["status"]

            await wrapped(scope, _receive, _send)
            return status_holder["status"]

        import asyncio

        self.assertEqual(asyncio.run(_call(None)), 401)
        self.assertEqual(asyncio.run(_call("Bearer wrong-token")), 401)
        self.assertEqual(asyncio.run(_call("Bearer ev-secret-token")), 200)


class TestP1UniqueRunIdsAndInvestigationExtraction(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp_path = Path(self.tmpdir.name)
        self.db_path = self.tmp_path / "gw.db"
        self.auth_db = self.tmp_path / "auth.db"
        self.approval_db = self.tmp_path / "consumed_approvals.db"
        self.validations_path = self.tmp_path / "validations.json"

        self.env_patch = patch.dict(
            os.environ,
            {
                "AEGIS_EXECUTION_MODE": "trueforge",
                "TRUEFORGE_BASE_URL": "http://127.0.0.1:8788",
                "TRUEFORGE_MODEL": "mock-model",
                "APPROVAL_SIGNING_SECRET": "stage-b2-test-signing-secret-xyz",
                "APPROVAL_STORE_PATH": str(self.approval_db),
                "VALIDATIONS_PATH": str(self.validations_path),
                "ENFORCE_VALIDATION": "1",
                "ENFORCE_APPROVAL": "1",
            },
        )
        self.env_patch.start()

        self.ctrl = gw_app.GatewayController(store=gw_app.SQLiteGatewayStore(str(self.db_path)))
        self.test_app = gw_app.create_app(controller=self.ctrl)
        self.test_app.state.operator_auth = OperatorAuth(
            db_path=str(self.auth_db),
            username="stage_b2_admin",
            password="StageB2SecurePassword!99",
            secure_cookie=False,
        )
        self.client = TestClient(self.test_app)
        self.headers = _login_client(self.client)

    def tearDown(self):
        self.client.close()
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def _build_turn_events(self, run_id: str, prop_id: str) -> list[dict]:
        search_logs_res = {
            "success": True,
            "total_errors": 42,
            "top_error": "NullPointerException in checkout_handler",
            "patterns": [{"first_seen": "2026-01-01T10:00:00Z", "count": 42}],
        }
        metrics_res = {
            "success": True,
            "anomalies": [{"metric": "error_rate", "peak_value": 18.4, "threshold_crossed_at": "2026-01-01T10:01:00Z"}],
        }
        deploy_res = {
            "success": True,
            "suspect_changes": [
                {
                    "event_type": "deployment",
                    "event_id": "rel-45",
                    "timestamp": "2026-01-01T09:58:00Z",
                    "description": "Rolled out checkout-service v2.4.5",
                }
            ],
        }
        rank_res = {
            "success": True,
            "templates_available": True,
            "leading_confidence": 0.91,
            "ranked_hypotheses": [
                {
                    "id": "H1",
                    "label": "Regression introduced in rel-45",
                    "confidence": 0.91,
                    "supporting_evidence": ["42 NullPointerException errors post-deploy"],
                    "recommended_action": "rollback",
                }
            ],
            "eliminated_hypotheses": [
                {
                    "id": "H2",
                    "label": "Database outage",
                    "confidence": 0.08,
                    "elimination_reason": "DB latency remained nominal",
                }
            ],
        }
        val_res = {
            "success": True,
            "status": "passed",
            "risk": "low",
            "blast_radius": "checkout-service canary pods",
            "rollback_plan": ["Re-deploy rel-44"],
            "preconditions": ["Verify artifact checksum"],
            "checks": [{"name": "canary_safety", "passed": True}],
            "warnings": [],
            "failed_reasons": [],
            "summary": "Safe rollback validated",
        }
        return [
            {
                "type": "model.message",
                "tool_calls": [
                    {"id": "tc-logs", "function": {"name": "incident-evidence__search_logs"}},
                    {"id": "tc-met", "function": {"name": "query_metrics"}},
                    {"id": "tc-dep", "function": {"name": "get_deploy_history"}},
                    {"id": "tc-rank", "function": {"name": "rank_root_causes"}},
                    {"id": "tc-val", "function": {"name": "validate_proposal"}},
                    {"id": "tc-bad", "function": {"name": "search_logs"}},
                ],
            },
            # Wrapped MCP envelope serialized as ToolResponseEvent.content string per SDK schema
            {
                "type": "tool.response",
                "tool_call_id": "tc-logs",
                "content": json.dumps({"content": [{"type": "text", "text": json.dumps(search_logs_res)}], "isError": False}),
            },
            # Direct JSON string style
            {"type": "tool.response", "tool_call_id": "tc-met", "content": json.dumps(metrics_res)},
            {"type": "tool.response", "tool_call_id": "tc-dep", "content": json.dumps(deploy_res)},
            {"type": "tool.response", "tool_call_id": "tc-rank", "content": json.dumps(rank_res)},
            {"type": "tool.response", "tool_call_id": "tc-val", "content": json.dumps(val_res)},
            # Malformed JSON & narrative prose must not crash or overwrite parsed logs
            {"type": "tool.response", "tool_call_id": "tc-bad", "content": "{not-valid-json"},
            {"type": "model.message", "content": "LLM prose claiming 99% confidence in H99"},
            {
                "type": "model.message",
                "tool_calls": [
                    {
                        "id": "tc-apply",
                        "function": {
                            "name": "apply_fix",
                            "arguments": json.dumps(
                                {
                                    "proposal_id": prop_id,
                                    "incident_id": run_id,
                                    "action": "rollback_deploy",
                                    "target_service": "checkout-api",
                                    "change_id": "DEPLOY-087",
                                    "reason": "Rollback buggy deploy",
                                }
                            ),
                        },
                    }
                ],
            },
            {"type": "tool.approval_required", "thread_id": "main", "tool_calls": [{"id": "tc-apply"}]},
        ]

    def test_extract_paused_proposal_preserves_structured_artifacts_without_prose(self):
        events = self._build_turn_events("IR-001-aaaa1111", "PROP-A")
        paused = TrueForgeAdapter._extract_paused_proposal(
            session_id="sess-1",
            turn_id="turn-1",
            agent_id="agent-1",
            events=events,
            executed_tools=["search_logs", "query_metrics", "get_deploy_history", "rank_root_causes", "validate_proposal"],
        )
        self.assertEqual(paused.incident_id, "IR-001-aaaa1111")
        self.assertEqual(paused.investigation_artifacts["search_logs"]["total_errors"], 42)
        self.assertEqual(paused.investigation_artifacts["validate_proposal"]["risk"], "low")
        self.assertIn("H1", [h["id"] for h in paused.investigation_artifacts["rank_root_causes"]["ranked_hypotheses"]])

        # Empty events yield empty artifacts and fabricate nothing on IncidentState.
        empty_artifacts = TrueForgeAdapter._extract_investigation_artifacts([{"type": "message.created", "content": "prose"}])
        self.assertEqual(empty_artifacts, {})
        alert = aegis_state.AlertDetails(
            incident_id="IR-001-empty000",
            alert_name="Test",
            service="svc",
            severity="high",
            triggered_at="2026-01-01T00:00:00Z",
            metric="err",
            value=10.0,
            threshold=1.0,
            description="desc",
        )
        st = aegis_state.IncidentState(incident_id="IR-001-empty000", alert=alert, severity="high")
        prop = aegis_state.RemediationProposal(
            action_id="PROP-EMPTY",
            action="restart",
            target="svc",
            change_id="chg-1",
            description="Restart service",
            reason="reason",
            risk="unknown",
        )
        gw_app._populate_state_from_trueforge_artifacts(st, prop, empty_artifacts)
        self.assertEqual(st.all_evidence, [])
        self.assertEqual(st.root_cause_hypotheses, [])
        self.assertIsNone(st.sandbox_results)

    def test_evidence_mcp_resolves_unique_run_id_and_blocks_traversal(self):
        resolved_by_id, err1 = evidence_mcp_server._resolve_incident_path("IR-003-deadbeef")
        self.assertIsNone(err1)
        self.assertIsNotNone(resolved_by_id)
        self.assertEqual(resolved_by_id.name, "bad_deploy")

        resolved_16, err16 = evidence_mcp_server._resolve_incident_path("IR-003-0123456789abcdef")
        self.assertIsNone(err16)
        self.assertIsNotNone(resolved_16)
        self.assertEqual(resolved_16.name, "bad_deploy")

        resolved_by_name, err2 = evidence_mcp_server._resolve_incident_path("bad_deploy-deadbeef")
        self.assertIsNone(err2)
        self.assertIsNotNone(resolved_by_name)
        self.assertEqual(resolved_by_name.name, "bad_deploy")

        # Stage B2.1: Reject external/absolute paths, null bytes, encoded traversal, drive-relative, and symlink escapes.
        outside = self.tmp_path / "outside_ev"
        outside.mkdir()
        (outside / "alert.json").write_text('{"incident_id": "OUTSIDE-99"}', encoding="utf-8")

        unsafe_inputs = [
            "",
            "../bad_deploy-deadbeef",
            str(outside),
            "C:\\Windows",
            "/etc/passwd",
            "bad_deploy\x00",
            "%2e%2e%2fbad_deploy",
            "%252e%252e%252fbad_deploy",
            "C:bad_deploy",
            "bad_deploy.",
        ]
        for bad in unsafe_inputs:
            with self.subTest(identifier=bad):
                p, err = evidence_mcp_server._resolve_incident_path(bad)
                self.assertIsNone(p)
                self.assertIsNotNone(err)
                self.assertNotIn("outside_ev", err)

        fake_data_dir = self.tmp_path / "ev_incidents"
        fake_data_dir.mkdir()
        sym_escape = fake_data_dir / "sym_ev"
        try:
            os.symlink(outside, sym_escape, target_is_directory=True)
            with patch.object(evidence_mcp_server, "DATA_DIR", fake_data_dir):
                p_sym, err_sym = evidence_mcp_server._resolve_incident_path("sym_ev")
                self.assertIsNone(p_sym)
                self.assertIsNotNone(err_sym)
        except OSError:
            target = fake_data_dir / "sym_ev_mock"
            target.mkdir()
            (target / "alert.json").write_text('{"incident_id": "SYM-EV"}', encoding="utf-8")
            with patch.object(evidence_mcp_server, "DATA_DIR", fake_data_dir), patch.object(
                Path, "is_symlink", return_value=True
            ):
                p_sym, err_sym = evidence_mcp_server._resolve_incident_path("sym_ev_mock")
                self.assertIsNone(p_sym)
                self.assertIsNotNone(err_sym)

    def test_concurrent_retriggers_isolated_and_preserve_investigation(self):
        counter = {"n": 0}

        def _mock_start(adapter_self, alert_payload, agent_name="incident-orchestrator"):
            counter["n"] += 1
            n = counter["n"]
            run_id = alert_payload["incident_id"]
            prop_id = f"PROP-{n}-{run_id}"
            events = self._build_turn_events(run_id, prop_id)
            return TrueForgeAdapter._extract_paused_proposal(
                session_id=f"sess-{n}",
                turn_id=f"turn-{n}",
                agent_id="agent-1",
                events=events,
                executed_tools=[
                    "search_logs",
                    "query_metrics",
                    "get_deploy_history",
                    "rank_root_causes",
                    "validate_proposal",
                ],
            )

        def _mock_submit(adapter_self, session_id, turn_id, tool_call_id, thread_id, allow, reason=""):
            return "done"

        def _mock_exec(adapter_self, proposal, approval_token):
            # Actually exercise apply_fix_server enforcement + replay protection!
            return apply_fix_server.apply_fix(
                action=proposal.action,
                target_service=proposal.target,
                change_id=proposal.change_id,
                reason=proposal.reason,
                proposal_id=proposal.proposal_id,
                incident_id=proposal.incident_id,
                approval_token=approval_token,
            )

        def _mock_verify(adapter_self, session_id, incident_id, operation_id):
            return TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFIED_RECOVERED,
                turn_id="verify-turn-1",
                turn_status="done",
                executed_tools=["verify_fix"],
                verdict="recovered",
                metric_checked="error_rate",
                post_fix_value=0.1,
                threshold=2.0,
                reasoning="Recovered after rollback",
                raw_output={"success": True, "verdict": "recovered"},
            )

        with (
            patch.object(TrueForgeAdapter, "start_incident_turn", _mock_start),
            patch.object(TrueForgeAdapter, "submit_tool_approval", _mock_submit),
            patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp", _mock_exec),
            patch.object(TrueForgeAdapter, "run_verification_followup_turn", _mock_verify),
        ):
            r1 = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
            r2 = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
            self.assertEqual(r1.status_code, 200, r1.text)
            self.assertEqual(r2.status_code, 200, r2.text)

            d1 = r1.json()
            d2 = r2.json()
            run1, run2 = d1["id"], d2["id"]
            self.assertNotEqual(run1, run2)
            self.assertTrue(run1.startswith("IR-003-"))
            self.assertTrue(run2.startswith("IR-003-"))

            prop1, prop2 = d1["proposal"]["proposal_id"], d2["proposal"]["proposal_id"]
            apr1, apr2 = d1["approval"]["approval_id"], d2["approval"]["approval_id"]
            self.assertNotEqual(prop1, prop2)
            self.assertNotEqual(apr1, apr2)

            # Both appear distinctly in /api/incidents and preserve investigation data.
            listing = self.client.get("/api/incidents", headers=self.headers)
            self.assertEqual(listing.status_code, 200)
            listed_ids = {item["id"] for item in listing.json()["items"]}
            self.assertIn(run1, listed_ids)
            self.assertIn(run2, listed_ids)

            det1 = self.client.get(f"/api/incidents/{run1}", headers=self.headers).json()
            self.assertEqual(det1["proposal"]["risk"], "low")
            self.assertEqual(det1["proposal"]["blast_radius"], "checkout-service canary pods")
            self.assertEqual(det1["validation"]["status"], "passed")
            self.assertGreaterEqual(len(det1["evidence"]), 3)
            self.assertEqual(det1["hypotheses"][0]["id"], "H1")
            self.assertTrue(any(h["eliminated"] for h in det1["hypotheses"]))

            # Record validation receipt via intel MCP server so P0 validation gate permits apply_fix.
            v1 = incident_intel_server.validate_proposal(
                incident_id=run1,
                action="rollback_deploy",
                target="checkout-api",
                change_id="DEPLOY-087",
                proposal_id=prop1,
            )
            v2 = incident_intel_server.validate_proposal(
                incident_id=run2,
                action="rollback_deploy",
                target="checkout-api",
                change_id="DEPLOY-087",
                proposal_id=prop2,
            )
            self.assertIn(v1.get("status"), ("passed", "warning"), v1)
            self.assertIn(v2.get("status"), ("passed", "warning"), v2)

            # Approve run1 and verify replay is rejected with 409.
            dec1 = self.client.post(
                f"/api/approvals/{apr1}/decision",
                json={"decision": "approve", "approver": "alice", "reason": "ok"},
                headers=self.headers,
            )
            self.assertEqual(dec1.status_code, 200, dec1.text)
            replay1 = self.client.post(
                f"/api/approvals/{apr1}/decision",
                json={"decision": "approve", "approver": "alice", "reason": "replay"},
                headers=self.headers,
            )
            self.assertEqual(replay1.status_code, 409)

            # Approve run2 independently; both consumed tokens recorded separately.
            dec2 = self.client.post(
                f"/api/approvals/{apr2}/decision",
                json={"decision": "approve", "approver": "bob", "reason": "ok2"},
                headers=self.headers,
            )
            self.assertEqual(dec2.status_code, 200, dec2.text)

            with sqlite3.connect(str(self.approval_db)) as conn:
                rows = conn.execute("SELECT approval_id, incident_id FROM consumed_approvals").fetchall()
            consumed_map = {r[0]: r[1] for r in rows}
            self.assertEqual(consumed_map.get(apr1), run1)
            self.assertEqual(consumed_map.get(apr2), run2)

            # Reconcile run1 ONLY and assert run2 retains its status independently.
            run2_before = self.client.get(f"/api/incidents/{run2}", headers=self.headers).json()
            rec1 = self.client.post(f"/api/incidents/{run1}/reconcile", headers=self.headers)
            self.assertEqual(rec1.status_code, 200, rec1.text)
            run2_after = self.client.get(f"/api/incidents/{run2}", headers=self.headers).json()
            self.assertEqual(run2_after["raw_status"], run2_before["raw_status"])
            self.assertEqual(len(rec1.json()["history"]), 1)
            self.assertEqual(rec1.json()["history"][0]["incident_id"], run1)

    def test_parallel_thread_triggers_and_collision_retry_never_overwrite(self):
        def _mock_start(adapter_self, alert_payload, agent_name="incident-orchestrator"):
            run_id = alert_payload["incident_id"]
            events = self._build_turn_events(run_id, f"PROP-{run_id}-1")
            return TrueForgeAdapter._extract_paused_proposal(
                session_id=f"sess-{run_id}",
                turn_id=f"turn-{run_id}",
                agent_id="agent-1",
                events=events,
                executed_tools=["search_logs", "validate_proposal"],
            )

        n_threads = 8
        barrier = threading.Barrier(n_threads)

        def _worker_trigger(_idx: int) -> dict:
            barrier.wait(timeout=5.0)
            resp = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
            self.assertEqual(resp.status_code, 200, resp.text)
            return resp.json()

        with patch.object(TrueForgeAdapter, "start_incident_turn", _mock_start):
            with ThreadPoolExecutor(max_workers=n_threads) as pool:
                results = list(pool.map(_worker_trigger, range(n_threads)))

        run_ids = [r["id"] for r in results]
        self.assertEqual(len(set(run_ids)), n_threads)
        for rid in run_ids:
            self.assertRegex(rid, r"^IR-003-[0-9a-f]{16}$")

        # Verify collision with an existing DB record retries safely and preserves existing DB data.
        existing_id = run_ids[0]
        self.ctrl.sessions[existing_id].report_text = "EXISTING_REPORT_DO_NOT_OVERWRITE"
        self.ctrl._persist_incident(self.ctrl.sessions[existing_id])

        import uuid as _uuid_mod

        fake_colliding = type("FakeUUID", (), {"hex": existing_id.split("-", 2)[-1] + "0" * 16})()
        fake_fresh = type("FakeUUID", (), {"hex": "deadbeefcafebabe" + "0" * 16})()
        seq_uuids = iter([fake_colliding, fake_fresh])

        with (
            patch.object(TrueForgeAdapter, "start_incident_turn", _mock_start),
            patch.object(gw_app.uuid, "uuid4", side_effect=lambda: next(seq_uuids, _uuid_mod.UUID(int=0))),
        ):
            r_retry = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
            self.assertEqual(r_retry.status_code, 200, r_retry.text)
            new_id = r_retry.json()["id"]
            self.assertEqual(new_id, "IR-003-deadbeefcafebabe")
            self.assertNotEqual(new_id, existing_id)

        rows = self.ctrl.store.load_all_incidents()
        by_id = {row["incident_id"]: row for row in rows}
        self.assertEqual(by_id[existing_id]["report_text"], "EXISTING_REPORT_DO_NOT_OVERWRITE")

    def test_trueforge_mismatch_and_reused_or_malformed_proposal_fail_closed(self):
        denied_calls = []

        def _mock_submit(adapter_self, session_id, turn_id, tool_call_id, thread_id, allow, reason=""):
            denied_calls.append((session_id, allow, reason))
            return "done"

        def _make_paused(inc_id: str, prop_id: str) -> TrueForgePausedProposal:
            return TrueForgePausedProposal(
                session_id=f"sess-{prop_id}",
                turn_id="t-bind",
                agent_id="ag-1",
                tool_call_id="tc-apply",
                thread_id="main",
                tool_name="apply_fix",
                proposal_id=prop_id,
                incident_id=inc_id,
                action="rollback_deploy",
                target="checkout-api",
                change_id="DEPLOY-087",
                reason="Test binding",
                executed_tools=["search_logs", "validate_proposal", "apply_fix"],
            )

        # 1. Mismatched paused.incident_id must escalate and never mint approval or token.
        with (
            patch.object(TrueForgeAdapter, "start_incident_turn", return_value=_make_paused("IR-999", "PROP-IR-999-1")),
            patch.object(TrueForgeAdapter, "submit_tool_approval", _mock_submit),
            patch.object(gw_app, "issue_approval_token") as mock_issue,
        ):
            r_mis = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
            self.assertEqual(r_mis.status_code, 200)
            d_mis = r_mis.json()
            self.assertEqual(d_mis["status"], "escalated")
            self.assertIsNone(d_mis["approval"]["approval_id"])
            mock_issue.assert_not_called()
            self.assertTrue(any(allow is False for _, allow, _ in denied_calls))

        # 2. Reused proposal_id or unscoped/malformed proposal_id must fail closed.
        seen_ids = []

        def _mock_first_ok(adapter_self, alert_payload, agent_name="incident-orchestrator"):
            rid = alert_payload["incident_id"]
            seen_ids.append(rid)
            return _make_paused(rid, f"PROP-{rid}-1")

        with patch.object(TrueForgeAdapter, "start_incident_turn", _mock_first_ok):
            r_ok = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
            self.assertEqual(r_ok.status_code, 200)
            self.assertEqual(r_ok.json()["status"], "awaiting_approval")
            first_rid = r_ok.json()["id"]
            first_prop = r_ok.json()["proposal"]["proposal_id"]

        for bad_prop in ("", "../bad", "PROP-UNSCOPED-1", first_prop):
            with (
                self.subTest(bad_prop=bad_prop),
                patch.object(
                    TrueForgeAdapter,
                    "start_incident_turn",
                    side_effect=lambda s, a, **k: _make_paused(a["incident_id"], bad_prop),
                ),
                patch.object(TrueForgeAdapter, "submit_tool_approval", _mock_submit),
            ):
                r_bad = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
                self.assertEqual(r_bad.status_code, 200)
                self.assertEqual(r_bad.json()["status"], "escalated")
                self.assertIsNone(r_bad.json()["approval"]["approval_id"])
                self.assertNotEqual(r_bad.json()["id"], first_rid)

    def test_report_and_investigation_survive_gateway_restart_isolated(self):
        def _mock_start(adapter_self, alert_payload, agent_name="incident-orchestrator"):
            run_id = alert_payload["incident_id"]
            events = self._build_turn_events(run_id, f"PROP-{run_id}-1")
            return TrueForgeAdapter._extract_paused_proposal(
                session_id=f"sess-{run_id}",
                turn_id=f"turn-{run_id}",
                agent_id="agent-1",
                events=events,
                executed_tools=["search_logs", "query_metrics", "get_deploy_history", "rank_root_causes", "validate_proposal"],
            )

        def _mock_exec(adapter_self, proposal, approval_token):
            return apply_fix_server.apply_fix(
                action=proposal.action,
                target_service=proposal.target,
                change_id=proposal.change_id,
                reason=proposal.reason,
                proposal_id=proposal.proposal_id,
                incident_id=proposal.incident_id,
                approval_token=approval_token,
            )

        def _mock_verify(adapter_self, session_id, incident_id, operation_id):
            return TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFIED_RECOVERED,
                turn_id="verify-turn-1",
                turn_status="done",
                executed_tools=["verify_fix"],
                verdict="recovered",
                metric_checked="error_rate",
                post_fix_value=0.1,
                threshold=2.0,
                reasoning="Recovered after rollback",
                raw_output={"success": True, "verdict": "recovered"},
            )

        with (
            patch.object(TrueForgeAdapter, "start_incident_turn", _mock_start),
            patch.object(TrueForgeAdapter, "submit_tool_approval", return_value="done"),
            patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp", _mock_exec),
            patch.object(TrueForgeAdapter, "run_verification_followup_turn", _mock_verify),
        ):
            r1 = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
            r2 = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
            run1, prop1, apr1 = r1.json()["id"], r1.json()["proposal"]["proposal_id"], r1.json()["approval"]["approval_id"]
            run2 = r2.json()["id"]

            v1 = incident_intel_server.validate_proposal(
                incident_id=run1,
                action="rollback_deploy",
                target="checkout-api",
                change_id="DEPLOY-087",
                proposal_id=prop1,
            )
            self.assertIn(v1.get("status"), ("passed", "warning"))
            dec1 = self.client.post(
                f"/api/approvals/{apr1}/decision",
                json={"decision": "approve", "approver": "alice", "reason": "ok"},
                headers=self.headers,
            )
            self.assertEqual(dec1.status_code, 200, dec1.text)
            self.assertEqual(dec1.json()["incident"]["status"], "resolved")

        # Restart Gateway using the same persistent SQLite DB path.
        ctrl_restarted = gw_app.GatewayController(store=gw_app.SQLiteGatewayStore(str(self.db_path)))
        app_restarted = gw_app.create_app(controller=ctrl_restarted)
        app_restarted.state.operator_auth = OperatorAuth(
            db_path=str(self.auth_db),
            username="stage_b2_admin",
            password="StageB2SecurePassword!99",
            secure_cookie=False,
        )
        with TestClient(app_restarted) as c2:
            h2 = _login_client(c2)
            det1 = c2.get(f"/api/incidents/{run1}", headers=h2).json()
            det2 = c2.get(f"/api/incidents/{run2}", headers=h2).json()

            self.assertEqual(det1["status"], "resolved")
            self.assertIn(run1, det1["report_text"])
            self.assertNotIn(run2, det1["report_text"])
            self.assertGreaterEqual(len(det1["evidence"]), 3)
            self.assertTrue(det1["investigation"]["logs_ok"])
            self.assertTrue(det1["investigation"]["metrics_ok"])
            self.assertTrue(det1["investigation"]["deploys_ok"])
            self.assertEqual(det1["hypotheses"][0]["id"], "H1")
            self.assertEqual(det1["validation"]["status"], "passed")
            self.assertEqual(det2["status"], "awaiting_approval")
            self.assertEqual(det2["report_text"], "")

    def test_trueforge_adapter_error_before_verification_and_recovered_worker(self):
        def _mock_start(adapter_self, alert_payload, agent_name="incident-orchestrator"):
            run_id = alert_payload["incident_id"]
            events = self._build_turn_events(run_id, f"PROP-{run_id}-1")
            return TrueForgeAdapter._extract_paused_proposal(
                session_id=f"sess-{run_id}",
                turn_id=f"turn-{run_id}",
                agent_id="agent-1",
                events=events,
                executed_tools=["search_logs", "query_metrics", "get_deploy_history", "rank_root_causes", "validate_proposal"],
            )

        # 1. Active worker path: TrueForgeAdapterError when verification_result is None.
        with (
            patch.object(TrueForgeAdapter, "start_incident_turn", _mock_start),
            patch.object(TrueForgeAdapter, "submit_tool_approval", return_value="done"),
            patch.object(
                TrueForgeAdapter,
                "execute_approved_fix_via_mcp",
                side_effect=TrueForgeAdapterError("Actions MCP unreachable during Stage B2.2 test"),
            ),
        ):
            r1 = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
            self.assertEqual(r1.status_code, 200)
            run1, apr1 = r1.json()["id"], r1.json()["approval"]["approval_id"]

            dec1 = self.client.post(
                f"/api/approvals/{apr1}/decision",
                json={"decision": "approve", "approver": "alice", "reason": "go"},
                headers=self.headers,
            )
            self.assertEqual(dec1.status_code, 200, dec1.text)
            inc1 = dec1.json()["incident"]
            self.assertEqual(inc1["status"], "escalated")
            self.assertIsNone(inc1["verification"])
            self.assertIn("Actions MCP unreachable during Stage B2.2 test", inc1["report_text"])

            # Fail-closed approval replay must still return 409.
            replay = self.client.post(
                f"/api/approvals/{apr1}/decision",
                json={"decision": "approve", "approver": "alice", "reason": "replay"},
                headers=self.headers,
            )
            self.assertEqual(replay.status_code, 409)

            tl1 = self.client.get(f"/api/incidents/{run1}/timeline", headers=self.headers).json()["items"]
            esc_ev1 = [e for e in tl1 if e.get("event_id") == f"{run1}:incident.escalated:mcp:{apr1}"]
            self.assertEqual(len(esc_ev1), 1)
            self.assertEqual(esc_ev1[0]["outcome"], "ambiguous_or_failed")

            rows1 = {r["incident_id"]: r for r in self.ctrl.store.load_all_incidents()}
            self.assertIn("Actions MCP unreachable during Stage B2.2 test", rows1[run1]["report_text"] or "")
            sse1, _ = self.ctrl.bus.replay_since(0)
            self.assertTrue(
                any(
                    ev.event == "incident.updated"
                    and ev.data.get("incident_id") == run1
                    and ev.data.get("status") == "escalated"
                    and ev.data.get("reconciliation_required") is True
                    for ev in sse1
                )
            )

        # 2. Recovered worker path after Gateway restart.
        with patch.object(TrueForgeAdapter, "start_incident_turn", _mock_start):
            r2 = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
            self.assertEqual(r2.status_code, 200)
            run2, apr2 = r2.json()["id"], r2.json()["approval"]["approval_id"]

        ctrl2 = gw_app.GatewayController(store=gw_app.SQLiteGatewayStore(str(self.db_path)))
        app2 = gw_app.create_app(controller=ctrl2)
        app2.state.operator_auth = OperatorAuth(
            db_path=str(self.auth_db),
            username="stage_b2_admin",
            password="StageB2SecurePassword!99",
            secure_cookie=False,
        )
        with (
            TestClient(app2) as c2,
            patch.object(TrueForgeAdapter, "submit_tool_approval", return_value="done"),
            patch.object(
                TrueForgeAdapter,
                "execute_approved_fix_via_mcp",
                side_effect=TrueForgeAdapterError("Recovered Actions MCP timeout"),
            ),
        ):
            h2 = _login_client(c2)
            dec2 = c2.post(
                f"/api/approvals/{apr2}/decision",
                json={"decision": "approve", "approver": "bob", "reason": "recover"},
                headers=h2,
            )
            self.assertEqual(dec2.status_code, 200, dec2.text)
            inc2 = dec2.json()["incident"]
            self.assertEqual(inc2["status"], "escalated")
            self.assertIsNone(inc2["verification"])
            self.assertIn("Recovered Actions MCP timeout", inc2["report_text"])

            tl2 = c2.get(f"/api/incidents/{run2}/timeline", headers=h2).json()["items"]
            esc_ev2 = [e for e in tl2 if e.get("event_id") == f"{run2}:incident.escalated:mcp:{apr2}"]
            self.assertEqual(len(esc_ev2), 1)
            self.assertEqual(esc_ev2[0]["outcome"], "ambiguous_or_failed")

            rows2 = {r["incident_id"]: r for r in ctrl2.store.load_all_incidents()}
            self.assertEqual(rows2[run2]["status"], "ESCALATED")
            self.assertIn("Recovered Actions MCP timeout", rows2[run2]["report_text"] or "")
            sse2, _ = ctrl2.bus.replay_since(0)
            self.assertTrue(
                any(
                    ev.event == "incident.updated"
                    and ev.data.get("incident_id") == run2
                    and ev.data.get("status") == "escalated"
                    and ev.data.get("reconciliation_required") is True
                    for ev in sse2
                )
            )

    def test_worker_start_failure_rolls_back_reservation_preserving_existing_runs(self):
        def _mock_start(adapter_self, alert_payload, agent_name="incident-orchestrator"):
            run_id = alert_payload["incident_id"]
            events = self._build_turn_events(run_id, f"PROP-{run_id}-1")
            return TrueForgeAdapter._extract_paused_proposal(
                session_id=f"sess-{run_id}",
                turn_id=f"turn-{run_id}",
                agent_id="agent-1",
                events=events,
                executed_tools=["search_logs", "validate_proposal"],
            )

        with patch.object(TrueForgeAdapter, "start_incident_turn", _mock_start):
            ok_resp = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
        self.assertEqual(ok_resp.status_code, 200)
        existing_id = ok_resp.json()["id"]

        orig_start = gw_app.threading.Thread.start

        def _fail_worker_start(thread_self):
            if str(getattr(thread_self, "name", "")).startswith("GatewayOrch-"):
                raise RuntimeError("can't start new thread")
            return orig_start(thread_self)

        with patch.object(gw_app.threading.Thread, "start", autospec=True, side_effect=_fail_worker_start):
            fail_resp = self.client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=self.headers)
        self.assertEqual(fail_resp.status_code, 503)

        # In-memory and SQLite state remain strictly consistent with only existing_id present.
        self.assertEqual(list(self.ctrl.sessions.keys()), [existing_id])
        self.assertEqual(list(self.ctrl._approval_gates.keys()), [existing_id])
        self.assertEqual(list(self.ctrl.scenario_by_incident.keys()), [existing_id])
        self.assertEqual(self.ctrl.active_incident_id, existing_id)

        rows = self.ctrl.store.load_all_incidents()
        self.assertEqual([r["incident_id"] for r in rows], [existing_id])
        self.assertFalse(any(r["status"] == "INITIALIZE_INCIDENT" for r in rows))
        listed = self.client.get("/api/incidents", headers=self.headers).json()["items"]
        self.assertFalse(any(item["status"] == "investigating" or item.get("raw_status") == "INITIALIZE_INCIDENT" for item in listed))


if __name__ == "__main__":
    unittest.main()
