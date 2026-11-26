"""Key management with envelope encryption (KEK/DEK) and strict key separation."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from typing import Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class KeyManagementError(RuntimeError):
    """Raised when encryption keys are missing, invalid, or violate key separation."""


class KeyManager:
    """Manages AEGIS_DATA_ENCRYPTION_KEY (KEK) and envelope DEK wrapping/unwrapping."""

    def __init__(
        self,
        master_key: Optional[bytes] = None,
        key_id: str = "aegis-kek-v1",
        allow_ephemeral_dev_key: Optional[bool] = None,
    ) -> None:
        self.key_id = key_id
        if master_key is not None:
            self._kek = self._normalize_key(master_key)
        else:
            raw_env = os.environ.get("AEGIS_DATA_ENCRYPTION_KEY", "").strip()
            approval_secret = os.environ.get("APPROVAL_SIGNING_SECRET", "").strip()
            if raw_env:
                if approval_secret and hmac.compare_digest(raw_env, approval_secret):
                    raise KeyManagementError(
                        "Key separation violation: AEGIS_DATA_ENCRYPTION_KEY must not reuse APPROVAL_SIGNING_SECRET."
                    )
                self._kek = self._decode_env_key(raw_env)
            else:
                dev_ok = (
                    allow_ephemeral_dev_key
                    if allow_ephemeral_dev_key is not None
                    else os.environ.get("AEGIS_ALLOW_DEV_EPHEMERAL_KEY", "0") == "1"
                )
                if not dev_ok:
                    raise KeyManagementError(
                        "AEGIS_DATA_ENCRYPTION_KEY is not configured; refusing plaintext fallback (fail-closed)."
                    )
                self._kek = AESGCM.generate_key(bit_length=256)

    @staticmethod
    def _normalize_key(key: bytes) -> bytes:
        if len(key) == 32:
            return key
        return hashlib.sha256(key).digest()

    @classmethod
    def _decode_env_key(cls, raw: str) -> bytes:
        try:
            decoded = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
            if len(decoded) == 32:
                return decoded
        except Exception:
            pass
        return hashlib.sha256(raw.encode("utf-8")).digest()

    def generate_dek(self) -> bytes:
        return AESGCM.generate_key(bit_length=256)

    def wrap_dek(self, dek: bytes) -> str:
        nonce = os.urandom(12)
        ct = AESGCM(self._kek).encrypt(nonce, dek, self.key_id.encode("utf-8"))
        return base64.b64encode(nonce + ct).decode("ascii")

    def unwrap_dek(self, wrapped_b64: str) -> bytes:
        try:
            blob = base64.b64decode(wrapped_b64)
            nonce, ct = blob[:12], blob[12:]
            return AESGCM(self._kek).decrypt(nonce, ct, self.key_id.encode("utf-8"))
        except Exception as exc:
            raise KeyManagementError(f"Failed to unwrap DEK: {exc}") from exc

