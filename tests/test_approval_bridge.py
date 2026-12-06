#!/usr/bin/env python3
"""
tests/test_approval_bridge.py
Tests for the TrueForge-to-MCP Human Approval Bridge:
- TrueForge approval -> valid token -> successful apply_fix
- TrueForge rejection -> no token -> rejected apply_fix
- Approval for different proposal / incident
- Expired approval & replay
- Concurrent replay attempts (atomic single-use consumption)
- Missing APPROVAL_SIGNING_SECRET in PRODUCTION_MODE=1 (fail-closed)
"""

import concurrent.futures
import os
import tempfile
import unittest
from pathlib import Path

from agents.approval_bridge import verify_and_bridge_trueforge_approval
from apply_fix_server import apply_fix
from incident_intel_server import validate_proposal
from state import get_approval_signing_secret, issue_approval_token


def _sample_events(
    tc_id: str = "call_tf_001",
    incident_id: str = "bad_deploy",
    proposal_id: str = "PROP-TF-100",
    action: str = "rollback_deploy",
    target: str = "checkout-api",
    change_id: str = "DEPLOY-087",
    decision: str = "allow",
):
    events = [
        {
            "type": "tool.approval_required",
            "thread_id": "main",
            "tool_calls": [
                {
                    "id": tc_id,
                    "name": "call_tool",
                    "arguments": {
                        "tool_name": "apply_fix",
                        "mcp_server": "incident-actions",
                        "input": {
                            "incident_id": incident_id,
                            "proposal_id": proposal_id,
                            "action": action,
                            "target_service": target,
                            "change_id": change_id,
                            "reason": "NPE after DEPLOY-087",
                        },
                    },
                }
            ],
        }
    ]
    if decision:
        events.append(
            {
                "type": "user.tool_approval",
                "toolCallId": tc_id,
                "threadId": "main",
                "approval": {"status": decision},
            }
        )
    return events


class TestTrueForgeApprovalBridge(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.fixes_path = self.temp_path / "applied_fixes.jsonl"
        self.validations_path = self.temp_path / "validations.jsonl"

        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "ENFORCE_VALIDATION",
                "ENFORCE_APPROVAL",
                "PRODUCTION_MODE",
                "APPROVAL_SIGNING_SECRET",
                "ACTIONS_MCP_TOKEN",
                "APPLIED_FIXES_PATH",
                "VALIDATIONS_PATH",
            )
        }
        os.environ["ENFORCE_VALIDATION"] = "1"
        os.environ["ENFORCE_APPROVAL"] = "1"
        os.environ["APPROVAL_SIGNING_SECRET"] = "test-dedicated-approval-secret-xyz"
        os.environ["ACTIONS_MCP_TOKEN"] = "separate-bearer-token-abc"
        os.environ["APPLIED_FIXES_PATH"] = str(self.fixes_path)
        os.environ["VALIDATIONS_PATH"] = str(self.validations_path)
        os.environ.pop("PRODUCTION_MODE", None)

    def tearDown(self):
        for k, v in self._orig_env.items():
            if v is not None:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)
        self.temp_dir.cleanup()

    def test_trueforge_allow_bridges_to_valid_token_and_executes(self):
        validate_proposal("bad_deploy", "rollback_deploy", "checkout-api", "DEPLOY-087", proposal_id="PROP-TF-100")
        events = _sample_events(decision="allow")
        ok, tok, _ = verify_and_bridge_trueforge_approval(
            events, "bad_deploy", "PROP-TF-100", "rollback_deploy", "checkout-api", "DEPLOY-087"
        )
        self.assertTrue(ok)
        self.assertIsNotNone(tok)

        res = apply_fix(
            action="rollback_deploy",
            target_service="checkout-api",
            change_id="DEPLOY-087",
            reason="Verified TrueForge approval",
            incident_id="bad_deploy",
            proposal_id="PROP-TF-100",
            approval_token=tok,
        )
        self.assertEqual(res["status"], "simulated_applied")
        self.assertEqual(res["approval_id"], "tf-call_tf_001")

    def test_trueforge_deny_issues_no_token_and_blocks_execution(self):
        validate_proposal("bad_deploy", "rollback_deploy", "checkout-api", "DEPLOY-087", proposal_id="PROP-TF-101")
        events = _sample_events(proposal_id="PROP-TF-101", decision="deny")
        ok, tok, reason = verify_and_bridge_trueforge_approval(
            events, "bad_deploy", "PROP-TF-101", "rollback_deploy", "checkout-api", "DEPLOY-087"
        )
        self.assertFalse(ok)
        self.assertIsNone(tok)
        self.assertIn("deny", reason)

        res = apply_fix(
            action="rollback_deploy",
            target_service="checkout-api",
            change_id="DEPLOY-087",
            incident_id="bad_deploy",
            proposal_id="PROP-TF-101",
            approval_token="",
        )
        self.assertEqual(res["status"], "rejected")
        self.assertFalse(self.fixes_path.exists())

    def test_bridge_rejects_different_proposal_and_incident(self):
        events = _sample_events(incident_id="bad_deploy", proposal_id="PROP-TF-1", decision="allow")
        ok_prop, tok_prop, _ = verify_and_bridge_trueforge_approval(
            events, "bad_deploy", "PROP-TF-2", "rollback_deploy", "checkout-api", "DEPLOY-087"
        )
        self.assertFalse(ok_prop)
        self.assertIsNone(tok_prop)

        ok_inc, tok_inc, _ = verify_and_bridge_trueforge_approval(
            events, "decoy_deploy", "PROP-TF-1", "rollback_deploy", "checkout-api", "DEPLOY-087"
        )
        self.assertFalse(ok_inc)
        self.assertIsNone(tok_inc)

    def test_expired_and_replayed_approval_rejected(self):
        validate_proposal("bad_deploy", "rollback_deploy", "checkout-api", "DEPLOY-087", proposal_id="PROP-TF-EXP")
        events = _sample_events(proposal_id="PROP-TF-EXP", decision="allow")
        ok, tok_exp, _ = verify_and_bridge_trueforge_approval(
            events, "bad_deploy", "PROP-TF-EXP", "rollback_deploy", "checkout-api", "DEPLOY-087", ttl_seconds=-5
        )
        self.assertTrue(ok)
        r_exp = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "exp", "bad_deploy", "PROP-TF-EXP", approval_token=tok_exp)
        self.assertEqual(r_exp["status"], "rejected")
        self.assertIn("expired", r_exp["reason"].lower())

        # Valid then replay
        _, tok_ok, _ = verify_and_bridge_trueforge_approval(
            events, "bad_deploy", "PROP-TF-EXP", "rollback_deploy", "checkout-api", "DEPLOY-087", ttl_seconds=300
        )
        r1 = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "ok", "bad_deploy", "PROP-TF-EXP", approval_token=tok_ok)
        self.assertEqual(r1["status"], "simulated_applied")
        r2 = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "replay", "bad_deploy", "PROP-TF-EXP", approval_token=tok_ok)
        self.assertEqual(r2["status"], "rejected")

    def test_concurrent_replay_attempts_strictly_single_use(self):
        validate_proposal("bad_deploy", "rollback_deploy", "checkout-api", "DEPLOY-087", proposal_id="PROP-CONC-1")
        tok = issue_approval_token("bad_deploy", "PROP-CONC-1", "rollback_deploy", "checkout-api", "DEPLOY-087")

        def fire():
            return apply_fix(
                action="rollback_deploy",
                target="checkout-api",
                change_id="DEPLOY-087",
                reason="concurrent test",
                incident_id="bad_deploy",
                proposal_id="PROP-CONC-1",
                approval_token=tok,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: fire(), range(6)))

        applied = [r for r in results if r.get("status") == "simulated_applied"]
        rejected = [r for r in results if r.get("status") == "rejected"]
        self.assertEqual(len(applied), 1, f"Expected exactly 1 execution, got {len(applied)}")
        self.assertEqual(len(rejected), 5)

    def test_missing_signing_secret_in_production_mode_fails_closed(self):
        os.environ["PRODUCTION_MODE"] = "1"
        os.environ["AEGIS_DATA_ENCRYPTION_KEY"] = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="
        os.environ.pop("APPROVAL_SIGNING_SECRET", None)
        # Even when ACTIONS_MCP_TOKEN is set, production mode MUST NOT fall back to it
        os.environ["ACTIONS_MCP_TOKEN"] = "bearer-only-token"

        with self.assertRaises(RuntimeError):
            get_approval_signing_secret()

        validate_proposal("bad_deploy", "rollback_deploy", "checkout-api", "DEPLOY-087", proposal_id="PROP-PROD-1")
        res = apply_fix(
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
            incident_id="bad_deploy",
            proposal_id="PROP-PROD-1",
            approval_token="forged.token",
        )
        self.assertEqual(res["status"], "rejected")
        self.assertIn("APPROVAL_SIGNING_SECRET", res["reason"])


if __name__ == "__main__":
    unittest.main()

