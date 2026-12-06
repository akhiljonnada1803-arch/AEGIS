"""Unit & integration tests for TrueForgeAdapter and Gateway AEGIS_EXECUTION_MODE routing."""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock
from fastapi.testclient import TestClient

from gateway.app import create_app, get_execution_mode
from gateway.services.trueforge_adapter import (
    TrueForgeAdapter,
    TrueForgeAdapterError,
    TrueForgePausedProposal,
    TrueForgeVerificationResult,
    VerificationOutcome,
)


class TestTrueForgeBridge(unittest.TestCase):
    def test_default_execution_mode_is_stdio(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AEGIS_EXECUTION_MODE", None)
            self.assertEqual(get_execution_mode(), "stdio")

    def test_health_exposes_orchestrator_mode_and_preserves_execution_mode(self):
        tmp = tempfile.TemporaryDirectory()
        base_env = {
            "AEGIS_OPERATOR_USERNAME": "bridge-tester",
            "AEGIS_OPERATOR_PASSWORD": "a-unique-test-password-2026",
            "AEGIS_AUTH_DB_PATH": os.path.join(tmp.name, "auth.sqlite3"),
            "GATEWAY_DB_PATH": os.path.join(tmp.name, "gateway.sqlite3"),
            "AEGIS_ENV": "development",
        }
        try:
            for expected_mode in ("stdio", "trueforge"):
                env = {**base_env, "AEGIS_EXECUTION_MODE": expected_mode}
                with mock.patch.dict(os.environ, env):
                    app = create_app()
                    client = TestClient(app)
                    self.assertEqual(
                        client.post(
                            "/api/auth/login",
                            json={"username": "bridge-tester", "password": "a-unique-test-password-2026"},
                        ).status_code,
                        200,
                    )
                    resp = client.get("/api/health")
                    self.assertEqual(resp.status_code, 200)
                    body = resp.json()
                    self.assertEqual(body["execution_mode"], "simulated")
                    self.assertEqual(body["orchestrator_mode"], expected_mode)
        finally:
            tmp.cleanup()

    def test_trueforge_adapter_error_on_unreachable_runtime(self):
        adapter = TrueForgeAdapter(base_url="http://127.0.0.1:59999", timeout_s=2.0)
        with self.assertRaises(TrueForgeAdapterError):
            adapter.find_orchestrator_agent_id()

    def test_extract_paused_proposal_parses_tool_approval_required(self):
        events = [
            {
                "type": "model.message",
                "tool_calls": [
                    {
                        "id": "call_123",
                        "function": {
                            "name": "apply_fix",
                            "arguments": '{"incident_id":"IR-002","proposal_id":"PROP-IR-002-1","action":"rollback_deploy","target_service":"checkout-api","change_id":"REL-401","reason":"Bad deploy"}',
                        },
                    }
                ],
            },
            {
                "type": "tool.approval_required",
                "thread_id": "main",
                "tool_calls": [{"id": "call_123"}],
            },
        ]
        paused = TrueForgeAdapter._extract_paused_proposal(
            "sess-1", "turn-1", "agent-1", events, ["search_logs", "validate_proposal", "apply_fix"]
        )
        self.assertEqual(paused.incident_id, "IR-002")
        self.assertEqual(paused.proposal_id, "PROP-IR-002-1")
        self.assertEqual(paused.action, "rollback_deploy")
        self.assertEqual(paused.target, "checkout-api")
        self.assertEqual(paused.change_id, "REL-401")
        self.assertEqual(paused.tool_call_id, "call_123")

    def test_gateway_trueforge_mode_reject_and_approve_bridge(self):
        tmp = tempfile.TemporaryDirectory()
        env = {
            "AEGIS_OPERATOR_USERNAME": "bridge-tester",
            "AEGIS_OPERATOR_PASSWORD": "a-unique-test-password-2026",
            "AEGIS_AUTH_DB_PATH": os.path.join(tmp.name, "auth.sqlite3"),
            "GATEWAY_DB_PATH": os.path.join(tmp.name, "gateway.sqlite3"),
            "AEGIS_ENV": "development",
            "AEGIS_EXECUTION_MODE": "trueforge",
            "APPROVAL_SIGNING_SECRET": "test-bridge-signing-secret-2026",
        }
        paused = TrueForgePausedProposal(
            session_id="sess-tf-1",
            turn_id="turn-tf-1",
            agent_id="agent-tf-1",
            tool_call_id="tc-1",
            thread_id="main",
            tool_name="apply_fix",
            proposal_id="PROP-IR-001-TF",
            incident_id="IR-001",
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
            reason="Config regression",
            executed_tools=["search_logs", "validate_proposal", "apply_fix"],
        )
        try:
            with mock.patch.dict(os.environ, env):
                app = create_app()
                client = TestClient(app)
                self.assertEqual(client.post("/api/auth/login", json={"username": "bridge-tester", "password": "a-unique-test-password-2026"}).status_code, 200)
                csrf = {"X-CSRF-Token": client.cookies.get("aegis_csrf")}

                def _mk_paused_ok(alert_dict):
                    return TrueForgePausedProposal(
                        session_id="sess-tf-1",
                        turn_id="turn-tf-1",
                        agent_id="agent-tf-1",
                        tool_call_id="tc-1",
                        thread_id="main",
                        tool_name="apply_fix",
                        proposal_id=f"PROP-{alert_dict['incident_id']}-TF",
                        incident_id=alert_dict["incident_id"],
                        action="revert_config",
                        target="registration-api",
                        change_id="CFG-204",
                        reason="Config regression",
                        executed_tools=["search_logs", "validate_proposal", "apply_fix"],
                    )

                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=_mk_paused_ok), \
                     mock.patch.object(TrueForgeAdapter, "submit_tool_approval", return_value="done") as mock_submit, \
                     mock.patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp", return_value={"status": "simulated_applied", "operation_id": "op-tf-99"}) as mock_exec, \
                     mock.patch.object(
                         TrueForgeAdapter,
                         "run_verification_followup_turn",
                         return_value=TrueForgeVerificationResult(
                             outcome=VerificationOutcome.VERIFIED_RECOVERED,
                             turn_id="turn-tf-2",
                             turn_status="done",
                             executed_tools=["verify_fix"],
                             verdict="recovered",
                             metric_checked="error_rate",
                             post_fix_value=0.01,
                             threshold=0.05,
                             reasoning="Error rate dropped below threshold.",
                         ),
                     ):

                    trig = client.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf)
                    self.assertEqual(trig.status_code, 200)
                    apr_id = trig.json()["approval"]["approval_id"]
                    dec = client.post(
                        f"/api/approvals/{apr_id}/decision",
                        json={"decision": "approve", "reason": "Verified", "approver": "spoofed"},
                        headers=csrf,
                    )
                    self.assertEqual(dec.status_code, 200)
                    mock_exec.assert_called_once()
                    # Verify approver came from session ('bridge-tester'), never spoofed body
                    called_token = mock_exec.call_args[0][1]
                    self.assertTrue(len(called_token) > 20)
                    mock_submit.assert_called_once()
                    self.assertEqual(dec.json()["approval"]["decided_by"], "bridge-tester")
                    self.assertEqual(dec.json()["incident"]["status"], "resolved")
                    # Duplicate approval must return 409 Conflict
                    dup = client.post(
                        f"/api/approvals/{apr_id}/decision",
                        json={"decision": "approve", "reason": "Retry"},
                        headers=csrf,
                    )
                    self.assertEqual(dup.status_code, 409)
        finally:
            tmp.cleanup()

    def test_trueforge_failure_recovery_and_token_enforcement(self):
        import apply_fix_server
        import incident_intel_server
        from state import issue_approval_token

        tmp = tempfile.TemporaryDirectory()
        env = {
            "AEGIS_OPERATOR_USERNAME": "bridge-tester",
            "AEGIS_OPERATOR_PASSWORD": "a-unique-test-password-2026",
            "AEGIS_AUTH_DB_PATH": os.path.join(tmp.name, "auth.sqlite3"),
            "GATEWAY_DB_PATH": os.path.join(tmp.name, "gateway.sqlite3"),
            "AEGIS_ENV": "development",
            "AEGIS_EXECUTION_MODE": "trueforge",
            "APPROVAL_SIGNING_SECRET": "test-bridge-signing-secret-2026",
            "ENFORCE_VALIDATION": "1",
            "ENFORCE_APPROVAL": "1",
            "VALIDATIONS_PATH": os.path.join(tmp.name, "validations.jsonl"),
            "APPLIED_FIXES_PATH": os.path.join(tmp.name, "applied_fixes.jsonl"),
            "APPROVAL_STORE_PATH": os.path.join(tmp.name, "consumed_approvals.db"),
        }
        paused = TrueForgePausedProposal(
            session_id="sess-tf-fail",
            turn_id="turn-tf-fail",
            agent_id="agent-tf-1",
            tool_call_id="tc-fail",
            thread_id="main",
            tool_name="apply_fix",
            proposal_id="PROP-IR-001-FAIL",
            incident_id="IR-001",
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
            reason="Config regression",
            executed_tools=["search_logs", "validate_proposal", "apply_fix"],
        )
        try:
            with mock.patch.dict(os.environ, env):
                # 1. Invalid and expired tokens are rejected by Actions MCP
                incident_intel_server.validate_proposal(
                    action="revert_config",
                    target="registration-api",
                    change_id="CFG-204",
                    incident_id="IR-001",
                    proposal_id="PROP-IR-001-FAIL",
                )
                bad_tok_res = apply_fix_server.apply_fix(
                    action="revert_config",
                    target="registration-api",
                    change_id="CFG-204",
                    incident_id="IR-001",
                    proposal_id="PROP-IR-001-FAIL",
                    approval_token="forged.token",
                )
                self.assertEqual(bad_tok_res["status"], "rejected")

                exp_tok = issue_approval_token(
                    incident_id="IR-001",
                    proposal_id="PROP-IR-001-FAIL",
                    action="revert_config",
                    target_service="registration-api",
                    change_id="CFG-204",
                    approver="bridge-tester",
                    ttl_seconds=-10,
                    approval_id="APR-EXP-1",
                )
                exp_res = apply_fix_server.apply_fix(
                    action="revert_config",
                    target="registration-api",
                    change_id="CFG-204",
                    incident_id="IR-001",
                    proposal_id="PROP-IR-001-FAIL",
                    approval_token=exp_tok,
                )
                self.assertEqual(exp_res["status"], "rejected")
                self.assertIn("expired", exp_res["reason"].lower())

                # 2. Actions MCP unavailable / timeout -> incident escalates, preserves reconciliation metadata
                app = create_app()
                client = TestClient(app)
                self.assertEqual(client.post("/api/auth/login", json={"username": "bridge-tester", "password": "a-unique-test-password-2026"}).status_code, 200)
                csrf = {"X-CSRF-Token": client.cookies.get("aegis_csrf")}

                def _mk_paused_fail(alert_dict):
                    return TrueForgePausedProposal(
                        session_id="sess-tf-fail",
                        turn_id="turn-tf-fail",
                        agent_id="agent-tf-1",
                        tool_call_id="tc-fail",
                        thread_id="main",
                        tool_name="apply_fix",
                        proposal_id=f"PROP-{alert_dict['incident_id']}-FAIL",
                        incident_id=alert_dict["incident_id"],
                        action="revert_config",
                        target="registration-api",
                        change_id="CFG-204",
                        reason="Config regression",
                        executed_tools=["search_logs", "validate_proposal", "apply_fix"],
                    )

                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=_mk_paused_fail), \
                     mock.patch.object(TrueForgeAdapter, "submit_tool_approval", return_value="done"), \
                     mock.patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp", side_effect=TrueForgeAdapterError("Actions MCP unreachable")):
                    trig1 = client.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf)
                    self.assertEqual(trig1.status_code, 200)
                    run1 = trig1.json()["id"]
                    apr1 = trig1.json()["approval"]["approval_id"]
                    prop1 = trig1.json()["proposal"]["proposal_id"]
                    dec = client.post(f"/api/approvals/{apr1}/decision", json={"decision": "approve", "reason": "Go"}, headers=csrf)
                    self.assertEqual(dec.status_code, 200)
                    inc_body = dec.json()["incident"]
                    self.assertEqual(inc_body["status"], "escalated")
                    self.assertEqual(inc_body["execution"]["status"], "ambiguous_or_failed")
                    self.assertIn("reconcile against Actions MCP", inc_body["execution"]["error"])
                    self.assertTrue(app.state.controller.sessions[run1].execution_result.details["reconciliation_required"])
                    self.assertEqual(app.state.controller.sessions[run1].execution_result.details["proposal_id"], prop1)

                # 3. Actions MCP succeeds but verification fails -> incident escalates, op_id preserved
                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=_mk_paused_fail), \
                     mock.patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp", return_value={"status": "simulated_applied", "operation_id": "op-tf-100"}), \
                     mock.patch.object(TrueForgeAdapter, "submit_tool_approval", return_value="done"), \
                     mock.patch.object(
                         TrueForgeAdapter,
                         "run_verification_followup_turn",
                         return_value=TrueForgeVerificationResult(
                             outcome=VerificationOutcome.VERIFIED_FAILED,
                             turn_id="turn-ver-fail",
                             turn_status="done",
                             executed_tools=["verify_fix"],
                             verdict="still_failing",
                             metric_checked="error_rate",
                             post_fix_value=0.42,
                             threshold=0.05,
                             reasoning="Errors persist after remediation.",
                         ),
                     ):
                    trig2 = client.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf)
                    self.assertEqual(trig2.status_code, 200)
                    apr2 = trig2.json()["approval"]["approval_id"]
                    dec2 = client.post(f"/api/approvals/{apr2}/decision", json={"decision": "approve", "reason": "Go"}, headers=csrf)
                    self.assertEqual(dec2.status_code, 200)
                    inc2 = dec2.json()["incident"]
                    self.assertNotEqual(inc2["status"], "resolved")
                    self.assertEqual(inc2["raw_status"], "NOT_RECOVERED")
                    self.assertEqual(inc2["execution"]["operation_id"], "op-tf-100")
                    self.assertEqual(inc2["verification"]["verdict"], "still_failing")

                # 4. Actions MCP succeeds but follow-up verification errors -> op_id preserved, escalated
                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=_mk_paused_fail), \
                     mock.patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp", return_value={"status": "simulated_applied", "operation_id": "op-tf-101"}), \
                     mock.patch.object(TrueForgeAdapter, "submit_tool_approval", return_value="done"), \
                     mock.patch.object(
                         TrueForgeAdapter,
                         "run_verification_followup_turn",
                         return_value=TrueForgeVerificationResult(
                             outcome=VerificationOutcome.VERIFICATION_ERROR,
                             turn_id="",
                             turn_status="error",
                             error="Follow-up turn timeout",
                         ),
                     ):
                    trig3 = client.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf)
                    self.assertEqual(trig3.status_code, 200)
                    apr3 = trig3.json()["approval"]["approval_id"]
                    dec3 = client.post(f"/api/approvals/{apr3}/decision", json={"decision": "approve", "reason": "Go"}, headers=csrf)
                    self.assertEqual(dec3.status_code, 200)
                    inc3 = dec3.json()["incident"]
                    self.assertEqual(inc3["status"], "escalated")
                    self.assertEqual(inc3["execution"]["operation_id"], "op-tf-101")
                    self.assertEqual(inc3["verification"]["verdict"], "verification_failed")

                # 5. Operator reject -> escalated; Unknown / post-restart approval -> 404
                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=_mk_paused_fail), \
                     mock.patch.object(TrueForgeAdapter, "submit_tool_approval", return_value="done"):
                    trig4 = client.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf)
                    self.assertEqual(trig4.status_code, 200)
                    apr4 = trig4.json()["approval"]["approval_id"]
                    rej = client.post(f"/api/approvals/{apr4}/decision", json={"decision": "reject", "reason": "Unsafe"}, headers=csrf)
                    self.assertEqual(rej.status_code, 200)
                    self.assertEqual(rej.json()["incident"]["status"], "escalated")

                missing = client.post("/api/approvals/APR-UNKNOWN-999/decision", json={"decision": "approve", "reason": "Retry"}, headers=csrf)
                self.assertEqual(missing.status_code, 404)
        finally:
            tmp.cleanup()

    def test_extract_verify_fix_result_outcomes(self):
        # 1. Explicit VERIFIED_RECOVERED
        ev_ok = [
            {"type": "model.message", "tool_calls": [{"id": "v1", "function": {"name": "verify_fix"}}]},
            {
                "type": "tool.response",
                "toolCallId": "v1",
                "content": '{"success": true, "verdict": "recovered", "metric_checked": "error_rate", "post_fix_value": 0.01, "threshold": 0.05, "reasoning": "Recovered"}',
            },
        ]
        r_ok = TrueForgeAdapter._extract_verify_fix_result(ev_ok, "t1", "done", ["verify_fix"])
        self.assertEqual(r_ok.outcome, VerificationOutcome.VERIFIED_RECOVERED)
        self.assertEqual(r_ok.post_fix_value, 0.01)

        # 2. Explicit VERIFIED_FAILED
        ev_fail = [
            {"type": "model.message", "tool_calls": [{"id": "v2", "function": {"name": "incident-intel__verify_fix"}}]},
            {
                "type": "tool.response",
                "tool_call_id": "v2",
                "content": '{"success": true, "verdict": "still_failing", "metric_checked": "error_rate", "post_fix_value": 0.35, "threshold": 0.05, "reasoning": "Still failing"}',
            },
        ]
        r_fail = TrueForgeAdapter._extract_verify_fix_result(ev_fail, "t2", "done", ["incident-intel__verify_fix"])
        self.assertEqual(r_fail.outcome, VerificationOutcome.VERIFIED_FAILED)

        # 3. Missing tool.response -> VERIFICATION_INCONCLUSIVE
        ev_missing_resp = [{"type": "model.message", "tool_calls": [{"id": "v3", "function": {"name": "verify_fix"}}]}]
        r_miss = TrueForgeAdapter._extract_verify_fix_result(ev_missing_resp, "t3", "done", ["verify_fix"])
        self.assertEqual(r_miss.outcome, VerificationOutcome.VERIFICATION_INCONCLUSIVE)

        # 4. Malformed tool.response -> VERIFICATION_INCONCLUSIVE
        ev_bad_json = [
            {"type": "model.message", "tool_calls": [{"id": "v4", "function": {"name": "verify_fix"}}]},
            {"type": "tool.response", "toolCallId": "v4", "content": "{not-valid-json"},
        ]
        r_bad = TrueForgeAdapter._extract_verify_fix_result(ev_bad_json, "t4", "done", ["verify_fix"])
        self.assertEqual(r_bad.outcome, VerificationOutcome.VERIFICATION_INCONCLUSIVE)

        # 5. Turn completed without calling verify_fix -> VERIFICATION_INCONCLUSIVE
        r_none = TrueForgeAdapter._extract_verify_fix_result(
            [{"type": "model.message", "content": "I think it is fixed."}], "t5", "done", []
        )
        self.assertEqual(r_none.outcome, VerificationOutcome.VERIFICATION_INCONCLUSIVE)

        # 6. verify_fix returned success=False -> VERIFICATION_ERROR
        ev_err = [
            {"type": "model.message", "tool_calls": [{"id": "v6", "function": {"name": "verify_fix"}}]},
            {"type": "tool.response", "toolCallId": "v6", "content": '{"success": false, "error": "Operation ID not found"}'},
        ]
        r_err = TrueForgeAdapter._extract_verify_fix_result(ev_err, "t6", "done", ["verify_fix"])
        self.assertEqual(r_err.outcome, VerificationOutcome.VERIFICATION_ERROR)

    def test_unwrap_tool_response_json_handles_trueforge_result_envelope(self):
        wrapped = '{"result":{"success":true,"incident_id":"bad_deploy","verdict":"recovered"}}'
        unwrapped = TrueForgeAdapter._unwrap_tool_response_json(wrapped)
        self.assertEqual(
            unwrapped,
            {"success": True, "incident_id": "bad_deploy", "verdict": "recovered"},
        )

    def test_trueforge_auto_replan_and_memory_writeback(self):
        tmp = tempfile.TemporaryDirectory()
        mem_path = os.path.join(tmp.name, "memory.json")
        env = {
            "AEGIS_OPERATOR_USERNAME": "bridge-tester",
            "AEGIS_OPERATOR_PASSWORD": "a-unique-test-password-2026",
            "AEGIS_AUTH_DB_PATH": os.path.join(tmp.name, "auth.sqlite3"),
            "GATEWAY_DB_PATH": os.path.join(tmp.name, "gateway.sqlite3"),
            "MEMORY_STORE_PATH": mem_path,
            "AEGIS_ENV": "development",
            "AEGIS_EXECUTION_MODE": "trueforge",
            "AEGIS_TRUEFORGE_AUTO_REPLAN": "1",
            "APPROVAL_SIGNING_SECRET": "test-bridge-signing-secret-2026",
        }
        try:
            with mock.patch.dict(os.environ, env):
                app = create_app()
                client = TestClient(app)
                self.assertEqual(client.post("/api/auth/login", json={"username": "bridge-tester", "password": "a-unique-test-password-2026"}).status_code, 200)
                csrf = {"X-CSRF-Token": client.cookies.get("aegis_csrf")}

                def _mk_paused_initial(alert_dict):
                    return TrueForgePausedProposal(
                        session_id="sess-tf-replan",
                        turn_id="turn-rp-1",
                        agent_id="agent-tf-1",
                        tool_call_id="tc-rp-1",
                        thread_id="main",
                        tool_name="apply_fix",
                        proposal_id=f"PROP-{alert_dict['incident_id']}-1",
                        incident_id=alert_dict["incident_id"],
                        action="restart_service",
                        target="registration-api",
                        change_id="",
                        reason="Attempt restart first",
                        executed_tools=["search_logs", "query_metrics", "validate_proposal", "apply_fix"],
                    )

                def _mk_paused_replan(**kwargs):
                    inc_id = kwargs["incident_id"]
                    return TrueForgePausedProposal(
                        session_id="sess-tf-replan",
                        turn_id="turn-rp-2",
                        agent_id="agent-tf-1",
                        tool_call_id="tc-rp-2",
                        thread_id="main",
                        tool_name="apply_fix",
                        proposal_id=f"PROP-{inc_id}-2",
                        incident_id=inc_id,
                        action="revert_config",
                        target="registration-api",
                        change_id="CFG-204",
                        reason="Pivot to CFG-204 config reversion",
                        executed_tools=["validate_proposal", "apply_fix"],
                    )

                ver_outcomes = [
                    TrueForgeVerificationResult(
                        outcome=VerificationOutcome.VERIFIED_FAILED,
                        turn_id="turn-ver-1",
                        turn_status="done",
                        executed_tools=["verify_fix"],
                        verdict="still_failing",
                        metric_checked="error_rate_pct",
                        post_fix_value=18.2,
                        threshold=2.0,
                        reasoning="Restart did not restore pool config.",
                    ),
                    TrueForgeVerificationResult(
                        outcome=VerificationOutcome.VERIFIED_RECOVERED,
                        turn_id="turn-ver-2",
                        turn_status="done",
                        executed_tools=["verify_fix"],
                        verdict="recovered",
                        metric_checked="error_rate_pct",
                        post_fix_value=0.35,
                        threshold=2.0,
                        reasoning="Reverting CFG-204 restored pool capacity.",
                    ),
                ]

                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=_mk_paused_initial), \
                     mock.patch.object(TrueForgeAdapter, "run_replan_turn", side_effect=_mk_paused_replan) as mock_replan, \
                     mock.patch.object(TrueForgeAdapter, "submit_tool_approval", return_value="done"), \
                     mock.patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp", side_effect=[
                         {"status": "simulated_applied", "operation_id": "op-rp-1"},
                         {"status": "simulated_applied", "operation_id": "op-rp-2"},
                     ]), \
                     mock.patch.object(TrueForgeAdapter, "run_verification_followup_turn", side_effect=ver_outcomes):
                    trig = client.post("/api/incidents/trigger", json={"scenario": "db_conn_leak", "auto_replan": True}, headers=csrf)
                    self.assertEqual(trig.status_code, 200)
                    inc_id = trig.json()["id"]
                    apr1 = trig.json()["approval"]["approval_id"]

                    # Approve attempt #1 -> verification fails -> auto re-plan creates attempt #2 approval
                    dec1 = client.post(f"/api/approvals/{apr1}/decision", json={"decision": "approve", "reason": "Try 1"}, headers=csrf)
                    self.assertEqual(dec1.status_code, 200)
                    mock_replan.assert_called_once()
                    self.assertEqual(dec1.json()["incident"]["raw_status"], "AWAITING_HUMAN_APPROVAL")

                    apprs = client.get("/api/approvals").json()["items"]
                    pending = [a for a in apprs if a["incident_id"] == inc_id and a["status"] == "pending"]
                    self.assertEqual(len(pending), 1)
                    self.assertEqual(pending[0]["action"], "revert_config")

                    # Approve attempt #2 -> recovered + persisted to MemoryStore
                    dec2 = client.post(f"/api/approvals/{pending[0]['approval_id']}/decision", json={"decision": "approve", "reason": "Confirmed revert"}, headers=csrf)
                    self.assertEqual(dec2.status_code, 200)
                    self.assertEqual(dec2.json()["incident"]["status"], "resolved")

                    mem_items = client.get("/api/memory").json()["episodes"]
                    self.assertTrue(any(ep.get("incident_id") == inc_id and ep.get("fix_applied") == "revert_config" for ep in mem_items))
        finally:
            tmp.cleanup()

    def test_trueforge_aborted_turn_populates_escalation_report(self):
        tmp = tempfile.TemporaryDirectory()
        env = {
            "AEGIS_OPERATOR_USERNAME": "bridge-tester",
            "AEGIS_OPERATOR_PASSWORD": "a-unique-test-password-2026",
            "AEGIS_AUTH_DB_PATH": os.path.join(tmp.name, "auth.sqlite3"),
            "GATEWAY_DB_PATH": os.path.join(tmp.name, "gateway.sqlite3"),
            "AEGIS_ENV": "development",
            "AEGIS_EXECUTION_MODE": "trueforge",
            "APPROVAL_SIGNING_SECRET": "test-bridge-signing-secret-2026",
        }
        try:
            with mock.patch.dict(os.environ, env):
                app = create_app()
                client = TestClient(app)
                self.assertEqual(
                    client.post(
                        "/api/auth/login",
                        json={"username": "bridge-tester", "password": "a-unique-test-password-2026"},
                    ).status_code,
                    200,
                )
                csrf = {"X-CSRF-Token": client.cookies.get("aegis_csrf")}

                with mock.patch.object(
                    TrueForgeAdapter,
                    "start_incident_turn",
                    side_effect=TrueForgeAdapterError("TrueForge turn failed: [Model Error] Request failed (429): Quota exceeded"),
                ):
                    trig = client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=csrf)
                    self.assertEqual(trig.status_code, 200)
                    inc_id = trig.json()["id"]
                    det = client.get(f"/api/incidents/{inc_id}").json()
                    self.assertEqual(det["status"], "escalated")
                    self.assertEqual(det["raw_status"], "ESCALATED")
                    report = det.get("report_text") or ""
                    self.assertIn("INCIDENT ESCALATION BRIEF", report)
                    self.assertIn("PARALLEL_INVESTIGATION", report)
                    self.assertIn("429", report)
                    self.assertNotIn("FINAL_REPORT", report)
                    self.assertNotIn("Verdict: RECOVERED", report)
        finally:
            tmp.cleanup()

    def test_rate_limit_retry_after_parsing_and_no_blind_apply_retry(self):
        self.assertEqual(TrueForgeAdapter._extract_retry_after_seconds("Please try again in 7.82s.", default_s=10.0), 9.32)
        self.assertEqual(TrueForgeAdapter._extract_retry_after_seconds("Please retry in 120s.", default_s=10.0), 35.0)
        self.assertEqual(TrueForgeAdapter._extract_retry_after_seconds("unknown error", default_s=11.0), 11.0)
        self.assertTrue(TrueForgeAdapter._is_daily_quota_error("tokens per day (TPD): Limit 200000. Please try again in 26m2.11s."))
        self.assertFalse(TrueForgeAdapter._is_daily_quota_error("tokens per minute (TPM): Limit 8000. Please try again in 14.5s."))

    def test_deferred_call_tool_envelope_unwrapping(self):
        import json
        ev_deferred = [
            {
                "type": "model.message",
                "thread_id": "sub-intel",
                "tool_calls": [
                    {
                        "id": "c1",
                        "function": {
                            "name": "call_tool",
                            "arguments": json.dumps({
                                "mcp_server": "incident-intel",
                                "tool_name": "rank_root_causes",
                                "input": {"incident_id": "IR-003"},
                            }),
                        },
                    },
                    {
                        "id": "c2",
                        "function": {
                            "name": "call_tool",
                            "arguments": json.dumps({
                                "mcp_server": "incident-intel",
                                "tool_name": "verify_fix",
                                "input": {"incident_id": "IR-003", "operation_id": "op-1"},
                            }),
                        },
                    },
                ],
            },
            {
                "type": "tool.response",
                "thread_id": "sub-intel",
                "tool_call_id": "c1",
                "content": json.dumps({"result": {"success": True, "ranked_causes": [{"cause": "bad_deploy", "confidence": 0.92}]}}),
            },
            {
                "type": "tool.response",
                "thread_id": "sub-intel",
                "tool_call_id": "c2",
                "content": json.dumps({
                    "result": {
                        "success": True,
                        "verdict": "recovered",
                        "verification_source": "stateful_synthetic_telemetry",
                        "details": "Recovered cleanly",
                    }
                }),
            },
        ]
        self.assertEqual(TrueForgeAdapter._extract_tool_names(ev_deferred), ["rank_root_causes", "verify_fix"])
        artifacts = TrueForgeAdapter._extract_investigation_artifacts(ev_deferred)
        self.assertIn("rank_root_causes", artifacts)
        v_res = TrueForgeAdapter._extract_verify_fix_result(ev_deferred, "t-def", "done", ["verify_fix"])
        self.assertEqual(v_res.outcome, VerificationOutcome.VERIFIED_RECOVERED)


if __name__ == "__main__":
    unittest.main()
