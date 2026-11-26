"""Encrypted JSON/JSONL persistence helpers for AEGIS v2."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from security.encryption_manager import EncryptionManager


class EncryptedRecordStore:
    """Reads and writes AES-256-GCM encrypted JSONL records."""

    def __init__(self, path: Path | str, encryption_manager: EncryptionManager) -> None:
        self.path = Path(path)
        self.encryption_manager = encryption_manager

    def append(self, payload: Dict[str, Any], aad: str = "aegis-jsonl") -> Dict[str, Any]:
        envelope = self.encryption_manager.encrypt_record(payload, aad=aad)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(envelope, separators=(",", ":")) + "\n")
        return envelope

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

