#!/usr/bin/env python3
"""
tests/test_validation_enforcement.py
Unit tests for server-side validation enforcement and host-clock labeling.
"""

import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from apply_fix_server import apply_fix
from incident_intel_server import validate_proposal


class TestValidationEnforcement(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.fixes_path = self.temp_path / "applied_fixes.jsonl"
        self.validations_path = self.temp_path / "validations.jsonl"
        
        # Save original env
        self.orig_enforce = os.environ.get("ENFORCE_VALIDATION")
        self.orig_fixes = os.environ.get("APPLIED_FIXES_PATH")
        self.orig_validations = os.environ.get("VALIDATIONS_PATH")
        
        os.environ["APPLIED_FIXES_PATH"] = str(self.fixes_path)
        os.environ["VALIDATIONS_PATH"] = str(self.validations_path)

    def tearDown(self):
        # Restore env
        if self.orig_enforce is not None:
            os.environ["ENFORCE_VALIDATION"] = self.orig_enforce
        else:
            os.environ.pop("ENFORCE_VALIDATION", None)

        if self.orig_fixes is not None:
            os.environ["APPLIED_FIXES_PATH"] = self.orig_fixes
        else:
            os.environ.pop("APPLIED_FIXES_PATH", None)

        if self.orig_validations is not None:
            os.environ["VALIDATIONS_PATH"] = self.orig_validations
        else:
            os.environ.pop("VALIDATIONS_PATH", None)

        self.temp_dir.cleanup()

    def test_enforcement_off_by_default(self):
        """When ENFORCE_VALIDATION is off/unset, apply_fix succeeds without prior validation."""
        os.environ.pop("ENFORCE_VALIDATION", None)
        res = apply_fix(action="rollback_deploy", target="checkout-api", change_id="DEPLOY-092")
        self.assertEqual(res["status"], "simulated_applied")
        self.assertTrue(self.fixes_path.exists())
        lines = self.fixes_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)

    def test_refusal_with_no_record(self):
        """When ENFORCE_VALIDATION=1 and no validation record exists, apply_fix refuses."""
        os.environ["ENFORCE_VALIDATION"] = "1"
        res = apply_fix(action="rollback_deploy", target="checkout-api", change_id="DEPLOY-092")
        self.assertEqual(res["status"], "rejected")
        self.assertIn("Validation enforcement failed", res.get("reason", ""))
        self.assertFalse(self.fixes_path.exists(), "No record should be written to ledger")

    def test_success_after_passed_record(self):
        """When ENFORCE_VALIDATION=1 and a matching 'passed' record exists, apply_fix succeeds."""
        os.environ["ENFORCE_VALIDATION"] = "1"
        # 1. Run validate_proposal to generate validation record
        val_res = validate_proposal(
            incident_id="decoy_deploy",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-092",
            proposal_id="PROP-092",
        )
        self.assertEqual(val_res["status"], "passed")
        self.assertTrue(self.validations_path.exists())

        # 2. apply_fix succeeds with matching incident_id, proposal_id, and signed approval_token
        from state import issue_approval_token
        tok = issue_approval_token(
            incident_id="decoy_deploy",
            proposal_id="PROP-092",
            action="rollback_deploy",
            target_service="checkout-api",
            change_id="DEPLOY-092",
        )
        fix_res = apply_fix(
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-092",
            incident_id="decoy_deploy",
            proposal_id="PROP-092",
            approval_token=tok,
        )
        self.assertEqual(fix_res["status"], "simulated_applied")
        self.assertIn("host_clock_recorded_at", fix_res)
        self.assertNotIn("time", fix_res, "Bare 'time' must not appear in response dict")

        # 3. Check ledger has exact record with 'time'
        self.assertTrue(self.fixes_path.exists())
        lines = self.fixes_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        ledger_entry = json.loads(lines[0])
        self.assertIn("time", ledger_entry, "Ledger line must keep 'time' for backward compatibility")

    def test_refusal_after_failed_record(self):
        """When ENFORCE_VALIDATION=1 and matching validation has status 'failed', apply_fix refuses."""
        os.environ["ENFORCE_VALIDATION"] = "1"
        val_res = validate_proposal(
            incident_id="decoy_deploy",
            action="revert_config",
            target="checkout-api",
            change_id="CFG-218",
            proposal_id="PROP-218",
        )
        self.assertEqual(val_res["status"], "failed")

        # apply_fix refuses
        fix_res = apply_fix(
            action="revert_config",
            target="checkout-api",
            change_id="CFG-218",
            incident_id="decoy_deploy",
            proposal_id="PROP-218",
        )
        self.assertEqual(fix_res["status"], "rejected")
        self.assertIn("status 'failed'", fix_res.get("reason", ""))
        self.assertFalse(self.fixes_path.exists())

    def test_refusal_for_stale_record(self):
        """When ENFORCE_VALIDATION=1 and matching validation record is > 10m old, apply_fix refuses."""
        os.environ["ENFORCE_VALIDATION"] = "1"
        key_str = "decoy_deploy|PROP-092|rollback_deploy|checkout-api|DEPLOY-092"
        key_sha = hashlib.sha256(key_str.encode("utf-8")).hexdigest()
        stale_ts = time.time() - 700  # 11 minutes ago
        utc_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stale_ts))
        stale_entry = {
            "sha256": key_sha,
            "incident_id": "decoy_deploy",
            "proposal_id": "PROP-092",
            "status": "passed",
            "utc_time": utc_str,
            "timestamp": stale_ts,
            "action": "rollback_deploy",
            "target": "checkout-api",
            "change_id": "DEPLOY-092",
        }
        with self.validations_path.open("w", encoding="utf-8") as f:
            f.write(json.dumps(stale_entry) + "\n")

        fix_res = apply_fix(action="rollback_deploy", target="checkout-api", change_id="DEPLOY-092", incident_id="decoy_deploy", proposal_id="PROP-092")
        self.assertEqual(fix_res["status"], "rejected")
        self.assertIn("stale", fix_res.get("reason", ""))
        self.assertFalse(self.fixes_path.exists())

    def test_refusal_for_different_action(self):
        """When ENFORCE_VALIDATION=1 and validation was for action A, apply_fix for action B refuses."""
        os.environ["ENFORCE_VALIDATION"] = "1"
        # Validate rollback_deploy
        validate_proposal(
            incident_id="decoy_deploy",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-092",
            proposal_id="PROP-092",
        )

        # Attempt to apply restart_service
        fix_res = apply_fix(action="restart_service", target="checkout-api", change_id="DEPLOY-092", incident_id="decoy_deploy", proposal_id="PROP-092")
        self.assertEqual(fix_res["status"], "rejected")
        self.assertIn("No prior validation record", fix_res.get("reason", ""))
        self.assertFalse(self.fixes_path.exists())

    def test_refusal_for_different_change_id(self):
        """When ENFORCE_VALIDATION=1 and validation was for a different change_id, apply_fix refuses."""
        os.environ["ENFORCE_VALIDATION"] = "1"
        # Validate DEPLOY-091
        validate_proposal(
            incident_id="decoy_deploy",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-091",
        )

        # Attempt to apply DEPLOY-092
        fix_res = apply_fix(action="rollback_deploy", target="checkout-api", change_id="DEPLOY-092", incident_id="decoy_deploy", proposal_id="PROP-092")
        self.assertEqual(fix_res["status"], "rejected")
        self.assertFalse(self.fixes_path.exists())

    def test_refusal_for_missing_proposal_id_under_enforce(self):
        """When ENFORCE_VALIDATION=1, missing proposal_id or incident_id must be rejected."""
        os.environ["ENFORCE_VALIDATION"] = "1"
        res_no_prop = apply_fix(action="rollback_deploy", target="checkout-api", change_id="DEPLOY-092", incident_id="decoy_deploy")
        self.assertEqual(res_no_prop["status"], "rejected")
        self.assertIn("proposal_id", res_no_prop["reason"])

        res_no_inc = apply_fix(action="rollback_deploy", target="checkout-api", change_id="DEPLOY-092", proposal_id="PROP-092")
        self.assertEqual(res_no_inc["status"], "rejected")
        self.assertIn("incident_id", res_no_inc["reason"])
        self.assertFalse(self.fixes_path.exists())


if __name__ == "__main__":
    unittest.main()

