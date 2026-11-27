import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from agents.sandbox_runner import record_validation_result
from apply_fix_server import apply_fix
from state import issue_approval_token
from storage.approval_store import SQLiteApprovalStore


class TestAtomicApprovalReplayProtection(unittest.TestCase):
    def test_concurrent_workers_cannot_replay_same_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "validations.jsonl"
            fpath = Path(tmp) / "applied_fixes.jsonl"
            db_path = Path(tmp) / "consumed_approvals.db"

            with patch.dict(
                os.environ,
                {
                    "ENFORCE_VALIDATION": "1",
                    "ENFORCE_APPROVAL_TOKEN": "1",
                    "VALIDATIONS_PATH": str(vpath),
                    "APPLIED_FIXES_PATH": str(fpath),
                    "APPROVAL_STORE_PATH": str(db_path),
                    "APPROVAL_SIGNING_SECRET": "test-approval-signing-secret-xyz",
                },
                clear=False,
            ):
                record_validation_result(
                    action="rollback_deploy",
                    target="checkout-api",
                    change_id="DEPLOY-087",
                    status="passed",
                    incident_id="IR-003",
                    proposal_id="PROP-CONC-1",
                )
                token = issue_approval_token(
                    approval_id="APR-CONC-1",
                    incident_id="IR-003",
                    proposal_id="PROP-CONC-1",
                    action="rollback_deploy",
                    target_service="checkout-api",
                    change_id="DEPLOY-087",
                    decision="approved",
                    approver="oncall-sre",
                )

                def _worker(_idx: int):
                    return apply_fix(
                        action="rollback_deploy",
                        target="checkout-api",
                        change_id="DEPLOY-087",
                        reason="concurrent test",
                        incident_id="IR-003",
                        proposal_id="PROP-CONC-1",
                        approval_token=token,
                    )

                with ThreadPoolExecutor(max_workers=6) as pool:
                    results = list(pool.map(_worker, range(6)))

                applied = [r for r in results if r.get("status") == "simulated_applied"]
                rejected = [r for r in results if r.get("status") == "rejected"]
                self.assertEqual(len(applied), 1)
                self.assertEqual(len(rejected), 5)

    def test_separate_store_instances_enforce_atomic_single_use(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "shared.db"
            s1 = SQLiteApprovalStore(db_path)
            s2 = SQLiteApprovalStore(db_path)

            ok1, _ = s1.consume_approval("APR-1", "PROP-1", "IR-1")
            ok2, msg2 = s2.consume_approval("APR-1", "PROP-1", "IR-1")
            self.assertTrue(ok1)
            self.assertFalse(ok2)
            self.assertIn("already consumed", msg2)


if __name__ == "__main__":
    unittest.main()

