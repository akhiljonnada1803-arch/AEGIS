"""Regression tests for AEGIS-AUD-002: Incident Isolation & Verification Security.

Verifies that:
1. Incident B cannot verify recovery using Incident A's operation_id / execution_id.
2. Incident B cannot read Incident A's post-fix telemetry via query_metrics(post_fix=True).
3. Legacy or incomplete identity records (missing incident_id, proposal_id, service,
   target, or execution_id) fail closed rather than verifying recovery.
4. Mismatched or missing identity bindings fail closed without leaking the other
   incident's identifiers, actions, targets, or outcomes in errors or payloads.
5. Valid same-incident verify_fix and query_metrics(post_fix=True) continue to succeed.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import apply_fix_server
from evidence_mcp_server import query_metrics
from incident_intel_server import validate_proposal, verify_fix
from state import issue_approval_token


class TestIncidentIsolationVerification(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="aegis_aud002_"))
        self.fixes_path = self.temp_dir / "applied_fixes.jsonl"
        self.state_path = self.temp_dir / "applied_fixes.state.json"
        self.validations_path = self.temp_dir / "validations.jsonl"
        self.approvals_db = self.temp_dir / "approvals.db"

        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "APPLIED_FIXES_PATH": str(self.fixes_path),
                "VALIDATIONS_PATH": str(self.validations_path),
                "APPROVAL_STORE_PATH": str(self.approvals_db),
                "ENFORCE_VALIDATION": "1",
                "ENFORCE_APPROVAL": "1",
                "PRODUCTION_MODE": "0",
                "AEGIS_USE_RUST_LEDGER_INDEX": "0",
            },
        )
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _apply_valid_fix(
        self,
        incident_id: str,
        proposal_id: str,
        action: str = "rollback_deploy",
        target: str = "checkout-api",
        change_id: str = "DEPLOY-087",
    ) -> str:
        val = validate_proposal(
            incident_id=incident_id,
            action=action,
            target=target,
            change_id=change_id,
            proposal_id=proposal_id,
        )
        self.assertEqual(val.get("status"), "passed", val)
        tok = issue_approval_token(
            incident_id,
            proposal_id,
            action,
            target,
            change_id,
            approval_id=f"APR-{proposal_id}",
        )
        res = apply_fix_server.apply_fix(
            action=action,
            target=target,
            change_id=change_id,
            reason="regression test fix",
            incident_id=incident_id,
            proposal_id=proposal_id,
            approval_token=tok,
        )
        self.assertEqual(res.get("status"), "simulated_applied", res)
        return str(res["operation_id"])

    def _assert_no_leak(self, payload: dict, forbidden_terms: list[str]) -> None:
        serialized = json.dumps(payload, sort_keys=True)
        for term in forbidden_terms:
            self.assertNotIn(
                term,
                serialized,
                f"Response leaked foreign incident detail {term!r}: {serialized}",
            )

    def test_cross_incident_same_scenario_verify_fix_blocked_without_leak(self) -> None:
        """Incident B sharing bad_deploy scenario must NOT verify using Incident A's operation."""
        op_a = self._apply_valid_fix(
            incident_id="IR-003-aaaaaaaa",
            proposal_id="PROP-ALPHA-99",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
        )

        res = verify_fix("IR-003-bbbbbbbb", op_a)
        self.assertFalse(res.get("success"), f"Expected cross-incident verify_fix rejection, got: {res}")
        self._assert_no_leak(
            res,
            [
                "IR-003-aaaaaaaa",
                "PROP-ALPHA-99",
                "DEPLOY-087",
                "rollback_deploy",
                "recovered",
                "0.35",
            ],
        )

    def test_cross_incident_different_scenario_same_service_verify_fix_blocked(self) -> None:
        """Incident B on another scenario sharing checkout-api must NOT use Incident A's operation."""
        op_a = self._apply_valid_fix(
            incident_id="IR-003-aaaaaaaa",
            proposal_id="PROP-ALPHA-99",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
        )

        res = verify_fix("decoy_deploy", op_a)
        self.assertFalse(res.get("success"), f"Expected cross-scenario verify_fix rejection, got: {res}")
        self._assert_no_leak(res, ["IR-003-aaaaaaaa", "PROP-ALPHA-99", "DEPLOY-087"])

    def test_cross_incident_query_metrics_post_fix_does_not_leak(self) -> None:
        """Incident B calling query_metrics(post_fix=True) must NOT inherit Incident A's recovery."""
        self._apply_valid_fix(
            incident_id="IR-003-aaaaaaaa",
            proposal_id="PROP-ALPHA-99",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
        )

        # Same scenario run ID IR-003-bbbbbbbb has NOT applied any fix
        res_b = query_metrics("IR-003-bbbbbbbb", post_fix=True)
        self.assertTrue(res_b.get("success"), res_b)
        self.assertNotEqual(
            res_b.get("verdict"),
            "recovered",
            f"Incident B leaked Incident A's post-fix recovery state: {res_b}",
        )
        self.assertFalse(res_b.get("post_fix", False), res_b)

        # Separate scenario sharing service target checkout-api must also remain pre-fix
        res_decoy = query_metrics("decoy_deploy", post_fix=True)
        self.assertTrue(res_decoy.get("success"), res_decoy)
        self.assertNotEqual(res_decoy.get("verdict"), "recovered", res_decoy)
        self.assertFalse(res_decoy.get("post_fix", False), res_decoy)

    def test_legacy_records_without_complete_identity_fail_closed(self) -> None:
        """Legacy applied_fixes.jsonl or .state.json entries without full identity must be rejected."""
        legacy_op = "op-legacy-no-identity"
        with open(self.fixes_path, "w", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "operation_id": legacy_op,
                        "action": "rollback_deploy",
                        "target": "checkout-api",
                        "change_id": "DEPLOY-087",
                        "mode": "SIMULATION",
                    }
                )
                + "\n"
            )
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "services": {
                        "checkout-api": {
                            "reverted_changes": [],
                            "rolled_back_deploys": ["DEPLOY-087"],
                            "restarted_count": 0,
                            "scaled_down": False,
                        }
                    },
                    "operations": {
                        legacy_op: {
                            "action": "rollback_deploy",
                            "target": "checkout-api",
                            "change_id": "DEPLOY-087",
                            "operation_id": legacy_op,
                        }
                    },
                },
                f,
            )

        res_vf = verify_fix("bad_deploy", legacy_op)
        self.assertFalse(
            res_vf.get("success"),
            f"Legacy identity-less record should be rejected, got: {res_vf}",
        )

        res_qm = query_metrics("bad_deploy", post_fix=True)
        self.assertTrue(res_qm.get("success"), res_qm)
        self.assertFalse(
            res_qm.get("post_fix", False),
            f"query_metrics(post_fix=True) must not trust legacy global state: {res_qm}",
        )

    def test_missing_or_mismatched_identity_fields_rejected_without_leak(self) -> None:
        """Applied records with empty/tampered proposal_id, service, target, or execution_id fail closed."""
        # Case 1: Tampered record in applied_fixes.jsonl claiming a foreign service target
        tampered_op = "op-tampered-target"
        with open(self.fixes_path, "w", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "operation_id": tampered_op,
                        "execution_id": tampered_op,
                        "incident_id": "bad_deploy",
                        "proposal_id": "PROP-TAMPER-1",
                        "service": "registration-api",
                        "target": "registration-api",
                        "action": "rollback_deploy",
                        "change_id": "DEPLOY-087",
                        "mode": "SIMULATION",
                    }
                )
                + "\n"
            )
        res_tgt = verify_fix("bad_deploy", tampered_op)
        self.assertFalse(res_tgt.get("success"), res_tgt)
        self._assert_no_leak(res_tgt, ["registration-api", "PROP-TAMPER-1", "DEPLOY-087"])

        # Case 2: Valid applied fix checked with mismatched proposal_id / service / execution_id
        op_a = self._apply_valid_fix(
            incident_id="IR-003-aaaaaaaa",
            proposal_id="PROP-ALPHA-99",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
        )
        res_bad_prop = verify_fix(
            "IR-003-aaaaaaaa",
            op_a,
            proposal_id="PROP-WRONG-1",
        )
        self.assertFalse(res_bad_prop.get("success"), res_bad_prop)
        self._assert_no_leak(res_bad_prop, ["PROP-ALPHA-99", "DEPLOY-087"])

        res_bad_svc = verify_fix(
            "IR-003-aaaaaaaa",
            op_a,
            service="payments-api",
        )
        self.assertFalse(res_bad_svc.get("success"), res_bad_svc)
        self._assert_no_leak(res_bad_svc, ["PROP-ALPHA-99", "checkout-api", "DEPLOY-087"])

        res_bad_exec = verify_fix(
            "IR-003-aaaaaaaa",
            op_a,
            execution_id="exec-wrong-id",
        )
        self.assertFalse(res_bad_exec.get("success"), res_bad_exec)
        self._assert_no_leak(res_bad_exec, ["PROP-ALPHA-99", "DEPLOY-087"])

    def test_same_incident_isolation_allows_valid_verification_and_metrics(self) -> None:
        """Each incident verifies and reads ONLY its own applied fix and synthetic state."""
        op_a = self._apply_valid_fix(
            incident_id="IR-003-aaaaaaaa",
            proposal_id="PROP-ALPHA-99",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
        )
        # B is still unfixed
        pre_b = query_metrics("IR-003-bbbbbbbb", post_fix=True)
        self.assertTrue(pre_b.get("success"))
        self.assertFalse(pre_b.get("post_fix", False))

        # Now B applies its own validated fix on the same service
        op_b = self._apply_valid_fix(
            incident_id="IR-003-bbbbbbbb",
            proposal_id="PROP-BETA-77",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
        )

        vf_a = verify_fix("IR-003-aaaaaaaa", op_a)
        self.assertTrue(vf_a.get("success"), vf_a)
        self.assertEqual(vf_a.get("verdict"), "recovered")
        self.assertEqual(vf_a.get("verification_source"), "stateful_synthetic_telemetry")

        vf_a_explicit = verify_fix(
            "IR-003-aaaaaaaa",
            op_a,
            proposal_id="PROP-ALPHA-99",
            service="checkout-api",
            target="checkout-api",
            execution_id=op_a,
        )
        self.assertTrue(vf_a_explicit.get("success"), vf_a_explicit)
        self.assertEqual(vf_a_explicit.get("verdict"), "recovered")

        vf_b = verify_fix("IR-003-bbbbbbbb", op_b)
        self.assertTrue(vf_b.get("success"), vf_b)
        self.assertEqual(vf_b.get("verdict"), "recovered")
        self.assertEqual(vf_b.get("proposal_id"), "PROP-BETA-77")
        self.assertEqual(vf_b.get("execution_id"), op_b)

        # Cross-checking even after both applied fixes remains strictly blocked
        vf_cross = verify_fix("IR-003-bbbbbbbb", op_a)
        self.assertFalse(vf_cross.get("success"))
        self._assert_no_leak(vf_cross, ["IR-003-aaaaaaaa", "PROP-ALPHA-99", "DEPLOY-087"])

        post_a = query_metrics("IR-003-aaaaaaaa", post_fix=True)
        self.assertTrue(post_a.get("post_fix"))
        self.assertEqual(post_a.get("verdict"), "recovered")

        post_b = query_metrics("IR-003-bbbbbbbb", post_fix=True)
        self.assertTrue(post_b.get("post_fix"))
        self.assertEqual(post_b.get("verdict"), "recovered")

        # Verify state file is strictly partitioned under "incidents" with no global keys
        raw_state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIn("incidents", raw_state)
        self.assertNotIn("services", raw_state)
        self.assertNotIn("operations", raw_state)
        self.assertIn("IR-003-aaaaaaaa", raw_state["incidents"])
        self.assertIn("IR-003-bbbbbbbb", raw_state["incidents"])

    def test_rust_ledger_lookup_enforces_same_identity_binding(self) -> None:
        """Even when Rust ledger lookup is enabled, foreign or legacy records fail closed."""
        import sys
        import types

        op_a = self._apply_valid_fix(
            incident_id="IR-003-aaaaaaaa",
            proposal_id="PROP-ALPHA-99",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
        )
        foreign_rec = json.dumps(
            {
                "operation_id": op_a,
                "execution_id": op_a,
                "incident_id": "IR-003-aaaaaaaa",
                "proposal_id": "PROP-ALPHA-99",
                "service": "checkout-api",
                "target": "checkout-api",
                "action": "rollback_deploy",
                "change_id": "DEPLOY-087",
            }
        )
        fake_rust = types.SimpleNamespace(find_applied_fix_by_operation=lambda *_args: foreign_rec)
        with (
            mock.patch.dict(os.environ, {"AEGIS_USE_RUST_LEDGER_INDEX": "1"}),
            mock.patch.dict(sys.modules, {"aegis_rust_engine": fake_rust}),
        ):
            res = verify_fix("IR-003-bbbbbbbb", op_a)
        self.assertFalse(res.get("success"), res)
        self._assert_no_leak(res, ["IR-003-aaaaaaaa", "PROP-ALPHA-99", "DEPLOY-087", "rollback_deploy"])

    def test_real_rust_ledger_verify_fix_same_incident_and_cross_incident(self) -> None:
        """Integration test against the real aegis_rust_engine with AEGIS_USE_RUST_LEDGER_INDEX=1."""
        import aegis_rust_engine

        aegis_rust_engine.clear_ledger_cache()
        op_a = self._apply_valid_fix(
            incident_id="IR-003-aaaaaaaa",
            proposal_id="PROP-ALPHA-99",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
        )
        with mock.patch.dict(os.environ, {"AEGIS_USE_RUST_LEDGER_INDEX": "1"}):
            ok_res = verify_fix("IR-003-aaaaaaaa", op_a)
            cross_res = verify_fix("IR-003-bbbbbbbb", op_a)

        self.assertTrue(ok_res.get("success"), ok_res)
        self.assertEqual(ok_res.get("verdict"), "recovered")
        self.assertEqual(ok_res.get("verification_source"), "stateful_synthetic_telemetry")
        self.assertEqual(ok_res.get("proposal_id"), "PROP-ALPHA-99")
        self.assertEqual(ok_res.get("execution_id"), op_a)
        self.assertEqual(ok_res.get("service"), "checkout-api")

        self.assertFalse(cross_res.get("success"), cross_res)
        self._assert_no_leak(
            cross_res,
            ["IR-003-aaaaaaaa", "PROP-ALPHA-99", "DEPLOY-087", "rollback_deploy", "recovered"],
        )


if __name__ == "__main__":
    unittest.main()
