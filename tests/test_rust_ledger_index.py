"""Comprehensive parity, concurrency, stale-index, fallback, and security tests for AEGIS Rust Engine v0.2."""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import aegis_rust_engine
import apply_fix_server
import incident_intel_server
from state import issue_approval_token
from storage.encrypted_records import EncryptedRecordStore, append_jsonl_record
from security.encryption_manager import EncryptionManager
from security.key_manager import KeyManager


def _sha_bound(inc: str, prop: str, act: str, tgt: str, cid: str) -> str:
    return hashlib.sha256(f"{inc}|{prop}|{act}|{tgt}|{cid}".encode("utf-8")).hexdigest()


def _make_validation(inc: str, prop: str, act: str = "rollback_deploy", tgt: str = "checkout-api", cid: str = "CFG-1", status: str = "passed", ts: float | None = None) -> dict:
    return {
        "incident_id": inc,
        "proposal_id": prop,
        "action": act,
        "target_service": tgt,
        "change_id": cid,
        "sha256": _sha_bound(inc, prop, act, tgt, cid),
        "status": status,
        "timestamp": ts if ts is not None else time.time(),
    }


class TestRustLedgerIndex(unittest.TestCase):
    def setUp(self):
        aegis_rust_engine.clear_ledger_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.vpath = self.tmp_dir / "validations.jsonl"
        self.fpath = self.tmp_dir / "applied_fixes.jsonl"
        self.db_path = self.tmp_dir / "consumed_approvals.db"

    def tearDown(self):
        aegis_rust_engine.clear_ledger_cache()
        self._tmp.cleanup()

    def test_default_flag_is_off(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AEGIS_USE_RUST_LEDGER_INDEX", None)
            self.assertFalse(apply_fix_server.is_rust_ledger_index_enabled())

    def test_missing_files_parity(self):
        missing_v = str(self.tmp_dir / "missing_v.jsonl")
        missing_f = str(self.tmp_dir / "missing_f.jsonl")
        self.assertEqual(json.loads(aegis_rust_engine.find_validation_records(missing_v, "IR-1", "P-1")), [])
        self.assertEqual(aegis_rust_engine.check_applied_fix_exists(missing_f, "P-1", "A-1"), (False, ""))
        self.assertIsNone(aegis_rust_engine.find_applied_fix_by_operation(missing_f, "OP-1"))

    def test_empty_and_malformed_records_fail_closed(self):
        empty_file = self.tmp_dir / "empty.jsonl"
        empty_file.write_text("", encoding="utf-8")
        self.assertEqual(json.loads(aegis_rust_engine.find_validation_records(str(empty_file), "IR-1", "P-1")), [])

        malformed = self.tmp_dir / "bad.jsonl"
        malformed.write_text('{"incident_id": "IR-1"}\n{broken json\n', encoding="utf-8")
        with self.assertRaises(ValueError):
            aegis_rust_engine.find_validation_records(str(malformed), "IR-1", "P-1")

    def test_unicode_and_escaped_json_parity(self):
        rec = {
            "operation_id": "OP-UNI-1",
            "incident_id": "IR-ÜÑÎ",
            "proposal_id": "PROP-🔥",
            "approval_id": "APPR-1",
            "reason": 'Escaped "quotes" \\ backslash and unicode 服务名称',
        }
        self.fpath.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
        found_raw = aegis_rust_engine.find_applied_fix_by_operation(str(self.fpath), "OP-UNI-1")
        self.assertIsNotNone(found_raw)
        found = json.loads(found_raw)
        self.assertEqual(found["reason"], rec["reason"])
        self.assertEqual(aegis_rust_engine.check_applied_fix_exists(str(self.fpath), "PROP-🔥", ""), (True, "proposal_id"))

    def test_duplicate_records_and_latest_validation_parity(self):
        v1 = _make_validation("IR-1", "P-1", status="failed", ts=time.time() - 10)
        v2 = _make_validation("IR-1", "P-1", status="passed", ts=time.time())
        self.vpath.write_text(json.dumps(v1) + "\n" + json.dumps(v2) + "\n", encoding="utf-8")

        cands = json.loads(aegis_rust_engine.find_validation_records(str(self.vpath), "IR-1", "P-1"))
        self.assertEqual(len(cands), 2)
        self.assertEqual(cands[-1]["status"], "passed")

        # Duplicate proposal_id vs approval_id priority matches file order
        f1 = {"operation_id": "OP-1", "proposal_id": "P-DUP", "approval_id": "A-OTHER"}
        f2 = {"operation_id": "OP-2", "proposal_id": "P-OTHER", "approval_id": "A-DUP"}
        self.fpath.write_text(json.dumps(f1) + "\n" + json.dumps(f2) + "\n", encoding="utf-8")
        self.assertEqual(aegis_rust_engine.check_applied_fix_exists(str(self.fpath), "P-DUP", "A-DUP"), (True, "proposal_id"))

    def test_append_modification_and_stale_index_invalidation(self):
        self.vpath.write_text(json.dumps(_make_validation("IR-1", "P-1")) + "\n", encoding="utf-8")
        self.assertEqual(len(json.loads(aegis_rust_engine.find_validation_records(str(self.vpath), "IR-1", "P-1"))), 1)
        self.assertEqual(len(json.loads(aegis_rust_engine.find_validation_records(str(self.vpath), "IR-1", "P-2"))), 0)

        # Append a new record — index must invalidate immediately
        with self.vpath.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(_make_validation("IR-1", "P-2")) + "\n")
        self.assertEqual(len(json.loads(aegis_rust_engine.find_validation_records(str(self.vpath), "IR-1", "P-2"))), 1)

        # Overwrite with same byte length (different content) — edge_hash must invalidate
        rec_a = json.dumps({"operation_id": "OP-AAA", "proposal_id": "P-AAA", "approval_id": "A-AAA"}) + "\n"
        rec_b = json.dumps({"operation_id": "OP-BBB", "proposal_id": "P-BBB", "approval_id": "A-BBB"}) + "\n"
        self.assertEqual(len(rec_a), len(rec_b))
        self.fpath.write_text(rec_a, encoding="utf-8")
        self.assertTrue(aegis_rust_engine.check_applied_fix_exists(str(self.fpath), "P-AAA", "")[0])
        self.fpath.write_text(rec_b, encoding="utf-8")
        self.assertFalse(aegis_rust_engine.check_applied_fix_exists(str(self.fpath), "P-AAA", "")[0])
        self.assertTrue(aegis_rust_engine.check_applied_fix_exists(str(self.fpath), "P-BBB", "")[0])

    def test_adversarial_middle_record_tamper_with_restored_mtime(self):
        r0 = json.dumps(_make_validation("IR-0", "P-0", status="passed", ts=1700000000.0)) + "\n"
        r1_orig = json.dumps(_make_validation("IR-1", "P-1", status="passed", ts=1700000000.0)) + "\n"
        r1_mod = json.dumps(_make_validation("IR-1", "P-1", status="failed", ts=1700000000.0)) + "\n"
        r2 = json.dumps(_make_validation("IR-2", "P-2", status="passed", ts=1700000000.0)) + "\n"
        self.assertEqual(len(r1_orig), len(r1_mod))

        self.vpath.write_text(r0 + r1_orig + r2, encoding="utf-8")
        st = os.stat(self.vpath)

        before = json.loads(aegis_rust_engine.find_validation_records(str(self.vpath), "IR-1", "P-1"))
        self.assertEqual(before[0]["status"], "passed")

        # Tamper middle record with identical byte size and restore original atime/mtime
        self.vpath.write_text(r0 + r1_mod + r2, encoding="utf-8")
        os.utime(self.vpath, ns=(st.st_atime_ns, st.st_mtime_ns))

        after = json.loads(aegis_rust_engine.find_validation_records(str(self.vpath), "IR-1", "P-1"))
        self.assertEqual(after[0]["status"], "failed")

    def test_partial_final_line_does_not_cache_stale_or_corrupt(self):
        self.fpath.write_text(json.dumps({"operation_id": "OP-1", "proposal_id": "P-1"}) + "\n", encoding="utf-8")
        self.assertTrue(aegis_rust_engine.check_applied_fix_exists(str(self.fpath), "P-1", "")[0])

        # Simulate partial concurrent append
        with self.fpath.open("a", encoding="utf-8") as fh:
            fh.write('{"operation_id": "OP-2", "proposal_id":')
        with self.assertRaises(ValueError):
            aegis_rust_engine.check_applied_fix_exists(str(self.fpath), "P-2", "")

        # Complete the line — subsequent lookup must succeed cleanly
        with self.fpath.open("a", encoding="utf-8") as fh:
            fh.write(' "P-2"}\n')
        self.assertTrue(aegis_rust_engine.check_applied_fix_exists(str(self.fpath), "P-2", "")[0])

    def test_100k_record_ledger_parity(self):
        with self.vpath.open("w", encoding="utf-8") as fh:
            for i in range(100_000):
                fh.write(json.dumps(_make_validation(f"IR-{i % 500}", f"P-{i}")) + "\n")
        res = json.loads(aegis_rust_engine.find_validation_records(str(self.vpath), "IR-499", "P-99999"))
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["proposal_id"], "P-99999")

    def test_concurrent_readers_and_append_read_consistency(self):
        with self.fpath.open("w", encoding="utf-8") as fh:
            for i in range(500):
                fh.write(json.dumps({"operation_id": f"OP-{i}", "proposal_id": f"P-{i}", "approval_id": f"A-{i}"}) + "\n")

        def reader(idx: int):
            return aegis_rust_engine.check_applied_fix_exists(str(self.fpath), f"P-{idx % 500}", "")

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(reader, range(200)))
        self.assertTrue(all(r == (True, "proposal_id") for r in results))

        # Concurrent append + read: every read after append completes must see the appended item
        with self.fpath.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"operation_id": "OP-NEW", "proposal_id": "P-NEW", "approval_id": "A-NEW"}) + "\n")
        self.assertEqual(aegis_rust_engine.check_applied_fix_exists(str(self.fpath), "P-NEW", ""), (True, "proposal_id"))

    def test_encrypted_mode_fallback_and_envelope_rejection(self):
        import base64
        test_key = base64.b64encode(b"a" * 32).decode("ascii")
        env = {
            "ENFORCE_VALIDATION": "1",
            "ENFORCE_APPROVAL": "1",
            "AEGIS_USE_RUST_LEDGER_INDEX": "1",
            "AEGIS_ENCRYPT_AT_REST": "1",
            "AEGIS_DATA_ENCRYPTION_KEY": test_key,
            "VALIDATIONS_PATH": str(self.vpath),
            "APPLIED_FIXES_PATH": str(self.fpath),
            "APPROVAL_STORE_PATH": str(self.db_path),
        }
        with mock.patch.dict(os.environ, env):
            km = KeyManager()
            em = EncryptionManager(km)
            store = EncryptedRecordStore(self.vpath, em)
            store.append(_make_validation("IR-ENC", "P-ENC"), aad="validations")

            # Direct Rust call rejects AES-256-GCM envelope
            with self.assertRaises(ValueError):
                aegis_rust_engine.find_validation_records(str(self.vpath), "IR-ENC", "P-ENC")

            # End-to-end apply_fix with AEGIS_USE_RUST_LEDGER_INDEX=1 still succeeds via Python decryption fallback
            tok = issue_approval_token(
                incident_id="IR-ENC",
                proposal_id="P-ENC",
                action="rollback_deploy",
                target_service="checkout-api",
                change_id="CFG-1",
                approver="auditor",
            )
            res = apply_fix_server.apply_fix(
                action="rollback_deploy",
                target="checkout-api",
                change_id="CFG-1",
                reason="Encrypted fallback test",
                incident_id="IR-ENC",
                proposal_id="P-ENC",
                approval_token=tok,
            )
        self.assertEqual(res["status"], "simulated_applied")

    def test_import_and_runtime_error_fallback_with_security_regressions(self):
        val = _make_validation("IR-SEC", "P-SEC")
        self.vpath.write_text(json.dumps(val) + "\n", encoding="utf-8")
        tok = issue_approval_token(
            incident_id="IR-SEC",
            proposal_id="P-SEC",
            action="rollback_deploy",
            target_service="checkout-api",
            change_id="CFG-1",
            approver="auditor",
        )
        env = {
            "ENFORCE_VALIDATION": "1",
            "ENFORCE_APPROVAL": "1",
            "AEGIS_USE_RUST_LEDGER_INDEX": "1",
            "AEGIS_ENCRYPT_AT_REST": "0",
            "VALIDATIONS_PATH": str(self.vpath),
            "APPLIED_FIXES_PATH": str(self.fpath),
            "APPROVAL_STORE_PATH": str(self.db_path),
        }

        # 1. ImportError fallback
        with mock.patch.dict(os.environ, env):
            with mock.patch.dict(sys.modules, {"aegis_rust_engine": None}):
                res = apply_fix_server.apply_fix(
                    action="rollback_deploy",
                    target="checkout-api",
                    change_id="CFG-1",
                    reason="ImportError fallback",
                    incident_id="IR-SEC",
                    proposal_id="P-SEC",
                    approval_token=tok,
                )
        self.assertEqual(res["status"], "simulated_applied")

        # 2. Replay protection regression with Rust enabled
        with mock.patch.dict(os.environ, env):
            replay = apply_fix_server.apply_fix(
                action="rollback_deploy",
                target="checkout-api",
                change_id="CFG-1",
                reason="Replay attempt",
                incident_id="IR-SEC",
                proposal_id="P-SEC",
                approval_token=tok,
            )
        self.assertEqual(replay["status"], "rejected")

        # 3. RuntimeError fallback + SHA-256 mismatch rejection
        bad_val = _make_validation("IR-BADSHA", "P-BADSHA")
        bad_val["sha256"] = "0" * 64
        self.vpath.write_text(json.dumps(bad_val) + "\n", encoding="utf-8")
        tok_bad = issue_approval_token(
            incident_id="IR-BADSHA",
            proposal_id="P-BADSHA",
            action="rollback_deploy",
            target_service="checkout-api",
            change_id="CFG-1",
            approver="auditor",
        )
        broken = types.ModuleType("aegis_rust_engine")
        def _boom(*args, **kwargs):
            raise RuntimeError("Simulated Rust crash")
        broken.check_applied_fix_exists = _boom
        broken.find_validation_records = _boom
        broken.find_applied_fix_by_operation = _boom
        with mock.patch.dict(os.environ, env):
            with mock.patch.dict(sys.modules, {"aegis_rust_engine": broken}):
                res_bad = apply_fix_server.apply_fix(
                    action="rollback_deploy",
                    target="checkout-api",
                    change_id="CFG-1",
                    reason="Bad SHA test",
                    incident_id="IR-BADSHA",
                    proposal_id="P-BADSHA",
                    approval_token=tok_bad,
                )
        self.assertEqual(res_bad["status"], "rejected")
        self.assertIn("No prior validation record found", res_bad["reason"])


if __name__ == "__main__":
    unittest.main()
