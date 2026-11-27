import tempfile
import unittest
from pathlib import Path

from security.transport_policy import TransportSecurityError, validate_transport_config


class TestTransportSecurityPolicy(unittest.TestCase):
    def test_production_rejects_http_and_missing_tls_certs(self):
        with self.assertRaises(TransportSecurityError):
            validate_transport_config("http://127.0.0.1:8792/sse", env_mode="production")

        with self.assertRaises(TransportSecurityError):
            validate_transport_config(
                "https://aegis.internal:8443/sse",
                env_mode="production",
                tls_cert_path="/nonexistent/cert.pem",
                tls_key_path="/nonexistent/key.pem",
            )

    def test_production_accepts_https_with_existing_certs(self):
        with tempfile.TemporaryDirectory() as tmp:
            cert = Path(tmp) / "cert.pem"
            key = Path(tmp) / "key.pem"
            cert.write_text("cert", encoding="utf-8")
            key.write_text("key", encoding="utf-8")
            res = validate_transport_config(
                "https://aegis.internal:8443/sse",
                env_mode="production",
                tls_cert_path=str(cert),
                tls_key_path=str(key),
            )
            self.assertEqual(res, "tls_enforced")

    def test_development_allows_loopback_http_only(self):
        self.assertEqual(
            validate_transport_config("http://127.0.0.1:8088", env_mode="development"),
            "dev_loopback_http",
        )
        with self.assertRaises(TransportSecurityError):
            validate_transport_config("http://0.0.0.0:8088", env_mode="development")


if __name__ == "__main__":
    unittest.main()

