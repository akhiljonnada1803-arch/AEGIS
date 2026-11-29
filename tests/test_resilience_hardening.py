import base64
import json
import multiprocessing
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from gateway.app import GatewayController, LedgerRecoveryError
from gateway.services.metrics_service import OperationalMetrics
from gateway.services.trueforge_adapter import TrueForgeAdapter, TrueForgeAdapterError
from storage.approval_store import SQLiteApprovalStore
from storage.encrypted_records import append_jsonl_record, read_jsonl_records
from storage.gateway_store import SQLiteGatewayStore


def _mp_append_worker(path_str: str, worker_id: int, count: int, enc_key: str) -> None:
    if enc_key:
        os.environ["AEGIS_ENCRYPT_AT_REST"] = "1"
        os.environ["AEGIS_DATA_ENCRYPTION_KEY"] = enc_key
    else:
        os.environ["AEGIS_ENCRYPT_AT_REST"] = "0"
    target = Path(path_str)
    for i in range(count):
        append_jsonl_record(
            target,
            {"worker": worker_id, "seq": i, "operation_id": f"op-mp-{worker_id}-{i}", "payload": "x" * 200},
            aad="applied_fixes",
        )


class TestPhase4ResilienceHardening(unittest.TestCase):
    def test_fix1_consumed_approvals_precedence_and_encrypted_ledger_recovery(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            gw_db = root / "gw.db"
            fixes_path = root / "applied_fixes.jsonl"
            legacy_appr_db = root / "legacy_consumed.db"
            primary_appr_db = root / "primary_consumed.db"
            key_b64 = base64.b64encode(os.urandom(32)).decode("ascii")
            wrong_key_b64 = base64.b64encode(os.urandom(32)).decode("ascii")

            SQLiteApprovalStore(legacy_appr_db).consume_approval("APR-LEG-1", "PROP-LEG-1", "IR-1")
            SQLiteApprovalStore(primary_appr_db).consume_approval("APR-PRI-1", "PROP-PRI-1", "IR-1")

            # 1. AEGIS_CONSUMED_APPROVALS_DB precedence when APPROVAL_STORE_PATH unset
            with mock.patch.dict(
                os.environ,
                {
                    "GATEWAY_DB_PATH": str(gw_db),
                    "APPLIED_FIXES_PATH": str(fixes_path),
                    "AEGIS_CONSUMED_APPROVALS_DB": str(legacy_appr_db),
                    "AEGIS_ENCRYPT_AT_REST": "1",
                    "AEGIS_DATA_ENCRYPTION_KEY": key_b64,
                },
                clear=False,
            ):
                os.environ.pop("APPROVAL_STORE_PATH", None)
                append_jsonl_record(
                    fixes_path,
                    {"operation_id": "op-enc-rec-1", "approval_id": "APR-LEG-1", "proposal_id": "PROP-LEG-1", "incident_id": "IR-1"},
                    aad="applied_fixes",
                )
                by_appr, _, consumed, _ = GatewayController._load_actions_ledgers()
                self.assertIn("APR-LEG-1", consumed)
                self.assertNotIn("APR-PRI-1", consumed)
                self.assertEqual(by_appr["APR-LEG-1"]["operation_id"], "op-enc-rec-1")

            # 2. APPROVAL_STORE_PATH takes precedence over AEGIS_CONSUMED_APPROVALS_DB
            with mock.patch.dict(
                os.environ,
                {
                    "APPLIED_FIXES_PATH": str(fixes_path),
                    "APPROVAL_STORE_PATH": str(primary_appr_db),
                    "AEGIS_CONSUMED_APPROVALS_DB": str(legacy_appr_db),
                    "AEGIS_DATA_ENCRYPTION_KEY": key_b64,
                },
                clear=False,
            ):
                _, _, consumed2, _ = GatewayController._load_actions_ledgers()
                self.assertIn("APR-PRI-1", consumed2)
                self.assertNotIn("APR-LEG-1", consumed2)

            # 3. Missing key -> LedgerRecoveryError + startup fails closed without executing apply_fix
            store = SQLiteGatewayStore(gw_db)
            now = "2026-11-29T00:00:00+00:00"
            store.save_incident("IR-1", "db_conn_leak", "AWAITING_HUMAN_APPROVAL", '{"incident_id":"IR-1","service":"db","metric":"m","value":1.0,"threshold":0.5,"normal":0.1,"severity":"high","triggered_at":"2026-11-29T00:00:00Z","description":"d"}', None, None, None, False, now, now)
            with mock.patch.dict(
                os.environ,
                {"GATEWAY_DB_PATH": str(gw_db), "APPLIED_FIXES_PATH": str(fixes_path), "AEGIS_DATA_ENCRYPTION_KEY": ""},
                clear=False,
            ):
                os.environ.pop("AEGIS_DATA_ENCRYPTION_KEY", None)
                with self.assertRaises(LedgerRecoveryError):
                    GatewayController._load_actions_ledgers()
                with self.assertRaises(LedgerRecoveryError):
                    GatewayController(store=store)

            # 4. Wrong key -> LedgerRecoveryError
            with mock.patch.dict(
                os.environ,
                {"APPLIED_FIXES_PATH": str(fixes_path), "AEGIS_DATA_ENCRYPTION_KEY": wrong_key_b64},
                clear=False,
            ):
                with self.assertRaises(LedgerRecoveryError):
                    GatewayController._load_actions_ledgers()

            # 5. Tampered encrypted ledger -> LedgerRecoveryError
            tampered = root / "tampered.jsonl"
            env_obj = json.loads(fixes_path.read_text(encoding="utf-8").strip())
            env_obj["ciphertext"] = "AAAA" + env_obj["ciphertext"][4:]
            tampered.write_text(json.dumps(env_obj) + "\n", encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {"APPLIED_FIXES_PATH": str(tampered), "AEGIS_DATA_ENCRYPTION_KEY": key_b64},
                clear=False,
            ):
                with self.assertRaises(LedgerRecoveryError):
                    GatewayController._load_actions_ledgers()

            # 6. Plaintext compatibility
            plain = root / "plain.jsonl"
            plain.write_text(json.dumps({"operation_id": "op-plain-1", "approval_id": "APR-PL-1"}) + "\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"APPLIED_FIXES_PATH": str(plain), "AEGIS_STRICT_ENCRYPTED_READ": "0"}, clear=False):
                by_appr_pl, _, _, _ = GatewayController._load_actions_ledgers()
                self.assertEqual(by_appr_pl["APR-PL-1"]["operation_id"], "op-plain-1")
        finally:
            tmp.cleanup()

    def test_fix2_cross_process_jsonl_append_and_lock_release_on_exception(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            plain_log = root / "concurrent_plain.jsonl"
            enc_log = root / "concurrent_enc.jsonl"
            key_b64 = base64.b64encode(os.urandom(32)).decode("ascii")

            ctx = multiprocessing.get_context("spawn")
            procs = [
                ctx.Process(target=_mp_append_worker, args=(str(plain_log), wid, 10, ""))
                for wid in range(4)
            ]
            for p in procs:
                p.start()
            for p in procs:
                p.join(timeout=20)
                self.assertEqual(p.exitcode, 0)

            lines = plain_log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 40)
            for line in lines:
                rec = json.loads(line)
                self.assertIn("operation_id", rec)

            # Concurrent encrypted appends
            enc_procs = [
                ctx.Process(target=_mp_append_worker, args=(str(enc_log), wid, 8, key_b64))
                for wid in range(3)
            ]
            for p in enc_procs:
                p.start()
            for p in enc_procs:
                p.join(timeout=20)
                self.assertEqual(p.exitcode, 0)

            with mock.patch.dict(os.environ, {"AEGIS_ENCRYPT_AT_REST": "1", "AEGIS_DATA_ENCRYPTION_KEY": key_b64}, clear=False):
                recs = read_jsonl_records(enc_log)
                self.assertEqual(len(recs), 24)

            # Lock release after exception
            err_log = root / "err.jsonl"
            with mock.patch.dict(os.environ, {"AEGIS_ENCRYPT_AT_REST": "0"}, clear=False):
                with mock.patch("storage.encrypted_records.json.dumps", side_effect=RuntimeError("boom")):
                    with self.assertRaises(RuntimeError):
                        append_jsonl_record(err_log, {"operation_id": "op-fail"})
                append_jsonl_record(err_log, {"operation_id": "op-after-err"})
                self.assertEqual(read_jsonl_records(err_log)[0]["operation_id"], "op-after-err")
        finally:
            tmp.cleanup()

    def test_fix3_trueforge_polling_bounded_transient_retries(self):
        metrics = OperationalMetrics()
        adapter = TrueForgeAdapter(timeout_s=10.0, metrics=metrics)

        def _make_transient_err():
            err = TrueForgeAdapterError("TrueForge request failed on GET /turns: transient")
            err.__cause__ = urllib.error.URLError("transient reset")
            return err

        def _make_http_err(code: int, body: str = "err"):
            err = TrueForgeAdapterError(f"TrueForge HTTP {code}: {body}")
            err.__cause__ = urllib.error.HTTPError("http://127.0.0.1:8790", code, body, {}, None)  # type: ignore[arg-type]
            return err

        # 1. One transient failure followed by success
        side_1 = [_make_transient_err(), {"data": {"state": {"status": "paused"}}}]
        with mock.patch("gateway.services.trueforge_adapter.time.sleep"), \
             mock.patch.object(adapter, "_request", side_effect=side_1) as m_req:
            self.assertEqual(adapter._poll_turn_until_settled("s1", "t1"), "paused")
            self.assertEqual(m_req.call_count, 2)

        # 2. Three transient failures followed by success
        side_3 = [_make_transient_err(), _make_transient_err(), _make_transient_err(), {"data": {"state": {"status": "done"}}}]
        with mock.patch("gateway.services.trueforge_adapter.time.sleep"), \
             mock.patch.object(adapter, "_request", side_effect=side_3) as m_req3:
            self.assertEqual(adapter._poll_turn_until_settled("s1", "t1"), "done")
            self.assertEqual(m_req3.call_count, 4)

        # 3. Retry exhaustion (4 transient failures -> raises)
        side_4 = [_make_transient_err(), _make_transient_err(), _make_transient_err(), _make_transient_err()]
        with mock.patch("gateway.services.trueforge_adapter.time.sleep"), \
             mock.patch.object(adapter, "_request", side_effect=side_4) as m_req4:
            with self.assertRaises(TrueForgeAdapterError):
                adapter._poll_turn_until_settled("s1", "t1")
            self.assertEqual(m_req4.call_count, 4)

        # 4. Permanent HTTP 400 error -> no retry (1 call)
        with mock.patch("gateway.services.trueforge_adapter.time.sleep"), \
             mock.patch.object(adapter, "_request", side_effect=_make_http_err(400, "bad request")) as m_400:
            with self.assertRaises(TrueForgeAdapterError):
                adapter._poll_turn_until_settled("s1", "t1")
            self.assertEqual(m_400.call_count, 1)

        # 5. Overall deadline expiration
        short_adapter = TrueForgeAdapter(timeout_s=0.05, metrics=metrics)
        with mock.patch.object(short_adapter, "_request", return_value={"data": {"state": {"status": "running"}}}):
            with self.assertRaises(TrueForgeAdapterError) as ctx_to:
                short_adapter._poll_turn_until_settled("s1", "t1")
            self.assertIn("Timed out", str(ctx_to.exception))

        # 6. Gemini 429 -> no retry + classified as rate_limited (not timeout)
        with mock.patch.object(adapter, "find_orchestrator_agent_id", return_value="ag-1"), \
             mock.patch.object(adapter, "_request", side_effect=[
                 {"data": {"id": "s-429"}},
                 {"data": {"id": "t-429"}},
                 _make_http_err(429, "RESOURCE_EXHAUSTED"),
             ]) as m_429, \
             mock.patch.object(adapter, "execute_approved_fix_via_mcp") as m_exec:
            with self.assertRaises(TrueForgeAdapterError):
                adapter.start_incident_turn({"incident_id": "IR-429"})
            self.assertEqual(m_429.call_count, 3)
            m_exec.assert_not_called()
            snap = metrics.snapshot()
            self.assertEqual(snap["counters"]["gemini_rate_limits_total"].get("google-gemini"), 1)
            self.assertEqual(snap["counters"]["trueforge_turns_total"].get("rate_limited"), 1)


if __name__ == "__main__":
    unittest.main()
