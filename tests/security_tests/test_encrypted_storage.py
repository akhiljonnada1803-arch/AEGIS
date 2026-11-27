import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agents.sandbox_runner import record_validation_result
from security import EncryptionError, EncryptionManager, KeyManagementError, KeyManager
from storage.encrypted_records import (
    EncryptedRecordStore,
    append_jsonl_record,
    is_encrypted_envelope,
    migrate_plaintext_jsonl,
    read_jsonl_records,
)


class TestEncryptedStorageSlice1(unittest.TestCase):
    def setUp(self):
        self.key1_b64 = base64.urlsafe_b64encode(b"A" * 32).decode("ascii")
        self.key2_b64 = base64.urlsafe_b64encode(b"B" * 32).decode("ascii")

    def test_round_trip_nonce_uniqueness_and_verify_record(self):
        em = EncryptionManager(KeyManager(master_key=b"A" * 32))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "fixes.jsonl"
            store = EncryptedRecordStore(p, em)
            e1 = store.write_record({"id": 1, "action": "rollback_deploy"})
            e2 = store.write_record({"id": 1, "action": "rollback_deploy"})

            self.assertTrue(is_encrypted_envelope(e1))
            self.assertNotEqual(e1["nonce"], e2["nonce"])
            self.assertNotEqual(e1["ciphertext"], e2["ciphertext"])
            self.assertTrue(store.verify_record(e1))

            records = store.read_records()
            self.assertEqual(len(records), 2)
            self.assertEqual(records[0]["action"], "rollback_deploy")

    def test_wrong_key_and_tampering_rejected(self):
        em1 = EncryptionManager(KeyManager(master_key=b"A" * 32))
        em2 = EncryptionManager(KeyManager(master_key=b"B" * 32))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "validations.jsonl"
            store1 = EncryptedRecordStore(p, em1)
            env = store1.write_record({"incident_id": "IR-001", "status": "PASSED"})

            store2 = EncryptedRecordStore(p, em2)
            self.assertFalse(store2.verify_record(env))
            with self.assertRaises(EncryptionError):
                store2.read_records()

            # Tamper ciphertext
            lines = p.read_text(encoding="utf-8").splitlines()
            tampered = json.loads(lines[0])
            tampered["ciphertext"] = "AAAA" + tampered["ciphertext"][4:]
            p.write_text(json.dumps(tampered) + "\n", encoding="utf-8")
            with self.assertRaises(EncryptionError):
                store1.read_records()

    def test_missing_key_fails_closed_no_plaintext_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "audit.jsonl"
            with patch.dict(
                os.environ,
                {
                    "AEGIS_ENCRYPT_AT_REST": "1",
                    "AEGIS_DATA_ENCRYPTION_KEY": "",
                    "AEGIS_ALLOW_DEV_EPHEMERAL_KEY": "0",
                },
                clear=False,
            ):
                with self.assertRaises(KeyManagementError):
                    append_jsonl_record(p, {"tool": "apply_fix"})
                self.assertFalse(p.exists())

    def test_sandbox_validation_writer_encrypts_when_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "validations.jsonl"
            with patch.dict(
                os.environ,
                {
                    "VALIDATIONS_PATH": str(vpath),
                    "AEGIS_ENCRYPT_AT_REST": "1",
                    "AEGIS_DATA_ENCRYPTION_KEY": self.key1_b64,
                    "APPROVAL_SIGNING_SECRET": "different-approval-secret",
                },
                clear=False,
            ):
                record_validation_result(
                    action="rollback_deploy",
                    target="checkout-api",
                    change_id="DEPLOY-087",
                    status="PASSED",
                    incident_id="IR-003",
                    proposal_id="PROP-003",
                )
                raw = vpath.read_text(encoding="utf-8")
                self.assertNotIn("DEPLOY-087", raw)
                self.assertIn("AES-256-GCM", raw)

                dec = read_jsonl_records(vpath)
                self.assertEqual(len(dec), 1)
                self.assertEqual(dec[0]["change_id"], "DEPLOY-087")
                self.assertEqual(dec[0]["incident_id"], "IR-003")

    def test_legacy_migration_is_non_destructive_and_idempotent(self):
        em = EncryptionManager(KeyManager(master_key=b"A" * 32))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "applied_fixes.jsonl"
            bak = Path(tmp) / "applied_fixes.jsonl.bak"
            p.write_text(
                json.dumps({"operation_id": "OP-1", "action": "restart_service"}) + "\n"
                + json.dumps({"operation_id": "OP-2", "action": "rollback_deploy"}) + "\n",
                encoding="utf-8",
            )

            res1 = migrate_plaintext_jsonl(p, em, backup_path=bak, aad="applied_fixes")
            self.assertEqual(res1["migrated"], 2)
            self.assertFalse(res1["already_encrypted"])
            self.assertTrue(bak.exists())
            self.assertNotIn("restart_service", p.read_text(encoding="utf-8"))

            dec = EncryptedRecordStore(p, em).read_records()
            self.assertEqual([r["operation_id"] for r in dec], ["OP-1", "OP-2"])

            # Idempotent second run
            res2 = migrate_plaintext_jsonl(p, em, backup_path=bak, aad="applied_fixes")
            self.assertEqual(res2["migrated"], 0)
            self.assertTrue(res2["already_encrypted"])
            self.assertEqual(res2["skipped_encrypted"], 2)


if __name__ == "__main__":
    unittest.main()
