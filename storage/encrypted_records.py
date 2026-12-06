"""Encrypted JSON/JSONL persistence helpers and legacy migration for AEGIS v2."""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from security.encryption_manager import EncryptionError, EncryptionManager
from security.key_manager import KeyManager

_THREAD_APPEND_LOCK = threading.Lock()


@contextmanager
def _cross_process_jsonl_lock(target: Path, timeout_s: float = 10.0) -> Iterator[None]:
    """Acquire an intra-process thread lock and an OS advisory/range lock on a sidecar .lock file."""
    lock_path = Path(f"{target}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _THREAD_APPEND_LOCK:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        locked = False
        try:
            deadline = time.monotonic() + timeout_s
            while True:
                try:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for JSONL append lock on {target.name}")
                    time.sleep(0.01)
            yield
        finally:
            if locked:
                try:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(fd)


def encryption_at_rest_enabled() -> bool:
    """Return True when AEGIS_ENCRYPT_AT_REST=1, or in production when AEGIS_DATA_ENCRYPTION_KEY is set."""
    raw = os.environ.get("AEGIS_ENCRYPT_AT_REST", "").strip()
    if raw == "1":
        return True
    if raw == "0":
        return False
    is_prod = (
        os.environ.get("PRODUCTION_MODE", "").strip() == "1"
        or os.environ.get("AEGIS_ENV", "").strip().lower() == "production"
    )
    return is_prod and bool(os.environ.get("AEGIS_DATA_ENCRYPTION_KEY", "").strip())


def is_encrypted_envelope(obj: Any) -> bool:
    return (
        isinstance(obj, dict)
        and obj.get("alg") == "AES-256-GCM"
        and "ciphertext" in obj
        and "nonce" in obj
        and "wrapped_dek" in obj
    )


class EncryptedRecordStore:
    """Reads, verifies, and writes AES-256-GCM encrypted JSONL records."""

    def __init__(self, path: Path | str, encryption_manager: EncryptionManager) -> None:
        self.path = Path(path)
        self.encryption_manager = encryption_manager

    def append(self, payload: Dict[str, Any], aad: str = "aegis-jsonl") -> Dict[str, Any]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _cross_process_jsonl_lock(self.path):
            envelope = self.encryption_manager.encrypt_record(payload, aad=aad)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(envelope, separators=(",", ":")) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        return envelope

    def write_record(self, record: Dict[str, Any], aad: str = "aegis-jsonl") -> Dict[str, Any]:
        return self.append(record, aad=aad)

    def read_all(self) -> List[Any]:
        if not self.path.exists():
            return []
        out: List[Any] = []
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                raw = line.strip()
                if not raw:
                    continue
                envelope = json.loads(raw)
                out.append(self.encryption_manager.decrypt_record(envelope))
        return out

    def read_records(self) -> List[Any]:
        return self.read_all()

    def verify_record(self, record: bytes | str | Dict[str, Any]) -> bool:
        try:
            envelope = (
                record
                if isinstance(record, dict)
                else json.loads(record.decode("utf-8") if isinstance(record, bytes) else record)
            )
            if not is_encrypted_envelope(envelope):
                return False
            self.encryption_manager.decrypt_record(envelope)
            return True
        except Exception:
            return False


def append_jsonl_record(path: Path | str, record: Dict[str, Any], aad: str = "aegis-jsonl") -> None:
    """Appends a record to JSONL, using AES-256-GCM when AEGIS_ENCRYPT_AT_REST=1 (fail-closed)."""
    target = Path(path)
    if encryption_at_rest_enabled():
        em = EncryptionManager(KeyManager())
        EncryptedRecordStore(target, em).append(record, aad=aad)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with _cross_process_jsonl_lock(target):
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
            fh.flush()
            os.fsync(fh.fileno())


def read_jsonl_records(path: Path | str) -> List[Dict[str, Any]]:
    """Reads JSONL records, transparently decrypting AES-256-GCM envelopes (fail-closed on bad/missing key)."""
    target = Path(path)
    if not target.exists():
        return []
    em: Optional[EncryptionManager] = None
    strict = os.environ.get("AEGIS_STRICT_ENCRYPTED_READ", "0").strip() == "1"
    records: List[Dict[str, Any]] = []
    with target.open("r", encoding="utf-8") as fh:
        for line in fh:
            raw = line.strip()
            if not raw:
                continue
            obj = json.loads(raw)
            if is_encrypted_envelope(obj):
                if em is None:
                    em = EncryptionManager(KeyManager())
                dec = em.decrypt_record(obj)
                if isinstance(dec, dict):
                    records.append(dec)
            elif strict:
                raise EncryptionError(f"Plaintext record rejected in strict encrypted mode: {target}")
            elif isinstance(obj, dict):
                records.append(obj)
    return records


def migrate_plaintext_jsonl(
    source_path: Path | str,
    encryption_manager: EncryptionManager,
    backup_path: Optional[Path | str] = None,
    aad: str = "aegis-jsonl",
) -> Dict[str, Any]:
    """Non-destructive, idempotent migration of plaintext JSONL to AES-256-GCM envelopes."""
    src = Path(source_path)
    if not src.exists():
        return {"migrated": 0, "skipped_encrypted": 0, "already_encrypted": True}

    originals: List[Dict[str, Any]] = []
    skipped = 0
    to_encrypt = 0

    with src.open("r", encoding="utf-8") as fh:
        for line in fh:
            raw = line.strip()
            if not raw:
                continue
            obj = json.loads(raw)
            if is_encrypted_envelope(obj):
                originals.append(encryption_manager.decrypt_record(obj))
                skipped += 1
            else:
                originals.append(obj)
                to_encrypt += 1

    if to_encrypt == 0:
        return {"migrated": 0, "skipped_encrypted": skipped, "already_encrypted": True}

    bak = Path(backup_path) if backup_path else src.with_suffix(src.suffix + ".bak")
    bak.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, bak)

    tmp = src.with_suffix(src.suffix + ".enc.tmp")
    if tmp.exists():
        tmp.unlink()
    store = EncryptedRecordStore(tmp, encryption_manager)
    for rec in originals:
        store.append(rec, aad=aad)

    # Verify decrypted round-trip before replacing original
    verified = store.read_all()
    if verified != originals:
        tmp.unlink(missing_ok=True)
        raise EncryptionError("Migration verification failed: decrypted records do not match original records.")

    os.replace(tmp, src)
    return {
        "migrated": to_encrypt,
        "skipped_encrypted": skipped,
        "already_encrypted": False,
        "backup_path": str(bak),
    }
