"""AES-256-GCM authenticated encryption at rest using envelope DEKs."""

from __future__ import annotations

import base64
import json
import os
from typing import Any, Dict

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from security.key_manager import KeyManagementError, KeyManager


class EncryptionError(RuntimeError):
    """Raised when encryption or authenticated decryption fails."""


class EncryptionManager:
    """Encrypts and decrypts structured payloads using AES-256-GCM envelope encryption."""

    def __init__(self, key_manager: KeyManager) -> None:
        self.key_manager = key_manager

    def encrypt_record(self, payload: Any, aad: str = "aegis-record") -> Dict[str, Any]:
        try:
            plaintext = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
            dek = self.key_manager.generate_dek()
            nonce = os.urandom(12)
            ct = AESGCM(dek).encrypt(nonce, plaintext, aad.encode("utf-8"))
            wrapped_dek = self.key_manager.wrap_dek(dek)
            return {
                "v": 2,
                "alg": "AES-256-GCM",
                "key_id": self.key_manager.key_id,
                "aad": aad,
                "wrapped_dek": wrapped_dek,
                "nonce": base64.b64encode(nonce).decode("ascii"),
                "ciphertext": base64.b64encode(ct).decode("ascii"),
            }
        except KeyManagementError:
            raise
        except Exception as exc:
            raise EncryptionError(f"Encryption failed closed: {exc}") from exc

    def decrypt_record(self, envelope: Dict[str, Any]) -> Any:
        try:
            if envelope.get("alg") != "AES-256-GCM":
                raise EncryptionError("Unsupported encryption algorithm.")
            rec_key_id = str(envelope.get("key_id") or self.key_manager.key_id)
            dek = self.key_manager.unwrap_dek(str(envelope["wrapped_dek"]), key_id=rec_key_id)
            nonce = base64.b64decode(str(envelope["nonce"]))
            ct = base64.b64decode(str(envelope["ciphertext"]))
            aad = str(envelope.get("aad", "aegis-record")).encode("utf-8")
            plaintext = AESGCM(dek).decrypt(nonce, ct, aad)
            return json.loads(plaintext.decode("utf-8"))
        except KeyManagementError as exc:
            raise EncryptionError(f"Unauthorized or invalid key: {exc}") from exc
        except EncryptionError:
            raise
        except Exception as exc:
            raise EncryptionError(f"Decryption or authentication failed: {exc}") from exc

