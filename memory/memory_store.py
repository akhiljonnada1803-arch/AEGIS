"""
memory_store.py — Lightweight similarity-based incident memory.

MemoryStore persists past incident records to a JSON file and provides
fuzzy recall via token-overlap similarity so the agent can say
"we've seen this before" and surface the previous resolution.
Guarantees deduplication by incident_id and maintains timestamps.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from state import sanitize_evidence_text


def _tokenize(text: str) -> set[str]:
    """Lower-case, strip punctuation, return a set of non-trivial tokens."""
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    stopwords = {"a", "an", "the", "in", "on", "at", "of", "to", "and", "or", "is", "was", "for"}
    return {t for t in tokens if len(t) > 1 and t not in stopwords}


def _overlap(a: set[str], b: set[str]) -> float:
    """Jaccard-like overlap: intersection / union."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class MemoryStore:
    """Persist and recall past incident records by signature similarity."""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is None:
            env_path = os.environ.get("MEMORY_STORE_PATH")
            if env_path:
                self.path = Path(env_path)
            else:
                self.path = Path(__file__).resolve().parent / "memory.json"
        else:
            self.path = Path(path)

    def find_similar(self, signature: str) -> Optional[Dict[str, Any]]:
        """Return the most similar past record if score >= 0.45 (45% threshold), else None."""
        records = self.load_all()
        if not records:
            return None

        query_tokens = _tokenize(signature)
        best_record: Optional[Dict[str, Any]] = None
        best_score: float = 0.0

        for record in records:
            record_sig = record.get("signature", "")
            sig_tokens = _tokenize(record_sig)
            score_sig = _overlap(query_tokens, sig_tokens)

            record_text = " ".join(str(v) for v in record.values() if isinstance(v, (str, int, float)))
            record_tokens = _tokenize(record_text)
            containment = len(query_tokens & record_tokens) / len(query_tokens) if query_tokens else 0.0

            # Weight signature overlap heavily so exact signature match dominates
            score = 0.70 * score_sig + 0.30 * containment
            if score > best_score:
                best_score = score
                best_record = record

        if best_score >= 0.45:
            return best_record
        return None

    def save(self, record: Dict[str, Any]) -> None:
        """
        Saves record to memory.
        Enforces deduplication: if record with matching incident_id exists, updates it.
        """
        records = self.load_all()
        # Sanitize string fields before persisting to prevent secret/PII storage
        sanitized_record: Dict[str, Any] = {}
        for k, v in record.items():
            sanitized_record[k] = sanitize_evidence_text(v) if isinstance(v, str) else v
        record = sanitized_record
        incident_id = record.get("incident_id")
        
        if "timestamp" not in record:
            record["timestamp"] = datetime.now(timezone.utc).isoformat()

        updated = False
        if incident_id:
            for idx, existing in enumerate(records):
                if existing.get("incident_id") == incident_id:
                    records[idx] = record
                    updated = True
                    break

        if not updated:
            records.append(record)

        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = self.path.with_name(f"{self.path.name}.tmp")
        tmp_file.write_text(json.dumps(records, indent=2), encoding="utf-8")
        tmp_file.replace(self.path)

    def load_all(self) -> List[Dict[str, Any]]:
        """Return all records from memory, or [] if empty/missing."""
        if not self.path.exists():
            return []
        raw = self.path.read_text(encoding="utf-8").strip()
        if not raw:
            return []
        try:
            data = json.loads(raw)
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []

    def clear(self) -> None:
        """Clears memory storage (useful for isolated tests)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = self.path.with_name(f"{self.path.name}.tmp")
        tmp_file.write_text("[]", encoding="utf-8")
        tmp_file.replace(self.path)
