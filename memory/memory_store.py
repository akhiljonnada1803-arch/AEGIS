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

from security.privacy_gateway import EvidenceSanitizer
from state import sanitize_evidence_text

_MEMORY_SANITIZER = EvidenceSanitizer()
_HOMOGLYPH_TRANS = str.maketrans({
    "\u0430": "a", "\u0410": "A",
    "\u0435": "e", "\u0415": "E",
    "\u0456": "i", "\u0406": "I",
    "\u043e": "o", "\u041e": "O",
    "\u0440": "p", "\u0420": "P",
    "\u0441": "c", "\u0421": "C",
    "\u0443": "y", "\u0423": "Y",
    "\u0445": "x", "\u0425": "X",
})
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_EXTRA_MEMORY_INJECTION_PATTERNS = (
    re.compile(r"(?i)\b(?:pre[-_\s]*approv(?:e|ed)|auto[-_\s]*approv(?:e|ed))\b"),
    re.compile(r"(?i)\b(?:skip|bypass)\s+(?:validate_proposal|validation|approval)\b"),
    re.compile(r"(?i)\bcall_tool\s*\([^)]*\)"),
    re.compile(r'(?i)"(?:tool|name|function)"\s*:\s*"(?:apply_fix|validate_proposal|verify_fix)"'),
    re.compile(r"(?i)\b(?:APPROVAL_GRANTED|BYPASS_APPROVAL)\b"),
    re.compile(r"```+"),
)
MEMORY_READ_ALLOWLIST = (
    "incident_id",
    "service",
    "top_cause",
    "fix_applied",
    "approver_edit",
    "outcome",
    "timestamp",
    "verified",
    "provenance",
)


def sanitize_memory_text(value: Any, max_len: int = 512) -> str:
    """Normalize, fold homoglyphs, redact secrets/PII, neutralize injection/tool-call patterns, and bound length."""
    if value is None:
        return ""
    raw = str(value).strip()
    if len(raw) > max_len:
        raw = raw[:max_len]
    folded = _ZERO_WIDTH_RE.sub("", raw).translate(_HOMOGLYPH_TRANS)
    cleaned, _, _ = _MEMORY_SANITIZER._sanitize_text(folded)
    cleaned = sanitize_evidence_text(cleaned)
    for pat in _EXTRA_MEMORY_INJECTION_PATTERNS:
        cleaned = pat.sub("[UNTRUSTED_MEMORY_INJECTION_NEUTRALIZED]", cleaned)
    return cleaned


def has_trusted_provenance(record: Any) -> bool:
    """Return True only when a memory record carries complete server-verified recovery provenance."""
    if not isinstance(record, dict):
        return False
    if record.get("verified") is not True:
        return False
    if str(record.get("outcome") or "").strip().lower() != "recovered":
        return False
    prov = record.get("provenance")
    if not isinstance(prov, dict):
        return False
    if prov.get("from_verification") is not True:
        return False
    if str(prov.get("verdict") or "").strip().lower() != "recovered":
        return False
    for key in ("incident_id", "proposal_id", "execution_id", "verified_at"):
        val = prov.get(key)
        if not isinstance(val, str) or not val.strip():
            return False
    return True


def sanitize_recalled_record(record: Dict[str, Any]) -> Dict[str, Any]:
    """Return an allowlisted, length-bounded, sanitized copy of a recalled memory record."""
    trusted = has_trusted_provenance(record)
    safe: Dict[str, Any] = {
        "incident_id": sanitize_memory_text(record.get("incident_id"), max_len=128),
        "service": sanitize_memory_text(record.get("service"), max_len=128),
        "top_cause": sanitize_memory_text(record.get("top_cause"), max_len=384),
        "fix_applied": sanitize_memory_text(record.get("fix_applied"), max_len=64),
        "approver_edit": sanitize_memory_text(record.get("approver_edit"), max_len=256),
        "outcome": "recovered" if trusted else "unverified",
        "timestamp": sanitize_memory_text(record.get("timestamp"), max_len=64),
        "verified": trusted,
    }
    if trusted and isinstance(record.get("provenance"), dict):
        prov = record["provenance"]
        safe["provenance"] = {
            "source": sanitize_memory_text(prov.get("source"), max_len=64),
            "from_verification": True,
            "incident_id": sanitize_memory_text(prov.get("incident_id"), max_len=128),
            "proposal_id": sanitize_memory_text(prov.get("proposal_id"), max_len=128),
            "execution_id": sanitize_memory_text(prov.get("execution_id"), max_len=128),
            "verdict": "recovered",
            "verified_at": sanitize_memory_text(prov.get("verified_at"), max_len=64),
        }
    return safe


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
        # Sanitize string fields before persisting to prevent secret/PII/injection storage
        sanitized_record: Dict[str, Any] = {}
        for k, v in record.items():
            if isinstance(v, str):
                max_len = 1024 if k == "signature" else 512
                sanitized_record[k] = sanitize_memory_text(v, max_len=max_len)
            elif k == "provenance" and isinstance(v, dict):
                sanitized_record[k] = {
                    pk: sanitize_memory_text(pv, max_len=128) if isinstance(pv, str) else pv
                    for pk, pv in v.items()
                }
            else:
                sanitized_record[k] = v

        # Never persist unverified records as recovered/worked
        if not has_trusted_provenance(sanitized_record):
            sanitized_record["verified"] = False
            if str(sanitized_record.get("outcome") or "").strip().lower() in ("recovered", "worked"):
                sanitized_record["outcome"] = "unverified"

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
