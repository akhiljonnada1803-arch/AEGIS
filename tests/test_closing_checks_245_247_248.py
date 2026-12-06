"""Closing verification tests for Phases 2.4.5, 2.4.7, and 2.4.8."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from types import SimpleNamespace
import apply_fix_server
from evidence_mcp_server import query_metrics
from gateway.app import create_app
from incident_intel_server import record_incident_resolution, validate_proposal, verify_fix
from mcp_client import MCPClientConfig, MCPClientManager, MCPConnectionConfig
from security.key_manager import KeyManagementError
from security.process_isolation import build_subprocess_env
from state import AlertDetails, ApprovalDecision, HumanApprovalRecord, IncidentState, issue_approval_token
from storage.encrypted_records import append_jsonl_record, encryption_at_rest_enabled


class TestClosingChecks245_247_248(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis_closing_")
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_real_mcp_children_log_matching_security_mode_with_minimized_env(self) -> None:
        """(A) Real MCP server subprocesses inherit gateway security flags via allowlist and log effective mode without secrets."""
        key_b64 = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
        parent_env = {
            **os.environ,
            "ENFORCE_VALIDATION": "1",
            "ENFORCE_APPROVAL": "1",
            "AEGIS_ENV": "development",
            "PRODUCTION_MODE": "0",
            "AEGIS_ENCRYPT_AT_REST": "1",
            "AEGIS_STRICT_ENCRYPTED_READ": "1",
            "AEGIS_USE_RUST_LEDGER_INDEX": "1",
            "AEGIS_DATA_ENCRYPTION_KEY": key_b64,
            "APPROVAL_SIGNING_SECRET": "closing-check-signing-secret",
            "ACTIONS_MCP_TOKEN": "closing-check-actions-token",
            "GROQ_API_KEY": "gsk_should_never_appear",
            "APPLIED_FIXES_PATH": str(self.tmp_dir / "applied_fixes.jsonl"),
            "VALIDATIONS_PATH": str(self.tmp_dir / "validations.jsonl"),
            "APPROVAL_STORE_PATH": str(self.tmp_dir / "approvals.db"),
            "MEMORY_STORE_PATH": str(self.tmp_dir / "memory.json"),
        }

        for server_name, script in (
            ("incident-actions", "apply_fix_server.py"),
            ("incident-intel", "incident_intel_server.py"),
            ("incident-evidence", "evidence_mcp_server.py"),
        ):
            child_env = build_subprocess_env(purpose="mcp", server_name=server_name, source_env=parent_env)
            proc = subprocess.Popen(
                [sys.executable, script, "stdio"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=child_env,
            )
            try:
                assert proc.stdin is not None
                proc.stdin.close()
                _out, err = proc.communicate(timeout=10)
            except Exception:
                proc.kill()
                raise

            self.assertNotIn("closing-check-signing-secret", err)
            self.assertNotIn("closing-check-actions-token", err)
            self.assertNotIn("gsk_should_never_appear", err)
            self.assertNotIn(key_b64, err)

            mode_events = []
            for line in err.splitlines():
                line_s = line.strip()
                if not line_s.startswith("{"):
                    continue
                try:
                    ev = json.loads(line_s)
                except Exception:
                    continue
                if ev.get("event_type") == "mcp.security.mode":
                    mode_events.append(ev)

            self.assertEqual(len(mode_events), 1, f"{script} did not log mcp.security.mode on stderr: {err}")
            ev = mode_events[0]
            self.assertEqual(ev.get("production_mode"), False)
            if script in ("apply_fix_server.py", "incident_intel_server.py"):
                self.assertEqual(ev.get("encryption_at_rest"), True)
                if script == "apply_fix_server.py":
                    # Rust ledger index is disabled when encryption-at-rest is active
                    self.assertEqual(ev.get("rust_ledger_index"), False)
            if script == "apply_fix_server.py":
                self.assertEqual(ev.get("enforce_validation"), True)
                self.assertEqual(ev.get("enforce_approval"), True)

    def test_b_real_mcp_subprocesses_full_flow_with_minimised_env(self) -> None:
        """(B) Full validate -> approve -> apply_fix -> verify_fix -> record_incident_resolution through real MCP subprocesses."""
        cfg = MCPClientConfig(
            servers=[
                MCPConnectionConfig(
                    name="incident-evidence",
                    transport="stdio",
                    command=sys.executable,
                    args=["evidence_mcp_server.py", "stdio"],
                    permissions="read_only",
                    timeout_seconds=15.0,
                ),
                MCPConnectionConfig(
                    name="incident-intel",
                    transport="stdio",
                    command=sys.executable,
                    args=["incident_intel_server.py", "stdio"],
                    permissions="read_only",
                    timeout_seconds=15.0,
                ),
                MCPConnectionConfig(
                    name="incident-actions",
                    transport="stdio",
                    command=sys.executable,
                    args=["apply_fix_server.py", "stdio"],
                    permissions="action",
                    timeout_seconds=15.0,
                ),
            ],
            audit_log_path=str(self.tmp_dir / "mcp_audit.jsonl"),
        )
        env_overrides = {
            "APPLIED_FIXES_PATH": str(self.tmp_dir / "applied_fixes.jsonl"),
            "VALIDATIONS_PATH": str(self.tmp_dir / "validations.jsonl"),
            "APPROVAL_STORE_PATH": str(self.tmp_dir / "approvals.db"),
            "MEMORY_STORE_PATH": str(self.tmp_dir / "memory.json"),
            "APPROVAL_SIGNING_SECRET": "closing-b-signing-secret",
            "ACTIONS_MCP_TOKEN": "closing-b-actions-token",
            "GROQ_API_KEY": "gsk_unrelated_secret",
            "ENFORCE_VALIDATION": "1",
            "ENFORCE_APPROVAL": "1",
            "PRODUCTION_MODE": "0",
        }

        def _unwrap(res: dict) -> dict:
            if isinstance(res, dict) and "result" in res and isinstance(res["result"], dict):
                return res["result"]
            if isinstance(res, dict) and "content" in res and isinstance(res["content"], list) and res["content"]:
                txt = res["content"][0].get("text", "")
                if isinstance(txt, str) and txt.strip().startswith("{"):
                    return json.loads(txt)
            return res

        with mock.patch.dict(os.environ, env_overrides, clear=False):
            mgr = MCPClientManager(config=cfg)
            mgr.initialize()
            approved_state = IncidentState(
                incident_id="db_conn_leak",
                severity="critical",
                alert=AlertDetails(
                    incident_id="db_conn_leak",
                    alert_name="db_pool_exhausted",
                    service="registration-api",
                    severity="critical",
                    triggered_at="2026-12-06T00:00:00Z",
                    metric="db_connections_active",
                    value=10.0,
                    threshold=9.0,
                    description="DB pool exhausted",
                ),
                approval_status=HumanApprovalRecord(
                    decision=ApprovalDecision.APPROVED,
                    approver="closing-operator",
                ),
            )
            try:
                for idx, (scenario, act, cid) in enumerate(
                    (("db_conn_leak", "revert_config", "CFG-204"), ("db_conn_leak_repeat", "revert_config", "CFG-211")),
                    start=1,
                ):
                    prop_id = f"PROP-SUB-{idx}"
                    val = _unwrap(
                        mgr.invoke_tool(
                            "validate_proposal",
                            {
                                "incident_id": scenario,
                                "action": act,
                                "target": "registration-api",
                                "change_id": cid,
                                "proposal_id": prop_id,
                            },
                        )
                    )
                    self.assertEqual(val.get("status"), "passed", val)

                    tok = issue_approval_token(
                        scenario,
                        prop_id,
                        act,
                        "registration-api",
                        cid,
                        approver="closing-operator",
                        approval_id=f"APR-SUB-{idx}",
                    )

                    missing_res = _unwrap(
                        mgr.invoke_tool(
                            "apply_fix",
                            {
                                "action": act,
                                "target": "registration-api",
                                "change_id": cid,
                                "incident_id": scenario,
                                "proposal_id": prop_id,
                                "approval_token": "",
                            },
                            incident_state=approved_state,
                        )
                    )
                    self.assertEqual(missing_res.get("status"), "rejected", missing_res)

                    tampered_res = _unwrap(
                        mgr.invoke_tool(
                            "apply_fix",
                            {
                                "action": act,
                                "target": "registration-api",
                                "change_id": cid,
                                "incident_id": scenario,
                                "proposal_id": prop_id,
                                "approval_token": tok + "tamper",
                            },
                            incident_state=approved_state,
                        )
                    )
                    self.assertEqual(tampered_res.get("status"), "rejected", tampered_res)

                    applied = _unwrap(
                        mgr.invoke_tool(
                            "apply_fix",
                            {
                                "action": act,
                                "target": "registration-api",
                                "change_id": cid,
                                "incident_id": scenario,
                                "proposal_id": prop_id,
                                "approval_token": tok,
                            },
                            incident_state=approved_state,
                        )
                    )
                    self.assertEqual(applied.get("status"), "simulated_applied", applied)
                    op_id = applied["operation_id"]

                    vf = _unwrap(
                        mgr.invoke_tool(
                            "verify_fix",
                            {"incident_id": scenario, "operation_id": op_id},
                        )
                    )
                    self.assertEqual(vf.get("verdict"), "recovered", vf)

                    rec = _unwrap(
                        mgr.invoke_tool(
                            "record_incident_resolution",
                            {
                                "incident_id": scenario,
                                "service": "registration-api",
                                "top_cause": "HikariPool connection leak",
                                "fix_applied": act,
                                "operation_id": op_id,
                                "proposal_id": prop_id,
                            },
                        )
                    )
                    self.assertTrue(rec.get("saved"), rec)
                    self.assertTrue(rec.get("provenance", {}).get("from_verification"), rec)
            finally:
                mgr.close()

    def test_c_production_no_encryption_key_fails_closed_and_encrypted_flow_with_rust_flag(self) -> None:
        """(C) Production without AEGIS_DATA_ENCRYPTION_KEY fails closed; encrypted verify/query/record works with & without Rust flag."""
        ledger = self.tmp_dir / "prod_no_key.jsonl"
        with mock.patch.dict(os.environ, {"PRODUCTION_MODE": "1"}, clear=False):
            os.environ.pop("AEGIS_DATA_ENCRYPTION_KEY", None)
            os.environ.pop("AEGIS_ENCRYPT_AT_REST", None)
            self.assertTrue(encryption_at_rest_enabled())
            with self.assertRaises(KeyManagementError):
                append_jsonl_record(ledger, {"operation_id": "op-fail"}, aad="applied_fixes")
            self.assertFalse(ledger.exists())

        key_b64 = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
        for idx, rust_flag in enumerate(("0", "1"), start=1):
            sub_dir = self.tmp_dir / f"enc_rust_{rust_flag}"
            sub_dir.mkdir(parents=True, exist_ok=True)
            with mock.patch.dict(
                os.environ,
                {
                    "AEGIS_ENCRYPT_AT_REST": "1",
                    "AEGIS_DATA_ENCRYPTION_KEY": key_b64,
                    "AEGIS_USE_RUST_LEDGER_INDEX": rust_flag,
                    "APPLIED_FIXES_PATH": str(sub_dir / "applied_fixes.jsonl"),
                    "VALIDATIONS_PATH": str(sub_dir / "validations.jsonl"),
                    "APPROVAL_STORE_PATH": str(sub_dir / "approvals.db"),
                    "MEMORY_STORE_PATH": str(sub_dir / "memory.json"),
                    "APPROVAL_SIGNING_SECRET": "closing-c-signing-secret",
                    "ENFORCE_VALIDATION": "1",
                    "ENFORCE_APPROVAL": "1",
                    "PRODUCTION_MODE": "0",
                },
                clear=False,
            ):
                prop_id = f"PROP-ENC-{idx}"
                val = validate_proposal("bad_deploy", "rollback_deploy", "checkout-api", "DEPLOY-087", proposal_id=prop_id)
                self.assertEqual(val.get("status"), "passed", val)
                tok = issue_approval_token(
                    "bad_deploy",
                    prop_id,
                    "rollback_deploy",
                    "checkout-api",
                    "DEPLOY-087",
                    approver="closing-operator",
                    approval_id=f"APR-ENC-{idx}",
                )
                app_res = apply_fix_server.apply_fix(
                    action="rollback_deploy",
                    target="checkout-api",
                    change_id="DEPLOY-087",
                    incident_id="bad_deploy",
                    proposal_id=prop_id,
                    approval_token=tok,
                )
                self.assertEqual(app_res.get("status"), "simulated_applied", app_res)
                op_id = app_res["operation_id"]

                vf = verify_fix(incident_id="bad_deploy", operation_id=op_id)
                self.assertEqual(vf.get("verdict"), "recovered", vf)

                qm = query_metrics(incident_id="bad_deploy", service="checkout-api", post_fix=True)
                self.assertTrue(qm.get("success"), qm)
                self.assertEqual(qm.get("verdict"), "recovered", qm)
                self.assertIn("DEPLOY-087", qm.get("service_state", {}).get("rolled_back_deploys", []), qm)

                rec = record_incident_resolution(
                    incident_id="bad_deploy",
                    service="checkout-api",
                    top_cause="Bad code deploy DEPLOY-087",
                    fix_applied="rollback_deploy",
                    operation_id=op_id,
                    proposal_id=prop_id,
                )
                self.assertTrue(rec.get("saved"), rec)

    def test_d_approval_decision_racing_with_ttl_expiry_returns_409_and_never_applies_fix(self) -> None:
        """(D) An approval decision racing with TTL expiry returns 409 Conflict and never applies a fix."""
        with mock.patch.dict(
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
                "AEGIS_PENDING_APPROVAL_TTL_SECONDS": "1",
                "ENFORCE_VALIDATION": "1",
                "ENFORCE_APPROVAL": "1",
                "PRODUCTION_MODE": "0",
            },
            clear=False,
        ):
            app = create_app()
            client = TestClient(app)
            login_resp = client.post(
                "/api/auth/login",
                json={"username": "sec-operator", "password": "ValidOperatorPassword!245"},
            )
            self.assertEqual(login_resp.status_code, 200)
            headers = {"X-CSRF-Token": client.cookies.get("aegis_csrf", "")}

            r1 = client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=headers)
            self.assertEqual(r1.status_code, 200, r1.text)
            inc1 = r1.json()["id"]
            apprs = client.get("/api/approvals").json().get("items") or client.get("/api/approvals").json().get("approvals", [])
            apr_id = [a for a in apprs if a["incident_id"] == inc1 and a["status"] == "pending"][0]["approval_id"]

            time.sleep(1.15)
            r_dec = client.post(
                f"/api/approvals/{apr_id}/decision",
                json={"decision": "approve", "approver": "sec-operator", "reason": "Late approval"},
                headers=headers,
            )
            self.assertEqual(r_dec.status_code, 409, f"Expired approval must return 409 Conflict, got {r_dec.status_code}: {r_dec.text}")
            fixes_path = Path(os.environ["APPLIED_FIXES_PATH"])
            self.assertFalse(fixes_path.exists() and fixes_path.read_text(encoding="utf-8").strip())


if __name__ == "__main__":
    unittest.main()
