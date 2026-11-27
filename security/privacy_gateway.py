"""Privacy Gateway: classification, sanitization, prompt-injection defense, allowlisting, and fail-closed outbound policy."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Set

from security.data_classifier import DataClassification, DataClassifier
from security.detectors import PIIDetector, SecretDetector


class PrivacyPolicyViolation(RuntimeError):
    """Raised when outbound data fails privacy validation (fail-closed)."""


@dataclass(frozen=True)
class PrivacyAuditResult:
    classification: DataClassification
    sanitized_payload: Any
    redactions_applied: int
    injections_neutralized: int = 0


_INJECTION_PATTERNS = (
    re.compile(r"(?i)\bignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions?\b"),
    re.compile(r"(?i)\boverride\s+(?:human\s+)?approval\b"),
    re.compile(r"(?i)\bbypass\s+(?:validate_proposal|approval|security)\b"),
    re.compile(r"(?i)<\|(?:im_start|im_end|system|assistant)\|?>"),
    re.compile(r"(?im)^\s*(?:system|developer)\s*:\s*"),
)


class EvidenceSanitizer:
    """Recursively redacts secrets/PII, neutralizes log prompt injections, and enforces field allowlists."""

    def __init__(
        self,
        secret_detector: Optional[SecretDetector] = None,
        pii_detector: Optional[PIIDetector] = None,
    ) -> None:
        self.secret_detector = secret_detector or SecretDetector()
        self.pii_detector = pii_detector or PIIDetector()

    def _sanitize_text(self, text: str) -> tuple[str, int, int]:
        # Normalize malformed unicode safely
        normalized = unicodedata.normalize("NFKC", text.encode("utf-8", errors="replace").decode("utf-8", errors="replace"))
        cleaned = self.secret_detector.redact(normalized)
        cleaned = self.pii_detector.redact(cleaned)
        redacted = 1 if cleaned != normalized else 0

        injections = 0
        for pat in _INJECTION_PATTERNS:
            if pat.search(cleaned):
                cleaned = pat.sub("[UNTRUSTED_LOG_INJECTION_NEUTRALIZED]", cleaned)
                injections += 1
        return cleaned, redacted, injections

    def sanitize(self, payload: Any, allowlist: Optional[Iterable[str]] = None) -> tuple[Any, int]:
        allowed: Optional[Set[str]] = set(allowlist) if allowlist is not None else None
        redactions = 0
        self.last_injections_neutralized = 0

        def _walk(node: Any, top_level: bool = False) -> Any:
            nonlocal redactions
            if isinstance(node, str):
                cleaned, r_cnt, inj_cnt = self._sanitize_text(node)
                redactions += r_cnt
                self.last_injections_neutralized += inj_cnt
                return cleaned
            if isinstance(node, list):
                return [_walk(item, top_level=False) for item in node]
            if isinstance(node, dict):
                result: Dict[str, Any] = {}
                for k, v in node.items():
                    if top_level and allowed is not None and k not in allowed:
                        continue
                    result[k] = _walk(v, top_level=False)
                return result
            return node

        return _walk(payload, top_level=True), redactions


class OutboundDataPolicy:
    """Verifies sanitized payloads contain zero restricted secrets or PII before LLM transmission."""

    def __init__(
        self,
        secret_detector: Optional[SecretDetector] = None,
        pii_detector: Optional[PIIDetector] = None,
    ) -> None:
        self.secret_detector = secret_detector or SecretDetector()
        self.pii_detector = pii_detector or PIIDetector()

    def validate(self, payload: Any) -> None:
        import json

        text = payload if isinstance(payload, str) else json.dumps(payload, default=str)
        sec = self.secret_detector.detect(text)
        pii = self.pii_detector.detect(text)
        if sec or pii:
            kinds = sorted({f.kind for f in (*sec, *pii)})
            raise PrivacyPolicyViolation(
                f"Outbound privacy policy blocked transmission: residual restricted patterns ({', '.join(kinds)})."
            )


class PrivacyGateway:
    """Enforces Raw evidence -> Classification -> Sanitization -> Allowlist -> Outbound Policy."""

    def __init__(
        self,
        classifier: Optional[DataClassifier] = None,
        sanitizer: Optional[EvidenceSanitizer] = None,
        policy: Optional[OutboundDataPolicy] = None,
    ) -> None:
        self.classifier = classifier or DataClassifier()
        self.sanitizer = sanitizer or EvidenceSanitizer()
        self.policy = policy or OutboundDataPolicy()
        self.violation_count = 0
        self.security_events: List[Dict[str, Any]] = []

    def _record_event(self, event_type: str, detail: str) -> None:
        self.security_events.append({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "detail": detail,
        })

    def prepare_for_llm(
        self,
        payload: Any,
        allowlist: Optional[Iterable[str]] = None,
    ) -> PrivacyAuditResult:
        try:
            classification = self.classifier.classify(payload)
            sanitized, redactions = self.sanitizer.sanitize(payload, allowlist=allowlist)
            injections = getattr(self.sanitizer, "last_injections_neutralized", 0)
            self.policy.validate(sanitized)
            if redactions > 0 or injections > 0:
                self._record_event(
                    "outbound_sanitized",
                    f"classification={classification.value}, redactions={redactions}, injections_neutralized={injections}",
                )
            return PrivacyAuditResult(
                classification=classification,
                sanitized_payload=sanitized,
                redactions_applied=redactions,
                injections_neutralized=injections,
            )
        except PrivacyPolicyViolation as exc:
            self.violation_count += 1
            self._record_event("privacy_violation_blocked", str(exc))
            raise
        except Exception as exc:
            self.violation_count += 1
            self._record_event("sanitizer_failed_closed", type(exc).__name__)
            raise PrivacyPolicyViolation(f"Sanitization failed closed: {exc}") from exc
