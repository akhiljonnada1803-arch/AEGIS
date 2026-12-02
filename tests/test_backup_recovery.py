import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from storage.approval_store import SQLiteApprovalStore
from security.operator_auth import OperatorAuth
from storage.backup_recovery import (
    BackupError,
    BackupVerificationError,
    create_backup,
    restore_backup,
    verify_backup,
)
from storage.gateway_store import SQLiteGatewayStore


def _make_isolated_env(tmp_dir: Path) -> tuple[dict[str, Path], dict[str, str]]:
    paths = {
        "gateway_db": tmp_dir / "live" / "gateway_state.db",
        "approvals_db": tmp_dir / "live" / "consumed_approvals.db",
        "auth_db": tmp_dir / "live" / "operator_auth.sqlite3",
        "applied_fixes": tmp_dir / "live" / "applied_fixes.jsonl",
        "validations": tmp_dir / "live" / "validations.jsonl",
        "memory_store": tmp_dir / "live" / "memory.json",
    }
    paths["gateway_db"].parent.mkdir(parents=True, exist_ok=True)
    env = {
        "AEGIS_OPERATOR_USERNAME": "bak-op",
        "AEGIS_OPERATOR_PASSWORD": "bak-op-unique-password-2026",
        "AEGIS_AUTH_DB_PATH": str(paths["auth_db"]),
        "GATEWAY_DB_PATH": str(paths["gateway_db"]),
        "AEGIS_CONSUMED_APPROVALS_DB": str(paths["approvals_db"]),
        "APPLIED_FIXES_PATH": str(paths["applied_fixes"]),
        "MEMORY_STORE_PATH": str(paths["memory_store"]),
        "AEGIS_ENV": "development",
        "AEGIS_EXECUTION_MODE": "trueforge",
        "AEGIS_ALLOW_INSECURE_SIMULATION": "1",
    }
    return paths, env


class TestBackupAndRecovery(unittest.TestCase):
    def test_01_live_wal_multi_db_backup_manifest_and_restore_into_clean_dir(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            paths, env = _make_isolated_env(root)
            store = SQLiteGatewayStore(paths["gateway_db"])
            appr_store = SQLiteApprovalStore(paths["approvals_db"])
            OperatorAuth(db_path=str(paths["auth_db"]), username=env["AEGIS_OPERATOR_USERNAME"], password=env["AEGIS_OPERATOR_PASSWORD"])

            # Hold an open WAL writer to ensure live WAL pages are captured safely
            wal_conn = sqlite3.connect(str(paths["gateway_db"]), isolation_level=None)
            try:
                wal_conn.execute("PRAGMA journal_mode=WAL;")
                now = "2026-11-29T00:00:00+00:00"
                store.save_incident(
                    incident_id="IR-BAK-1",
                    scenario="db_conn_leak",
                    status="closed",
                    alert_json='{"incident_id":"IR-BAK-1"}',
                    proposal_json=None,
                    execution_json=None,
                    verification_json=None,
                    reconciliation_required=False,
                    created_at=now,
                    updated_at=now,
                    audit_events=[("incident.resolved", {"operation_id": "op-bak-1"})],
                )
                store.upsert_approval(
                    {
                        "approval_id": "APR-BAK-1",
                        "incident_id": "IR-BAK-1",
                        "proposal_id": "PROP-BAK-1",
                        "action": "restart_pod",
                        "target": "db-pool",
                        "status": "approved",
                        "execution_mode": "trueforge",
                        "created_at": now,
                    }
                )
                appr_store.consume_approval("APR-BAK-1", "PROP-BAK-1", "IR-BAK-1")
                paths["applied_fixes"].write_text(
                    json.dumps({"operation_id": "op-bak-1", "incident_id": "IR-BAK-1", "proposal_id": "PROP-BAK-1", "approval_id": "APR-BAK-1"}) + "\n",
                    encoding="utf-8",
                )
                paths["validations"].write_text(json.dumps({"proposal_id": "PROP-BAK-1", "status": "passed"}) + "\n", encoding="utf-8")
                paths["memory_store"].write_text("[]", encoding="utf-8")

                manifest = create_backup(root / "backups", paths=paths)
            finally:
                wal_conn.close()

            self.assertEqual(manifest["verification_status"], "verified")
            self.assertEqual(manifest["databases"]["gateway_db"]["schema_version"], SQLiteGatewayStore.LATEST_VERSION)
            self.assertTrue(manifest["consistency"]["consistent"])
            manifest_raw = json.dumps(manifest)
            self.assertNotIn(env["AEGIS_OPERATOR_PASSWORD"], manifest_raw)

            bdir = Path(manifest["backup_dir"])
            v = verify_backup(bdir)
            self.assertTrue(v["valid"])

            rec_dir = root / "recovery_stage"
            res = restore_backup(bdir, rec_dir, target_paths=paths, apply_cutover=False)
            self.assertTrue(res["restored"])
            self.assertFalse(res["cutover_applied"])
            self.assertFalse(res["auto_remediation_executed"])
            self.assertTrue((rec_dir / "gateway_state.db").exists())
            self.assertTrue((rec_dir / "consumed_approvals.db").exists())
            self.assertTrue((rec_dir / "operator_auth.sqlite3").exists())
        finally:
            tmp.cleanup()

    def test_02_missing_corrupt_checksum_and_interrupted_backup(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            paths, env = _make_isolated_env(root)
            SQLiteGatewayStore(paths["gateway_db"])
            SQLiteApprovalStore(paths["approvals_db"])
            # Missing auth_db -> fail closed
            with self.assertRaises(BackupError):
                create_backup(root / "backups", paths=paths)

            # Corrupt auth_db -> fail closed
            paths["auth_db"].write_bytes(b"corrupt sqlite bytes")
            with self.assertRaises(BackupError):
                create_backup(root / "backups", paths=paths)

            # Valid auth_db -> create backup, then test checksum mismatch
            paths["auth_db"].unlink()
            OperatorAuth(db_path=str(paths["auth_db"]), username=env["AEGIS_OPERATOR_USERNAME"], password=env["AEGIS_OPERATOR_PASSWORD"])
            manifest = create_backup(root / "backups", paths=paths)
            bdir = Path(manifest["backup_dir"])

            # Interrupted backup leaves no partial directory
            with mock.patch("storage.backup_recovery._backup_jsonl_safe", side_effect=RuntimeError("interrupted")):
                with self.assertRaises(RuntimeError):
                    create_backup(root / "backups_int", paths=paths)
            if (root / "backups_int").exists():
                self.assertEqual(list((root / "backups_int").iterdir()), [])

            # Checksum mismatch
            (bdir / "applied_fixes.jsonl").write_text('{"operation_id":"tampered"}\n', encoding="utf-8")
            with self.assertRaises(BackupVerificationError):
                verify_backup(bdir)
        finally:
            tmp.cleanup()

    def test_03_malformed_jsonl_duplicates_and_consistency_anomalies(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            paths, env = _make_isolated_env(root)
            store = SQLiteGatewayStore(paths["gateway_db"])
            appr_store = SQLiteApprovalStore(paths["approvals_db"])
            OperatorAuth(db_path=str(paths["auth_db"]), username=env["AEGIS_OPERATOR_USERNAME"], password=env["AEGIS_OPERATOR_PASSWORD"])

            now = "2026-11-29T00:00:00+00:00"
            store.save_incident("IR-AMB-1", "db_conn_leak", "ESCALATED", '{"incident_id":"IR-AMB-1"}', None, None, None, True, now, now)
            appr_store.consume_approval("APR-ORPHAN-CONSUME", "PROP-X", "IR-AMB-1")

            # Malformed trailing line + duplicate operation_id + unapproved ledger entry
            paths["applied_fixes"].write_text(
                "\n".join(
                    [
                        json.dumps({"operation_id": "op-dup", "approval_id": "APR-UNAPPROVED"}),
                        json.dumps({"operation_id": "op-dup", "approval_id": "APR-UNAPPROVED"}),
                        '{"operation_id":"partial-unterminated',
                    ]
                ),
                encoding="utf-8",
            )
            manifest = create_backup(root / "backups", paths=paths)
            self.assertEqual(manifest["verification_status"], "incomplete")
            self.assertIn("applied_fixes_ledger_invalid", manifest["incomplete_reasons"])
            self.assertEqual(manifest["ledgers"]["applied_fixes"]["malformed_lines"], [3])
            self.assertEqual(manifest["ledgers"]["applied_fixes"]["duplicate_operation_ids"], ["op-dup"])
            with self.assertRaises(BackupVerificationError):
                verify_backup(manifest["backup_dir"])
            with self.assertRaises(BackupVerificationError):
                restore_backup(manifest["backup_dir"], root / "rec_incomplete")
            cons = manifest["consistency"]
            self.assertFalse(cons["consistent"])
            self.assertEqual(cons["consumed_without_applied_fix"], ["APR-ORPHAN-CONSUME"])
            self.assertEqual(cons["applied_fix_without_approval"], ["APR-UNAPPROVED"])
            self.assertEqual(cons["ambiguous_or_escalated_incidents"], ["IR-AMB-1"])
            # Original live ledger untouched
            self.assertIn("partial-unterminated", paths["applied_fixes"].read_text(encoding="utf-8"))
        finally:
            tmp.cleanup()

    def test_04_pending_approval_restore_and_no_auto_remediation(self):
        from gateway.app import create_app
        from gateway.services.trueforge_adapter import TrueForgeAdapter, TrueForgePausedProposal

        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            paths, env = _make_isolated_env(root)
            SQLiteApprovalStore(paths["approvals_db"])
            with mock.patch.dict(os.environ, env, clear=False):
                app1 = create_app()
                c1 = TestClient(app1)
                self.assertEqual(c1.post("/api/auth/login", json={"username": env["AEGIS_OPERATOR_USERNAME"], "password": env["AEGIS_OPERATOR_PASSWORD"]}).status_code, 200)
                csrf = {"X-CSRF-Token": c1.cookies.get("aegis_csrf")}

                def _mk_paused(alert_dict):
                    return TrueForgePausedProposal(
                        session_id="s-bak",
                        turn_id="t-bak",
                        agent_id="ag-bak",
                        tool_call_id="tc-bak",
                        thread_id="main",
                        tool_name="apply_fix",
                        proposal_id=f"PROP-{alert_dict['incident_id']}-BAK",
                        incident_id=alert_dict["incident_id"],
                        action="restart_pod",
                        target="db-pool",
                        change_id="CHG-BAK",
                        reason="Pool leak",
                    )

                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=_mk_paused):
                    trig = c1.post("/api/incidents/trigger", json={"scenario": "db_conn_leak"}, headers=csrf)
                    self.assertEqual(trig.status_code, 200)
                    run_id = trig.json()["id"]
                    apr_id = trig.json()["approval"]["approval_id"]

                manifest = create_backup(root / "backups", paths=paths)
                self.assertIn(apr_id, manifest["consistency"]["pending_approvals"])

                # Simulate accidental data loss on live files, then restore with explicit cutover
                paths["gateway_db"].unlink()
                with mock.patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp") as mock_exec:
                    res = restore_backup(
                        Path(manifest["backup_dir"]),
                        root / "recovery_stage",
                        target_paths=paths,
                        apply_cutover=True,
                    )
                    self.assertTrue(res["cutover_applied"])
                    self.assertFalse(res["auto_remediation_executed"])
                    mock_exec.assert_not_called()

                os.environ["AEGIS_OPERATOR_PASSWORD"] = env["AEGIS_OPERATOR_PASSWORD"]
                with mock.patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp") as mock_exec2:
                    app2 = create_app()
                    c2 = TestClient(app2, cookies=c1.cookies)
                    apprs = c2.get("/api/approvals").json()["items"]
                    self.assertEqual(len(apprs), 1)
                    self.assertEqual(apprs[0]["status"], "pending")
                    mock_exec2.assert_not_called()
        finally:
            tmp.cleanup()

    def test_05_encrypted_jsonl_backup_verify_restore_and_key_failures(self):
        import base64
        from storage.encrypted_records import append_jsonl_record, read_jsonl_records

        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            paths, env = _make_isolated_env(root)
            key_b64 = base64.b64encode(os.urandom(32)).decode("ascii")
            wrong_key_b64 = base64.b64encode(os.urandom(32)).decode("ascii")

            store = SQLiteGatewayStore(paths["gateway_db"])
            appr_store = SQLiteApprovalStore(paths["approvals_db"])
            OperatorAuth(db_path=str(paths["auth_db"]), username=env["AEGIS_OPERATOR_USERNAME"], password=env["AEGIS_OPERATOR_PASSWORD"])
            now = "2026-11-29T00:00:00+00:00"
            store.upsert_approval({"approval_id": "APR-ENC-1", "incident_id": "IR-ENC-1", "proposal_id": "PROP-ENC-1", "action": "restart_pod", "target": "db", "status": "approved", "created_at": now})
            appr_store.consume_approval("APR-ENC-1", "PROP-ENC-1", "IR-ENC-1")

            with mock.patch.dict(os.environ, {"AEGIS_ENCRYPT_AT_REST": "1", "AEGIS_DATA_ENCRYPTION_KEY": key_b64}, clear=False):
                append_jsonl_record(paths["applied_fixes"], {"operation_id": "op-enc-1", "approval_id": "APR-ENC-1", "incident_id": "IR-ENC-1", "secret_note": "sensitive-op"}, aad="applied_fixes")
                append_jsonl_record(paths["validations"], {"proposal_id": "PROP-ENC-1", "status": "passed"}, aad="validations")
                orig_bytes = paths["applied_fixes"].read_bytes()
                orig_val_bytes = paths["validations"].read_bytes()

                manifest = create_backup(root / "backups", paths=paths)
                self.assertEqual(manifest["verification_status"], "verified")
                self.assertEqual(manifest["ledgers"]["applied_fixes"]["record_count"], 1)
                self.assertEqual(manifest["ledgers"]["applied_fixes"]["encrypted_count"], 1)
                self.assertEqual(manifest["ledgers"]["validations"]["record_count"], 1)
                self.assertEqual(manifest["ledgers"]["validations"]["encrypted_count"], 1)
                self.assertTrue(manifest["consistency"]["consistent"])
                # Never leak key or decrypted payload into manifest
                m_raw = json.dumps(manifest)
                self.assertNotIn(key_b64, m_raw)
                self.assertNotIn("sensitive-op", m_raw)

                bdir = Path(manifest["backup_dir"])
                # Original encrypted envelope bytes preserved verbatim
                self.assertEqual((bdir / "applied_fixes.jsonl").read_bytes(), orig_bytes)
                self.assertEqual((bdir / "validations.jsonl").read_bytes(), orig_val_bytes)
                self.assertTrue(verify_backup(bdir)["valid"])

                rec_dir = root / "rec_enc"
                res = restore_backup(bdir, rec_dir, target_paths=paths, apply_cutover=True)
                self.assertTrue(res["cutover_applied"])
                self.assertEqual(paths["applied_fixes"].read_bytes(), orig_bytes)
                self.assertEqual(paths["validations"].read_bytes(), orig_val_bytes)
                decrypted = read_jsonl_records(paths["applied_fixes"])
                self.assertEqual(decrypted[0]["operation_id"], "op-enc-1")

                # Tampered ciphertext in applied_fixes or validations -> verify fails closed
                tampered_dir = root / "tampered_bak"
                shutil.copytree(bdir, tampered_dir)
                env_obj = json.loads((tampered_dir / "applied_fixes.jsonl").read_text(encoding="utf-8").strip())
                env_obj["ciphertext"] = "AAAA" + env_obj["ciphertext"][4:]
                (tampered_dir / "applied_fixes.jsonl").write_text(json.dumps(env_obj) + "\n", encoding="utf-8")
                with self.assertRaises(BackupVerificationError):
                    verify_backup(tampered_dir)

                tampered_val_dir = root / "tampered_val_bak"
                shutil.copytree(bdir, tampered_val_dir)
                val_obj = json.loads((tampered_val_dir / "validations.jsonl").read_text(encoding="utf-8").strip())
                val_obj["ciphertext"] = "AAAA" + val_obj["ciphertext"][4:]
                (tampered_val_dir / "validations.jsonl").write_text(json.dumps(val_obj) + "\n", encoding="utf-8")
                with self.assertRaises(BackupVerificationError):
                    verify_backup(tampered_val_dir)

                # Wrong AAD on validations.jsonl -> incomplete + verify/restore fail closed
                bad_aad_val = root / "bad_aad_validations.jsonl"
                append_jsonl_record(bad_aad_val, {"proposal_id": "PROP-BAD-AAD", "status": "passed"}, aad="applied_fixes")
                bad_paths = dict(paths)
                bad_paths["validations"] = bad_aad_val
                m_badaad = create_backup(root / "backups_badaad", paths=bad_paths)
                self.assertEqual(m_badaad["verification_status"], "incomplete")
                self.assertIn("validations_ledger_invalid", m_badaad["incomplete_reasons"])
                with self.assertRaises(BackupVerificationError):
                    verify_backup(m_badaad["backup_dir"])
                with self.assertRaises(BackupVerificationError):
                    restore_backup(m_badaad["backup_dir"], root / "rec_badaad")

            # Missing key -> backup marked incomplete, verify fails closed
            with mock.patch.dict(os.environ, {"AEGIS_DATA_ENCRYPTION_KEY": ""}, clear=False):
                os.environ.pop("AEGIS_DATA_ENCRYPTION_KEY", None)
                m_nokey = create_backup(root / "backups_nokey", paths=paths)
                self.assertEqual(m_nokey["verification_status"], "incomplete")
                with self.assertRaises(BackupVerificationError):
                    verify_backup(m_nokey["backup_dir"])

            # Wrong key -> backup marked incomplete, verify fails closed
            with mock.patch.dict(os.environ, {"AEGIS_DATA_ENCRYPTION_KEY": wrong_key_b64}, clear=False):
                m_badkey = create_backup(root / "backups_badkey", paths=paths)
                self.assertEqual(m_badkey["verification_status"], "incomplete")
                with self.assertRaises(BackupVerificationError):
                    verify_backup(m_badkey["backup_dir"])
        finally:
            tmp.cleanup()

    def test_06_approval_db_path_precedence_matches_actions_mcp(self):
        from storage.backup_recovery import resolve_persistent_paths

        with mock.patch.dict(
            os.environ,
            {
                "APPROVAL_STORE_PATH": "/tmp/actions_appr.db",
                "AEGIS_CONSUMED_APPROVALS_DB": "/tmp/legacy_appr.db",
                "APPLIED_FIXES_PATH": "/tmp/fixes.jsonl",
            },
            clear=False,
        ):
            p = resolve_persistent_paths()
            self.assertEqual(p["approvals_db"], Path("/tmp/actions_appr.db"))

        with mock.patch.dict(
            os.environ,
            {"AEGIS_CONSUMED_APPROVALS_DB": "/tmp/legacy_appr.db", "APPLIED_FIXES_PATH": "/tmp/fixes.jsonl"},
            clear=False,
        ):
            os.environ.pop("APPROVAL_STORE_PATH", None)
            p2 = resolve_persistent_paths()
            self.assertEqual(p2["approvals_db"], Path("/tmp/legacy_appr.db"))

    def test_07_manifest_path_confinement_blocks_traversal_and_symlinks(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            paths, env = _make_isolated_env(root)
            SQLiteGatewayStore(paths["gateway_db"])
            SQLiteApprovalStore(paths["approvals_db"])
            OperatorAuth(db_path=str(paths["auth_db"]), username=env["AEGIS_OPERATOR_USERNAME"], password=env["AEGIS_OPERATOR_PASSWORD"])
            manifest = create_backup(root / "backups", paths=paths)
            bdir = Path(manifest["backup_dir"])
            mpath = bdir / "manifest.json"
            orig_m = json.loads(mpath.read_text(encoding="utf-8"))

            for bad_name in ("../escape.db", str(paths["gateway_db"].resolve()), "unexpected.db"):
                bad_m = json.loads(json.dumps(orig_m))
                bad_m["databases"]["gateway_db"]["file"] = bad_name
                mpath.write_text(json.dumps(bad_m), encoding="utf-8")
                with self.assertRaises(BackupVerificationError):
                    verify_backup(bdir)
                with self.assertRaises(BackupVerificationError):
                    restore_backup(bdir, root / "rec_bad")

            # Restore valid manifest, then test missing artifact & symlink rejection
            mpath.write_text(json.dumps(orig_m), encoding="utf-8")
            with mock.patch.object(Path, "is_symlink", return_value=True):
                with self.assertRaises(BackupVerificationError):
                    verify_backup(bdir)
            (bdir / "applied_fixes.jsonl").unlink()
            with self.assertRaises(BackupVerificationError):
                verify_backup(bdir)
        finally:
            tmp.cleanup()

    def test_08_cutover_fault_injection_and_rollback(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            paths, env = _make_isolated_env(root)
            store = SQLiteGatewayStore(paths["gateway_db"])
            SQLiteApprovalStore(paths["approvals_db"])
            OperatorAuth(db_path=str(paths["auth_db"]), username=env["AEGIS_OPERATOR_USERNAME"], password=env["AEGIS_OPERATOR_PASSWORD"])
            now = "2026-11-29T00:00:00+00:00"
            store.save_incident("IR-BAK-ORIG", "db_conn_leak", "closed", '{"incident_id":"IR-BAK-ORIG"}', None, None, None, False, now, now)
            manifest = create_backup(root / "backups", paths=paths)
            bdir = Path(manifest["backup_dir"])

            # Mutate live DB to distinguish pre-cutover live state from backup state
            store.save_incident("IR-LIVE-NEW", "db_conn_leak", "investigating", '{"incident_id":"IR-LIVE-NEW"}', None, None, None, False, now, now)

            # 1. Fail before cutover (verification failure) -> live untouched
            with mock.patch("storage.backup_recovery.verify_backup", side_effect=BackupVerificationError("pre-cutover fail")):
                with self.assertRaises(BackupVerificationError):
                    restore_backup(bdir, root / "rec1", target_paths=paths, apply_cutover=True)
            self.assertEqual({i["incident_id"] for i in store.load_all_incidents()}, {"IR-BAK-ORIG", "IR-LIVE-NEW"})

            # 2. Fail on 1st replacement -> live untouched
            with mock.patch("storage.backup_recovery.os.replace", side_effect=OSError("disk full on first replace")):
                with self.assertRaises(BackupVerificationError):
                    restore_backup(bdir, root / "rec_first", target_paths=paths, apply_cutover=True)
            self.assertEqual({i["incident_id"] for i in store.load_all_incidents()}, {"IR-BAK-ORIG", "IR-LIVE-NEW"})

            # 3. Fail on 2nd replacement -> 1st replacement rolled back cleanly (no mixed DB state)
            real_replace = os.replace
            calls = {"n": 0}

            def fail_second_replace(src, dst):
                calls["n"] += 1
                if calls["n"] == 2:
                    raise OSError("disk full on second replace")
                return real_replace(src, dst)

            with mock.patch("storage.backup_recovery.os.replace", side_effect=fail_second_replace):
                with self.assertRaises(BackupVerificationError) as ctx:
                    restore_backup(bdir, root / "rec2", target_paths=paths, apply_cutover=True)
                self.assertIn("rolled back", str(ctx.exception))
            self.assertEqual({i["incident_id"] for i in store.load_all_incidents()}, {"IR-BAK-ORIG", "IR-LIVE-NEW"})

            # 4. Fail during rollback itself -> fail closed with clear recovery path
            real_copy2 = shutil.copy2
            calls["n"] = 0

            def fail_rollback_copy(src, dst, *args, **kwargs):
                if "pre_cutover_live_" in str(src):
                    raise OSError("rollback IO error")
                return real_copy2(src, dst, *args, **kwargs)

            with mock.patch("storage.backup_recovery.os.replace", side_effect=fail_second_replace), \
                 mock.patch("storage.backup_recovery.shutil.copy2", side_effect=fail_rollback_copy):
                with self.assertRaises(BackupVerificationError) as ctx2:
                    restore_backup(bdir, root / "rec3", target_paths=paths, apply_cutover=True)
                self.assertIn("Manual recovery required", str(ctx2.exception))
                self.assertIn("rec3", str(ctx2.exception))
        finally:
            tmp.cleanup()

    @unittest.skipUnless(os.name == "posix", "POSIX permissions check")
    def test_09_posix_permissions_enforced(self):
        import stat

        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            paths, env = _make_isolated_env(root)
            SQLiteGatewayStore(paths["gateway_db"])
            SQLiteApprovalStore(paths["approvals_db"])
            OperatorAuth(db_path=str(paths["auth_db"]), username=env["AEGIS_OPERATOR_USERNAME"], password=env["AEGIS_OPERATOR_PASSWORD"])
            manifest = create_backup(root / "backups", paths=paths)
            bdir = Path(manifest["backup_dir"])
            self.assertEqual(stat.S_IMODE(bdir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE((bdir / "gateway_state.db").stat().st_mode), 0o600)
            rec = root / "rec_perm"
            restore_backup(bdir, rec, target_paths=paths, apply_cutover=True)
            self.assertEqual(stat.S_IMODE(rec.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(paths["gateway_db"].stat().st_mode), 0o600)
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
