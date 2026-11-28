import os
import tempfile
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from cost_intelligence import (
    BudgetConfig,
    BudgetController,
    CostTracker,
    ModelRouter,
    ReasoningTier,
)
from gateway.app import create_app
from security import (
    AuditChain,
    AuditIntegrityError,
    DataClassification,
    DataClassifier,
    EncryptionError,
    EncryptionManager,
    KeyManagementError,
    KeyManager,
    PrivacyGateway,
    PrivacyPolicyViolation,
)
from storage import EncryptedRecordStore


class TestPrivacyAndEncryption(unittest.TestCase):
    def test_privacy_gateway_sanitizes_and_allowlists(self):
        gw = PrivacyGateway()
        payload = {
            "service": "checkout-service",
            "log": "Failed connecting to postgres://admin:superpass@db:5432/prod with Bearer abcdef123456 and user alice@example.com",
            "internal_debug": "drop_me",
        }
        cls = DataClassifier().classify(payload)
        self.assertEqual(cls, DataClassification.RESTRICTED)

        res = gw.prepare_for_llm(payload, allowlist=["service", "log"])
        self.assertNotIn("internal_debug", res.sanitized_payload)
        self.assertNotIn("superpass", res.sanitized_payload["log"])
        self.assertNotIn("alice@example.com", res.sanitized_payload["log"])
        self.assertGreaterEqual(res.redactions_applied, 1)

    def test_outbound_policy_fails_closed_if_sanitizer_bypassed(self):
        class BrokenSanitizer:
            def sanitize(self, payload, allowlist=None):
                return payload, 0

        gw = PrivacyGateway(sanitizer=BrokenSanitizer())
        with self.assertRaises(PrivacyPolicyViolation):
            gw.prepare_for_llm({"api_key": "AIzaSyDummySecretKey123456789012345"})

    def test_key_separation_and_fail_closed_missing_key(self):
        with patch.dict(os.environ, {"AEGIS_DATA_ENCRYPTION_KEY": "", "AEGIS_ALLOW_DEV_EPHEMERAL_KEY": "0"}, clear=False):
            with self.assertRaises(KeyManagementError):
                KeyManager()

        with patch.dict(
            os.environ,
            {
                "AEGIS_DATA_ENCRYPTION_KEY": "same-secret-value",
                "APPROVAL_SIGNING_SECRET": "same-secret-value",
            },
            clear=False,
        ):
            with self.assertRaises(KeyManagementError):
                KeyManager()

    def test_aes_gcm_encrypted_store_and_wrong_key_rejected(self):
        km1 = KeyManager(master_key=b"1" * 32)
        km2 = KeyManager(master_key=b"2" * 32)
        em1 = EncryptionManager(km1)
        em2 = EncryptionManager(km2)

        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "records.jsonl"
            store1 = EncryptedRecordStore(store_path, em1)
            store1.append({"incident_id": "IR-900", "secret_free_summary": "pool exhausted"}, aad="test")

            raw = store_path.read_text(encoding="utf-8")
            self.assertNotIn("pool exhausted", raw)
            self.assertIn("AES-256-GCM", raw)

            decrypted = store1.read_all()
            self.assertEqual(decrypted[0]["incident_id"], "IR-900")

            store2 = EncryptedRecordStore(store_path, em2)
            with self.assertRaises(EncryptionError):
                store2.read_all()

    def test_audit_chain_detects_tampering(self):
        km = KeyManager(master_key=b"3" * 32)
        chain = AuditChain(EncryptionManager(km))
        chain.append("IR-1", "approval.granted", {"approver": "alice"})
        chain.append("IR-1", "fix.applied", {"action": "rollback"})
        self.assertTrue(AuditChain.verify_chain(chain.records))

        tampered = [dict(r) for r in chain.records]
        tampered[0]["incident_id"] = "IR-999"
        with self.assertRaises(AuditIntegrityError):
            AuditChain.verify_chain(tampered)


class TestCostIntelligenceAndRouting(unittest.TestCase):
    def test_deterministic_first_and_budget_escalation(self):
        tracker = CostTracker()
        budget = BudgetController(BudgetConfig(per_incident_usd=0.01, max_llm_calls=1))
        router = ModelRouter()

        # High confidence -> deterministic ($0.00)
        d0 = router.route("IR-10", 0.92, False, tracker, budget)
        self.assertEqual(d0.tier, ReasoningTier.DETERMINISTIC)
        self.assertEqual(d0.model, "deterministic/python")

        # Ambiguous -> Tier 1
        d1 = router.route("IR-10", 0.60, False, tracker, budget)
        self.assertEqual(d1.tier, ReasoningTier.TIER_1_LIGHTWEIGHT)

        # Record 1 LLM call -> next call hits max_llm_calls=1 and escalates safely
        tracker.record_usage({
            "incident_id": "IR-10",
            "provider": "google-gemini",
            "model": d1.model,
            "input_tokens": 1000,
            "output_tokens": 500,
            "tool_calls": 2,
            "duration_ms": 120.0,
        })
        d2 = router.route("IR-10", 0.30, True, tracker, budget)
        self.assertEqual(d2.tier, ReasoningTier.TIER_3_HUMAN_ESCALATION)


class TestGatewayV2Endpoints(unittest.TestCase):
    def test_cost_and_security_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            keys = ("AEGIS_OPERATOR_USERNAME", "AEGIS_OPERATOR_PASSWORD", "AEGIS_AUTH_DB_PATH", "AEGIS_ENV")
            old = {key: os.environ.get(key) for key in keys}
            os.environ["AEGIS_OPERATOR_USERNAME"] = "v2-test-operator"
            os.environ["AEGIS_OPERATOR_PASSWORD"] = "a-unique-v2-test-password-2026"
            os.environ["AEGIS_AUTH_DB_PATH"] = os.path.join(tmp, "auth.sqlite3")
            os.environ["AEGIS_ENV"] = "development"
            try:
                client = TestClient(create_app())
                login = client.post("/api/auth/login", json={
                    "username": "v2-test-operator",
                    "password": "a-unique-v2-test-password-2026",
                })
                self.assertEqual(login.status_code, 200)
                cost_res = client.get("/api/cost/summary")
                self.assertEqual(cost_res.status_code, 200)
                self.assertIn("total_cost_usd", cost_res.json())
                inc_cost = client.get("/api/cost/incidents/IR-001")
                self.assertEqual(inc_cost.status_code, 200)
                self.assertEqual(inc_cost.json()["incident_id"], "IR-001")
                sec_res = client.get("/api/security/status")
                self.assertEqual(sec_res.status_code, 200)
                self.assertEqual(sec_res.json()["encryption_algorithm"], "AES-256-GCM")
                self.assertEqual(sec_res.json()["privacy_gateway"], "active")
            finally:
                for key, value in old.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value


if __name__ == "__main__":
    unittest.main()

