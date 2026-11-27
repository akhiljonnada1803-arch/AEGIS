import os
import unittest
from unittest.mock import patch

from security import EncryptionError, EncryptionManager, KeyManagementError, KeyManager
from security.key_manager import KMSUnavailableError


class TestKeyManagementRotationAndKMS(unittest.TestCase):
    def test_key_rotation_retains_decryption_of_old_records(self):
        km = KeyManager(master_key=b"1" * 32, key_id="aegis-kek-v1")
        em = EncryptionManager(km)

        env_v1 = em.encrypt_record({"incident_id": "IR-1", "data": "before-rotation"}, aad="test")
        self.assertEqual(env_v1["key_id"], "aegis-kek-v1")

        km.rotate_key(b"2" * 32, "aegis-kek-v2")
        env_v2 = em.encrypt_record({"incident_id": "IR-2", "data": "after-rotation"}, aad="test")
        self.assertEqual(env_v2["key_id"], "aegis-kek-v2")

        # Both old and new records decrypt cleanly
        self.assertEqual(em.decrypt_record(env_v1)["data"], "before-rotation")
        self.assertEqual(em.decrypt_record(env_v2)["data"], "after-rotation")

        # Key access audit log contains operations without raw key bytes
        ops = [e["operation"] for e in km.key_access_log]
        self.assertIn("rotate_key", ops)
        self.assertIn("wrap_dek", ops)
        self.assertIn("unwrap_dek", ops)

    def test_unauthorized_unknown_key_id_rejected(self):
        km1 = KeyManager(master_key=b"1" * 32, key_id="aegis-kek-v1")
        km2 = KeyManager(master_key=b"9" * 32, key_id="aegis-kek-other")
        em1 = EncryptionManager(km1)
        em2 = EncryptionManager(km2)

        env = em1.encrypt_record({"secret": "val"})
        with self.assertRaises(EncryptionError):
            em2.decrypt_record(env)

    def test_kms_outage_fails_closed(self):
        class OutageKMS:
            def wrap_dek(self, dek: bytes, key_id: str) -> str:
                raise KMSUnavailableError("KMS unreachable")

            def unwrap_dek(self, wrapped_b64: str, key_id: str) -> bytes:
                raise KMSUnavailableError("KMS unreachable")

        km = KeyManager(kms_provider=OutageKMS(), key_id="kms-prod-v1")
        em = EncryptionManager(km)
        with self.assertRaises(KMSUnavailableError):
            em.encrypt_record({"incident_id": "IR-99"})

    def test_key_separation_enforced(self):
        with patch.dict(
            os.environ,
            {
                "AEGIS_DATA_ENCRYPTION_KEY": "shared-secret",
                "APPROVAL_SIGNING_SECRET": "shared-secret",
            },
            clear=False,
        ):
            with self.assertRaises(KeyManagementError):
                KeyManager()


if __name__ == "__main__":
    unittest.main()

