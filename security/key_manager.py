"""Key management with envelope encryption (KEK/DEK), key rotation, KMS interface, and key separation."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from datetime import datetime, timezone
from typing import Dict, List, Mapping, Optional, Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class KeyManagementError(RuntimeError):
    """Raised when encryption keys are missing, invalid, or violate key separation."""


class KMSUnavailableError(KeyManagementError):
    """Raised when a configured external KMS provider is unreachable or unavailable."""


class KMSProviderProtocol(Protocol):
    """Abstract KMS adapter interface for production key wrapping/unwrapping."""

    def wrap_dek(self, dek: bytes, key_id: str) -> str:
        ...

    def unwrap_dek(self, wrapped_b64: str, key_id: str) -> bytes:
        ...


class KeyManager:
    """Manages versioned AEGIS_DATA_ENCRYPTION_KEY (KEK), rotation keyring, and envelope DEKs."""

    def __init__(
        self,
        master_key: Optional[bytes] = None,
        key_id: str = "aegis-kek-v1",
        allow_ephemeral_dev_key: Optional[bool] = None,
        kms_provider: Optional[KMSProviderProtocol] = None,
    ) -> None:
        self.key_id = key_id
        self.kms_provider = kms_provider
        self._keyring: Dict[str, bytes] = {}
        self.key_access_log: List[Dict[str, str]] = []

        if kms_provider is not None:
            return

        if master_key is not None:
            self._keyring[key_id] = self._normalize_key(master_key)
        else:
            raw_env = os.environ.get("AEGIS_DATA_ENCRYPTION_KEY", "").strip()
            approval_secret = os.environ.get("APPROVAL_SIGNING_SECRET", "").strip()
            if raw_env:
                if approval_secret and hmac.compare_digest(raw_env, approval_secret):
                    raise KeyManagementError(
                        "Key separation violation: AEGIS_DATA_ENCRYPTION_KEY must not reuse APPROVAL_SIGNING_SECRET."
                    )
                self._keyring[key_id] = self._decode_env_key(raw_env)
            else:
                is_prod = (
                    os.environ.get("PRODUCTION_MODE", "").strip() == "1"
                    or os.environ.get("AEGIS_ENV", "").strip().lower() == "production"
                )
                dev_ok = (
                    allow_ephemeral_dev_key
                    if allow_ephemeral_dev_key is not None
                    else (not is_prod and os.environ.get("AEGIS_ALLOW_DEV_EPHEMERAL_KEY", "0") == "1")
                )
                if not dev_ok:
                    raise KeyManagementError(
                        "AEGIS_DATA_ENCRYPTION_KEY is not configured; refusing plaintext fallback or ephemeral dev key in production (fail-closed)."
                    )
                self._keyring[key_id] = AESGCM.generate_key(bit_length=256)

    def _audit(self, operation: str, key_id: str) -> None:
        self.key_access_log.append({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "operation": operation,
            "key_id": key_id,
        })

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

    def rotate_key(self, new_master_key: bytes, new_key_id: str) -> str:
        """Rotates active KEK to new_key_id while retaining previous keys for decryption."""
        if not new_key_id or new_key_id in self._keyring:
            raise KeyManagementError(f"Invalid or duplicate rotation key_id '{new_key_id}'.")
        self._keyring[new_key_id] = self._normalize_key(new_master_key)
        self.key_id = new_key_id
        self._audit("rotate_key", new_key_id)
        return new_key_id

    def generate_dek(self) -> bytes:
        self._audit("generate_dek", self.key_id)
        return AESGCM.generate_key(bit_length=256)

    def wrap_dek(self, dek: bytes) -> str:
        self._audit("wrap_dek", self.key_id)
        if self.kms_provider is not None:
            return self.kms_provider.wrap_dek(dek, self.key_id)
        kek = self._keyring.get(self.key_id)
        if kek is None:
            raise KeyManagementError(f"Active KEK '{self.key_id}' unavailable.")
        nonce = os.urandom(12)
        ct = AESGCM(kek).encrypt(nonce, dek, self.key_id.encode("utf-8"))
        return base64.b64encode(nonce + ct).decode("ascii")

    def unwrap_dek(self, wrapped_b64: str, key_id: Optional[str] = None) -> bytes:
        target_id = key_id or self.key_id
        self._audit("unwrap_dek", target_id)
        if self.kms_provider is not None:
            return self.kms_provider.unwrap_dek(wrapped_b64, target_id)
        kek = self._keyring.get(target_id)
        if kek is None:
            raise KeyManagementError(f"Unknown or unauthorized key_id '{target_id}'.")
        try:
            blob = base64.b64decode(wrapped_b64)
            nonce, ct = blob[:12], blob[12:]
            return AESGCM(kek).decrypt(nonce, ct, target_id.encode("utf-8"))
        except Exception as exc:
            raise KeyManagementError(f"Failed to unwrap DEK for '{target_id}': {exc}") from exc


def validate_production_encryption_preflight(env: Optional[Mapping[str, str]] = None) -> None:
    """Fail-closed startup preflight for production or explicit encryption-at-rest mode.

    Requires AEGIS_DATA_ENCRYPTION_KEY to be a valid 32-byte base64-encoded key,
    rejects placeholders and key reuse with APPROVAL_SIGNING_SECRET, and never
    logs or exposes key material.
    """
    e = os.environ if env is None else env
    is_prod = (
        str(e.get("PRODUCTION_MODE", "")).strip() == "1"
        or str(e.get("AEGIS_ENV", "")).strip().lower() == "production"
    )
    enc_on = str(e.get("AEGIS_ENCRYPT_AT_REST", "")).strip() == "1"
    if not (is_prod or enc_on):
        return

    raw = str(e.get("AEGIS_DATA_ENCRYPTION_KEY", "")).strip()
    if not raw or raw.startswith("replace_with_") or raw.startswith("your_") or raw.endswith("_here"):
        raise KeyManagementError(
            "AEGIS_DATA_ENCRYPTION_KEY is missing or set to a placeholder; refusing startup in production/encrypted mode."
        )
    try:
        decoded = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except Exception as exc:
        raise KeyManagementError(
            "AEGIS_DATA_ENCRYPTION_KEY is not valid base64; refusing startup in production/encrypted mode."
        ) from exc
    if len(decoded) != 32:
        raise KeyManagementError(
            f"AEGIS_DATA_ENCRYPTION_KEY must decode to 32 bytes (256-bit AES key), got {len(decoded)} bytes."
        )

    signing = str(e.get("APPROVAL_SIGNING_SECRET", "")).strip()
    if signing and hmac.compare_digest(raw.encode("utf-8"), signing.encode("utf-8")):
        raise KeyManagementError("AEGIS_DATA_ENCRYPTION_KEY must not match APPROVAL_SIGNING_SECRET.")
