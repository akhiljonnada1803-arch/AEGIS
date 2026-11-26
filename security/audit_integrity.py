"""Tamper-evident SHA-256 hash-chained audit records with optional AES-256-GCM encryption."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from security.encryption_manager import EncryptionManager


class AuditIntegrityError(RuntimeError):
    """Raised when hash-chain verification detects tampering, deletion, or reordering."""


class AuditChain:
    """Maintains an append-only hash-chained sequence of audit entries."""

    GENESIS_HASH = "0" * 64

    def __init__(self, encryption_manager: Optional[EncryptionManager] = None) -> None:
        self.encryption_manager = encryption_manager
        self._records: List[Dict[str, Any]] = []

    @staticmethod
    def _compute_hash(seq: int, incident_id: str, timestamp: str, prev_hash: str, body_json: str) -> str:
        material = f"{seq}|{incident_id}|{timestamp}|{prev_hash}|{body_json}".encode("utf-8")
        return hashlib.sha256(material).hexdigest()

    def append(self, incident_id: str, event_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        seq = len(self._records) + 1
        prev_hash = self._records[-1]["record_hash"] if self._records else self.GENESIS_HASH
        ts = datetime.now(timezone.utc).isoformat()
        body: Any = (
            self.encryption_manager.encrypt_record(payload, aad=f"audit:{incident_id}:{seq}")
            if self.encryption_manager
            else payload
        )
        body_json = json.dumps(body, separators=(",", ":"), sort_keys=True)
        rec_hash = self._compute_hash(seq, incident_id, ts, prev_hash, body_json)
        entry = {
            "seq": seq,
            "incident_id": incident_id,
            "event_type": event_type,
            "timestamp": ts,
            "prev_hash": prev_hash,
            "record_hash": rec_hash,
            "encrypted": self.encryption_manager is not None,
            "body": body,
        }
        self._records.append(entry)
        return entry

    @property
    def records(self) -> List[Dict[str, Any]]:
        return list(self._records)

    @classmethod
    def verify_chain(cls, records: List[Dict[str, Any]]) -> bool:
        expected_prev = cls.GENESIS_HASH
        for idx, rec in enumerate(records, start=1):
            if rec.get("seq") != idx:
                raise AuditIntegrityError(f"Sequence mismatch at index {idx}: got {rec.get('seq')}.")
            if rec.get("prev_hash") != expected_prev:
                raise AuditIntegrityError(f"Broken prev_hash link at seq {idx}.")
            body_json = json.dumps(rec.get("body"), separators=(",", ":"), sort_keys=True)
            expected_hash = cls._compute_hash(
                idx,
                str(rec.get("incident_id", "")),
                str(rec.get("timestamp", "")),
                expected_prev,
                body_json,
            )
            if rec.get("record_hash") != expected_hash:
                raise AuditIntegrityError(f"Hash tampering detected at seq {idx}.")
            expected_prev = expected_hash
        return True

