import base64
import multiprocessing
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from agents.approval_bridge import fetch_and_bridge_trueforge_approval
from cost_intelligence import (
    BudgetConfig,
    BudgetController,
    BudgetExhaustedError,
    CostTracker,
)
from gateway.app import create_app
from security import EncryptionError, EncryptionManager, KeyManagementError, KeyManager
from security.transport_policy import TransportSecurityError
from storage.encrypted_records import EncryptedRecordStore, append_jsonl_record


def _mp_shared_budget_worker(db_path: str, q: multiprocessing.Queue) -> None:
    tracker = CostTracker()
    budget = BudgetController(
        BudgetConfig(per_incident_usd=0.05, monthly_usd=10.0, max_llm_calls=4),
        db_path=db_path,
    )
    try:
        res_id = budget.reserve("IR-MP-1", estimated_cost_usd=0.03, tracker=tracker)
        q.put(("ok", res_id))
    except BudgetExhaustedError as exc:
        q.put(("blocked", str(exc)))


class TestSlice4AdversarialReview(unittest.TestCase):
    def test_production_gateway_and_bridge_reject_insecure_http(self):
        test_kek = base64.urlsafe_b64encode(b"slice4-prod-test-kek-32-bytes-01").decode("ascii")
        with tempfile.TemporaryDirectory() as tmp:
            prod_env = {
                "AEGIS_ENV": "production",
                "PRODUCTION_MODE": "1",
                "AEGIS_DATA_ENCRYPTION_KEY": test_kek,
                "APPROVAL_SIGNING_SECRET": "slice4-prod-approval-secret-2026",
                "AEGIS_PUBLIC_URL": "http://127.0.0.1:8088",
                "GATEWAY_DB_PATH": str(Path(tmp) / "gw_http.db"),
                "APPLIED_FIXES_PATH": str(Path(tmp) / "fixes_http.jsonl"),
                "VALIDATIONS_PATH": str(Path(tmp) / "vals_http.jsonl"),
            }
            with patch.dict(os.environ, prod_env, clear=False):
                with self.assertRaises(TransportSecurityError):
                    create_app()

        with patch.dict(os.environ, {"AEGIS_ENV": "production"}, clear=False):
            with self.assertRaises(TransportSecurityError):
                fetch_and_bridge_trueforge_approval(
                    base_url="http://127.0.0.1:8790",
                    session_id="s1",
                    turn_id="t1",
                    expected_incident_id="IR-1",
                    expected_proposal_id="P-1",
                    expected_action="rollback_deploy",
                    expected_target="checkout-api",
                )

        with tempfile.TemporaryDirectory() as tmp:
            cert = Path(tmp) / "cert.pem"
            key = Path(tmp) / "key.pem"
            cert.write_text("cert", encoding="utf-8")
            key.write_text("key", encoding="utf-8")
            with patch.dict(
                os.environ,
                {
                    "AEGIS_ENV": "production",
                    "PRODUCTION_MODE": "1",
                    "AEGIS_DATA_ENCRYPTION_KEY": test_kek,
                    "APPROVAL_SIGNING_SECRET": "slice4-prod-approval-secret-2026",
                    "AEGIS_PUBLIC_URL": "https://aegis.internal:8443",
                    "AEGIS_TLS_CERT_PATH": str(cert),
                    "AEGIS_TLS_KEY_PATH": str(key),
                    "AEGIS_OPERATOR_USERNAME": "slice4-operator",
                    "AEGIS_OPERATOR_PASSWORD": "a-unique-slice4-test-password-2026",
                    "AEGIS_AUTH_DB_PATH": str(Path(tmp) / "auth.sqlite3"),
                    "GATEWAY_DB_PATH": str(Path(tmp) / "gw_https.db"),
                    "APPLIED_FIXES_PATH": str(Path(tmp) / "fixes_https.jsonl"),
                    "VALIDATIONS_PATH": str(Path(tmp) / "vals_https.jsonl"),
                },
                clear=False,
            ):
                app = create_app()
                client = TestClient(app, base_url="https://testserver")
                login = client.post("/api/auth/login", json={
                    "username": "slice4-operator",
                    "password": "a-unique-slice4-test-password-2026",
                })
                self.assertEqual(login.status_code, 200)
                res = client.get("/api/security/status")
                self.assertEqual(res.status_code, 200)
                self.assertTrue(res.json()["tls_enforced"])

    def test_production_gateway_missing_encryption_key_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "AEGIS_ENV": "production",
                "AEGIS_PUBLIC_URL": "https://aegis.internal:8443",
                "GATEWAY_DB_PATH": str(Path(tmp) / "gw_nokey.db"),
            }
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("AEGIS_DATA_ENCRYPTION_KEY", None)
                with self.assertRaises(KeyManagementError):
                    create_app()

    def test_multiprocess_shared_budget_store_prevents_overspend(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "shared.budget.db")
            ctx = multiprocessing.get_context("spawn")
            q = ctx.Queue()
            p1 = ctx.Process(target=_mp_shared_budget_worker, args=(db_path, q))
            p2 = ctx.Process(target=_mp_shared_budget_worker, args=(db_path, q))
            p1.start()
            p2.start()
            p1.join(timeout=10)
            p2.join(timeout=10)

            results = sorted([q.get(timeout=2)[0], q.get(timeout=2)[0]])
            # Exactly one process reserves $0.03; the second is blocked ($0.06 > $0.05)
            self.assertEqual(results, ["blocked", "ok"])

    def test_reservation_ttl_expires_after_crash_or_failure(self):
        tracker = CostTracker()
        budget = BudgetController(BudgetConfig(per_incident_usd=0.05, monthly_usd=10.0, max_llm_calls=4))

        budget.reserve("IR-FAIL", estimated_cost_usd=0.03, tracker=tracker, ttl_seconds=0.05)
        with self.assertRaises(BudgetExhaustedError):
            budget.reserve("IR-FAIL", estimated_cost_usd=0.03, tracker=tracker, ttl_seconds=30.0)

        time.sleep(0.08)
        res_id2 = budget.reserve("IR-FAIL", estimated_cost_usd=0.03, tracker=tracker, ttl_seconds=30.0)
        self.assertTrue(res_id2)

    def test_plaintext_vs_encrypted_persistence_bytes_and_wrong_key_rejection(self):
        key1 = base64.urlsafe_b64encode(b"X" * 32).decode("ascii")
        with tempfile.TemporaryDirectory() as tmp:
            plain_path = Path(tmp) / "plain.jsonl"
            enc_path = Path(tmp) / "enc.jsonl"

            with patch.dict(os.environ, {"AEGIS_ENCRYPT_AT_REST": "0"}, clear=False):
                append_jsonl_record(plain_path, {"action": "rollback_deploy", "target": "checkout-api"})
            self.assertIn("rollback_deploy", plain_path.read_text(encoding="utf-8"))

            with patch.dict(
                os.environ,
                {"AEGIS_ENCRYPT_AT_REST": "1", "AEGIS_DATA_ENCRYPTION_KEY": key1},
                clear=False,
            ):
                append_jsonl_record(enc_path, {"action": "rollback_deploy", "target": "checkout-api"})
            raw_enc = enc_path.read_text(encoding="utf-8")
            self.assertNotIn("rollback_deploy", raw_enc)
            self.assertIn("AES-256-GCM", raw_enc)

            wrong_store = EncryptedRecordStore(enc_path, EncryptionManager(KeyManager(master_key=b"Y" * 32)))
            with self.assertRaises(EncryptionError):
                wrong_store.read_records()

    def test_dashboard_endpoints_leak_no_secrets_and_trigger_no_agents(self):
        with patch.dict(
            os.environ,
            {
                "AEGIS_DATA_ENCRYPTION_KEY": "super-secret-enc-key-value",
                "APPROVAL_SIGNING_SECRET": "super-secret-approval-value",
                "AEGIS_OPERATOR_USERNAME": "slice4-dashboard-operator",
                "AEGIS_OPERATOR_PASSWORD": "a-unique-dashboard-test-password-2026",
                "AEGIS_AUTH_DB_PATH": str(Path(tempfile.gettempdir()) / f"slice4-auth-{os.getpid()}.sqlite3"),
                "GATEWAY_DB_PATH": str(Path(tempfile.gettempdir()) / f"slice4-gw-{os.getpid()}.db"),
                "AEGIS_ENV": "development",
            },
            clear=False,
        ):
            app = create_app()
            client = TestClient(app)
            login = client.post("/api/auth/login", json={
                "username": "slice4-dashboard-operator",
                "password": "a-unique-dashboard-test-password-2026",
            })
            self.assertEqual(login.status_code, 200)

            c_res = client.get("/api/cost/summary")
            s_res = client.get("/api/security/status")
            self.assertEqual(c_res.status_code, 200)
            self.assertEqual(s_res.status_code, 200)

            combined = c_res.text + s_res.text
            self.assertNotIn("super-secret-enc-key-value", combined)
            self.assertNotIn("super-secret-approval-value", combined)
            self.assertNotIn("approval_token", combined)
            self.assertEqual(len(app.state.controller.sessions), 0)


if __name__ == "__main__":
    unittest.main()
