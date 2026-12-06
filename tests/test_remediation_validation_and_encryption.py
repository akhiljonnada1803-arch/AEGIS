"""Phase 2.4.8 regression tests for Remediation Validation & Data Protection (AEGIS-AUD-008)."""

from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import apply_fix_server
from incident_intel_server import validate_proposal
from security.key_manager import KeyManagementError
from storage.encrypted_records import (
    append_jsonl_record,
    encryption_at_rest_enabled,
    is_encrypted_envelope,
    read_jsonl_records,
)


class TestRemediationValidationAndEncryption(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis_248_")
        self.tmp_dir = Path(self._tmp.name)
        self.env_patcher = mock.patch.dict(
            os.environ,
            {
                "VALIDATIONS_PATH": str(self.tmp_dir / "validations.jsonl"),
                "APPLIED_FIXES_PATH": str(self.tmp_dir / "applied_fixes.jsonl"),
                "APPROVAL_STORE_PATH": str(self.tmp_dir / "approvals.db"),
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

    def test_a_validate_proposal_rejects_out_of_allowlist_target_and_service_mismatch(self) -> None:
        """(a) Out-of-allowlist target and service/target mismatch must fail at validate_proposal before approval."""
        res_unknown = validate_proposal(
            incident_id="bad_deploy",
            action="rollback_deploy",
            target="evil-service",
            change_id="DEPLOY-087",
            proposal_id="PROP-248-UNK",
        )
        self.assertEqual(res_unknown.get("status"), "failed", f"Expected failed for unknown target: {res_unknown}")

        res_mismatch = validate_proposal(
            incident_id="bad_deploy",
            action="rollback_deploy",
            target="registration-api",
            change_id="DEPLOY-087",
            proposal_id="PROP-248-MIS",
        )
        self.assertEqual(
            res_mismatch.get("status"),
            "failed",
            f"Expected failed for service/target mismatch (bad_deploy is checkout-api): {res_mismatch}",
        )

    def test_b_disallowed_action_for_service_and_unknown_change_id_rejected_at_validate_and_apply(self) -> None:
        """(b) Service-disallowed actions and unknown change_ids fail at validate_proposal and apply_fix."""
        res_action = validate_proposal(
            incident_id="bad_deploy",
            action="scale_down",
            target="checkout-api",
            change_id="DEPLOY-087",
            proposal_id="PROP-248-ACT",
        )
        self.assertEqual(
            res_action.get("status"),
            "failed",
            f"Expected failed for scale_down on checkout-api: {res_action}",
        )

        res_cid = validate_proposal(
            incident_id="bad_deploy",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-UNKNOWN-999",
            proposal_id="PROP-248-CID",
        )
        self.assertEqual(
            res_cid.get("status"),
            "failed",
            f"Expected failed for unknown change_id: {res_cid}",
        )

        # Defense-in-depth at apply_fix even if validation enforcement were disabled in dev
        with mock.patch.dict(
            os.environ,
            {"ALLOW_UNENFORCED_DEV": "1", "ENFORCE_VALIDATION": "0", "ENFORCE_APPROVAL": "0"},
        ):
            r_apply_act = apply_fix_server.apply_fix(
                action="scale_down",
                target="checkout-api",
                incident_id="bad_deploy",
                proposal_id="PROP-248-ACT",
            )
            self.assertEqual(r_apply_act.get("status"), "rejected", f"apply_fix must reject service-disallowed action: {r_apply_act}")

            r_apply_tgt = apply_fix_server.apply_fix(
                action="rollback_deploy",
                target="evil-service",
                change_id="DEPLOY-087",
                incident_id="bad_deploy",
                proposal_id="PROP-248-TGT",
            )
            self.assertEqual(r_apply_tgt.get("status"), "rejected", f"apply_fix must reject unknown target: {r_apply_tgt}")

    def test_c_production_encryption_at_rest_default_on_and_fail_closed_without_key(self) -> None:
        """(c) Production mode enables encryption-at-rest by default and fails closed when no key is configured."""
        ledger = self.tmp_dir / "prod_fixes.jsonl"
        with mock.patch.dict(os.environ, {"PRODUCTION_MODE": "1"}, clear=False):
            os.environ.pop("AEGIS_ENCRYPT_AT_REST", None)
            os.environ.pop("AEGIS_DATA_ENCRYPTION_KEY", None)
            self.assertTrue(encryption_at_rest_enabled())
            with self.assertRaises(KeyManagementError):
                append_jsonl_record(ledger, {"operation_id": "op-1"}, aad="applied_fixes")
            self.assertFalse(ledger.exists(), "Plaintext file must not be created when key is missing in production")

        key_b64 = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
        with mock.patch.dict(
            os.environ,
            {"PRODUCTION_MODE": "1", "AEGIS_DATA_ENCRYPTION_KEY": key_b64},
            clear=False,
        ):
            os.environ.pop("AEGIS_ENCRYPT_AT_REST", None)
            append_jsonl_record(ledger, {"operation_id": "op-2", "action": "rollback_deploy"}, aad="applied_fixes")
            raw_obj = json.loads(ledger.read_text(encoding="utf-8").strip())
            self.assertTrue(is_encrypted_envelope(raw_obj))
            dec = read_jsonl_records(ledger)
            self.assertEqual(len(dec), 1)
            self.assertEqual(dec[0]["operation_id"], "op-2")


if __name__ == "__main__":
    unittest.main()
