"""Secret and PII detectors for AEGIS outbound privacy enforcement."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Pattern, Tuple


@dataclass(frozen=True)
class DetectionFinding:
    kind: str
    category: str
    sample_redacted: str


class _RegexDetector:
    """Shared regex scanning helper for secret and PII detection."""

    PATTERNS: Tuple[Tuple[str, Pattern[str]], ...] = ()
    CATEGORY: str = "unknown"

    def detect(self, text: str) -> List[DetectionFinding]:
        if not text:
            return []
        findings: List[DetectionFinding] = []
        for kind, pattern in self.PATTERNS:
            for match in pattern.finditer(text):
                raw = match.group(0)
                preview = raw[:3] + "..." if len(raw) > 6 else "***"
                findings.append(
                    DetectionFinding(kind=kind, category=self.CATEGORY, sample_redacted=preview)
                )
        return findings

    def has_findings(self, text: str) -> bool:
        return any(pattern.search(text) for _, pattern in self.PATTERNS) if text else False

    def redact(self, text: str) -> str:
        if not text:
            return text
        out = text
        for kind, pattern in self.PATTERNS:
            out = pattern.sub(f"[REDACTED:{kind.upper()}]", out)
        return out


class SecretDetector(_RegexDetector):
    """Detects credentials, API keys, auth headers, private keys, and DB URIs."""

    CATEGORY = "secret"
    PATTERNS = (
        ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----")),
        ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b")),
        ("groq_api_key", re.compile(r"\bgsk_[A-Za-z0-9\-_]{16,}\b")),
        ("openai_key", re.compile(r"\bsk-[A-Za-z0-9\-_]{16,}\b")),
        ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
        ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
        ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*")),
        ("db_connection_string", re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^\s'\"`]+")),
        ("credential_assignment", re.compile(r"(?i)\b(password|passwd|pwd|api_key|apikey|secret|token|authorization)\s*[:=]\s*['\"]?[^\s'\",;]{4,}['\"]?")),
    )


class PIIDetector(_RegexDetector):
    """Detects unapproved personal identifiers (emails, SSNs, phone numbers)."""

    CATEGORY = "pii"
    PATTERNS = (
        ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
        ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
        ("phone", re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\d)")),
    )

