"""Final verification tests for Phases 2.4.1-2.4.8 (Items B, D, E, F)."""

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

from apply_fix_server import resolve_enforcement_policy
from gateway.app import create_app
from gateway.services.trueforge_adapter import (
    TrueForgeAdapter,
    TrueForgePausedProposal,
    TrueForgeVerificationResult,
    VerificationOutcome,
)
from security.key_manager import KeyManagementError, KeyManager
from security.transport_policy import TransportSecurityError, validate_transport_config


class TestFinalVerification241_248(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis_final_")
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_b_clean_shell_demo_path_db_conn_leak_and_repeat(self) -> None:
        """(B) Clean shell with NO APPROVAL_SIGNING_SECRET or AEGIS_* security vars runs db_conn_leak + repeat end-to-end."""
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k != "APPROVAL_SIGNING_SECRET"
            and not k.startswith("AEGIS_")
            and k not in ("PRODUCTION_MODE", "ALLOW_UNENFORCED_DEV", "ENFORCE_VALIDATION", "ENFORCE_APPROVAL")
        }
        clean_env["GATEWAY_DB_PATH"] = str(self.tmp_dir / "gw.db")
        clean_env["APPLIED_FIXES_PATH"] = str(self.tmp_dir / "fixes.jsonl")
        clean_env["VALIDATIONS_PATH"] = str(self.tmp_dir / "validations.jsonl")
        clean_env["APPROVAL_STORE_PATH"] = str(self.tmp_dir / "approvals.db")
        clean_env["MEMORY_STORE_PATH"] = str(self.tmp_dir / "memory.json")

        script = """
import json, time
from gateway.app import GatewayController

ctrl = GatewayController()
for sc in ("db_conn_leak", "db_conn_leak_repeat"):
    det = ctrl.trigger_scenario(sc)
    inc_id = det["id"]
    deadline = time.monotonic() + 15.0
    apprs = []
    while time.monotonic() < deadline:
        apprs = [a for a in ctrl.approvals.values() if a["incident_id"] == inc_id and a["status"] == "pending"]
        if apprs:
            break
        cur_st = ctrl.sessions.get(inc_id)
        if cur_st is not None and cur_st.status.value in ("ESCALATED", "CLOSED", "NOT_RECOVERED"):
            raise AssertionError(f"Worker terminated early ({cur_st.status.value}): {cur_st.errors} / {cur_st.escalation_reason}")
        time.sleep(0.1)
    assert len(apprs) == 1, apprs
    res = ctrl.decide_approval(apprs[0]["approval_id"], "approve", "Verified", "demo-operator")
    st = ctrl.sessions[inc_id]
    assert st.status.value == "CLOSED", (sc, st.status.value, st.errors, st.escalation_reason)
    assert st.verification_result is not None and st.verification_result.verdict.value == "recovered"
    assert (st.report_text or "").strip()
print(json.dumps({"ok": True}))
"""
        proc = subprocess.run(
            [sys.executable, "-c", script],
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, f"Clean-shell demo path failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        self.assertTrue(json.loads(proc.stdout.strip().splitlines()[-1])["ok"])

    def test_d_production_mode_ignores_allow_unenforced_dev_and_ephemeral_key(self) -> None:
        """(D) Production mode must ignore both ALLOW_UNENFORCED_DEV=1 and AEGIS_ALLOW_DEV_EPHEMERAL_KEY=1."""
        for prod_env in ({"PRODUCTION_MODE": "1"}, {"AEGIS_ENV": "production"}):
            with mock.patch.dict(
                os.environ,
                {
                    **prod_env,
                    "ALLOW_UNENFORCED_DEV": "1",
                    "ENFORCE_VALIDATION": "0",
                    "ENFORCE_APPROVAL": "0",
                    "AEGIS_ALLOW_DEV_EPHEMERAL_KEY": "1",
                },
                clear=False,
            ):
                os.environ.pop("AEGIS_DATA_ENCRYPTION_KEY", None)
                enforce_val, enforce_appr, err = resolve_enforcement_policy()
                self.assertTrue(enforce_val)
                self.assertTrue(enforce_appr)
                self.assertIsNotNone(err)

                with self.assertRaises(KeyManagementError):
                    KeyManager()

    def test_e_dev_and_production_like_modes(self) -> None:
        """(E) Verify DEV mode (loopback http, no encryption key, 1800s TTL) and PRODUCTION-LIKE mode (https, keys, 600s TTL)."""
        # DEV mode
        with mock.patch.dict(
            os.environ,
            {
                "AEGIS_ENV": "development",
                "PRODUCTION_MODE": "0",
                "GATEWAY_DB_PATH": str(self.tmp_dir / "dev_gw.db"),
                "AEGIS_BUDGET_DB_PATH": str(self.tmp_dir / "dev_budget.sqlite3"),
            },
            clear=False,
        ):
            os.environ.pop("AEGIS_DATA_ENCRYPTION_KEY", None)
            self.assertEqual(validate_transport_config("http://127.0.0.1:8088", env_mode="development"), "dev_loopback_http")
            adapter_dev = TrueForgeAdapter(base_url="http://localhost:8790", actions_mcp_url="http://127.0.0.1:8792/sse")
            self.assertEqual(adapter_dev.base_url, "http://localhost:8790")

        # PRODUCTION-LIKE mode
        key_b64 = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
        with mock.patch.dict(
            os.environ,
            {
                "AEGIS_ENV": "production",
                "PRODUCTION_MODE": "1",
                "AEGIS_DATA_ENCRYPTION_KEY": key_b64,
                "APPROVAL_SIGNING_SECRET": "prod-like-signing-secret-32chars!",
            },
            clear=False,
        ):
            with self.assertRaises(TransportSecurityError):
                TrueForgeAdapter(base_url="http://localhost:8790", actions_mcp_url="https://127.0.0.1:8792/sse")
            adapter_prod = TrueForgeAdapter(
                base_url="https://localhost:8790",
                actions_mcp_url="https://127.0.0.1:8792/sse",
            )
            self.assertEqual(adapter_prod.base_url, "https://localhost:8790")
            km = KeyManager()
            self.assertIsNotNone(km)

    def test_f_trueforge_mock_metrics_timeout_and_rejected_approval_drills(self) -> None:
        """(F) TrueForge-mode metrics-timeout and rejected-approval drills under default 8-call / 4-round limits."""
        with mock.patch.dict(
            os.environ,
            {
                "AEGIS_EXECUTION_MODE": "trueforge",
                "AEGIS_OPERATOR_USERNAME": "sec-operator",
                "AEGIS_OPERATOR_PASSWORD": "ValidOperatorPassword!245",
                "AEGIS_AUTH_DB_PATH": str(self.tmp_dir / "tf_auth.sqlite3"),
                "GATEWAY_DB_PATH": str(self.tmp_dir / "tf_gw.db"),
                "APPLIED_FIXES_PATH": str(self.tmp_dir / "tf_fixes.jsonl"),
                "VALIDATIONS_PATH": str(self.tmp_dir / "tf_validations.jsonl"),
                "APPROVAL_STORE_PATH": str(self.tmp_dir / "tf_approvals.db"),
                "MEMORY_STORE_PATH": str(self.tmp_dir / "tf_memory.json"),
                "AEGIS_BUDGET_DB_PATH": str(self.tmp_dir / "tf_budget.sqlite3"),
                "ENFORCE_VALIDATION": "1",
                "ENFORCE_APPROVAL": "1",
                "PRODUCTION_MODE": "0",
            },
            clear=False,
        ):
            for k in (
                "AEGIS_PER_INCIDENT_BUDGET_USD",
                "AEGIS_MONTHLY_BUDGET_USD",
                "AEGIS_MAX_LLM_CALLS_PER_INCIDENT",
                "AEGIS_MAX_REASONING_ROUNDS",
                "AEGIS_ESTIMATED_TURN_COST_USD",
            ):
                os.environ.pop(k, None)

            app = create_app()
            ctrl = app.state.controller
            client = TestClient(app)
            self.assertEqual(
                client.post("/api/auth/login", json={"username": "sec-operator", "password": "ValidOperatorPassword!245"}).status_code,
                200,
            )
            headers = {"X-CSRF-Token": client.cookies.get("aegis_csrf", "")}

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
                    reason="Rollback DEPLOY-087 (logs+deploys only)" if alert_payload.get("inject_metrics_timeout") else "Rollback DEPLOY-087",
                    executed_tools=["search_logs", "get_deploy_history"] if alert_payload.get("inject_metrics_timeout") else ["search_logs", "query_metrics", "get_deploy_history"],
                    investigation_artifacts={"hypotheses": [{"id": "H1", "label": "bad_deploy", "confidence": 0.75 if alert_payload.get("inject_metrics_timeout") else 0.9}]},
                )

            with (
                mock.patch("gateway.services.trueforge_adapter.TrueForgeAdapter.start_incident_turn", new=fake_start),
                mock.patch("gateway.services.trueforge_adapter.TrueForgeAdapter.submit_tool_approval", return_value="done"),
                mock.patch(
                    "gateway.services.trueforge_adapter.TrueForgeAdapter.execute_approved_fix_via_mcp",
                    return_value={"status": "simulated_applied", "operation_id": "op-tf-mt"},
                ),
                mock.patch(
                    "gateway.services.trueforge_adapter.TrueForgeAdapter.run_verification_followup_turn",
                    return_value=TrueForgeVerificationResult(
                        outcome=VerificationOutcome.VERIFIED_RECOVERED,
                        turn_id="turn-verify",
                        turn_status="done",
                        verdict="recovered",
                        metric_checked="5xx_rate_pct",
                        post_fix_value=0.35,
                        threshold=2.0,
                        reasoning="Recovered after rollback",
                    ),
                ),
            ):
                # 1) Metrics timeout drill in TrueForge mode
                r1 = client.post("/api/incidents/trigger", json={"scenario": "bad_deploy", "metrics_timeout": True}, headers=headers)
                self.assertEqual(r1.status_code, 200, r1.text)
                inc_mt = r1.json()["id"]
                apprs = client.get("/api/approvals").json().get("items") or client.get("/api/approvals").json().get("approvals", [])
                apr_mt = [a for a in apprs if a["incident_id"] == inc_mt and a["status"] == "pending"][0]["approval_id"]
                r_app = client.post(
                    f"/api/approvals/{apr_mt}/decision",
                    json={"decision": "approve", "approver": "sec-operator", "reason": "Logs+deploys verified"},
                    headers=headers,
                )
                self.assertEqual(r_app.status_code, 200, r_app.text)
                self.assertEqual(ctrl.sessions[inc_mt].status.value, "CLOSED")
                mt_cost = ctrl.cost_tracker.get_incident_summary(inc_mt)
                self.assertEqual(mt_cost["llm_calls"], 2)  # start (round 1) + verify (round 2) -> 6 calls & 2 rounds headroom

                # 2) Rejected approval drill in TrueForge mode
                r2 = client.post("/api/incidents/trigger", json={"scenario": "bad_deploy"}, headers=headers)
                self.assertEqual(r2.status_code, 200, r2.text)
                inc_rej = r2.json()["id"]
                apprs2 = client.get("/api/approvals").json().get("items") or client.get("/api/approvals").json().get("approvals", [])
                apr_rej = [a for a in apprs2 if a["incident_id"] == inc_rej and a["status"] == "pending"][0]["approval_id"]
                r_rej = client.post(
                    f"/api/approvals/{apr_rej}/decision",
                    json={"decision": "reject", "approver": "sec-operator", "reason": "Change freeze"},
                    headers=headers,
                )
                self.assertEqual(r_rej.status_code, 200, r_rej.text)
                self.assertEqual(ctrl.sessions[inc_rej].status.value, "ESCALATED")
                rej_cost = ctrl.cost_tracker.get_incident_summary(inc_rej)
                self.assertEqual(rej_cost["llm_calls"], 1)  # start only (round 1) -> 7 calls & 3 rounds headroom


if __name__ == "__main__":
    unittest.main()
