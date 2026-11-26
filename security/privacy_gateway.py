"""Privacy Gateway: classification, sanitization, allowlisting, and fail-closed outbound policy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional, Set

from security.data_classifier import DataClassification, DataClassifier
from security.detectors import PIIDetector, SecretDetector


class PrivacyPolicyViolation(RuntimeError):
    """Raised when outbound data fails privacy validation (fail-closed)."""


@dataclass(frozen=True)
class PrivacyAuditResult:
    classification: DataClassification
    sanitized_payload: Any
    redactions_applied: int


class EvidenceSanitizer:
    """Recursively redacts secrets and PII and enforces optional field allowlists."""

    def __init__(
        self,
        secret_detector: Optional[SecretDetector] = None,
        pii_detector: Optional[PIIDetector] = None,
    ) -> None:
        self.secret_detector = secret_detector or SecretDetector()
        self.pii_detector = pii_detector or PIIDetector()

    def sanitize(self, payload: Any, allowlist: Optional[Iterable[str]] = None) -> tuple[Any, int]:
        allowed: Optional[Set[str]] = set(allowlist) if allowlist is not None else None
        redactions = 0

        def _walk(node: Any, top_level: bool = False) -> Any:
            nonlocal redactions
            if isinstance(node, str):
                cleaned = self.secret_detector.redact(node)
                cleaned = self.pii_detector.redact(cleaned)
                if cleaned != node:
                    redactions += 1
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

    def prepare_for_llm(
        self,
        payload: Any,
        allowlist: Optional[Iterable[str]] = None,
    ) -> PrivacyAuditResult:
        try:
            classification = self.classifier.classify(payload)
            sanitized, redactions = self.sanitizer.sanitize(payload, allowlist=allowlist)
            self.policy.validate(sanitized)
            return PrivacyAuditResult(
                classification=classification,
                sanitized_payload=sanitized,
                redactions_applied=redactions,
            )
        except PrivacyPolicyViolation:
            self.violation_count += 1
            raise
        except Exception as exc:
            self.violation_count += 1
            raise PrivacyPolicyViolation(f"Sanitization failed closed: {exc}") from exc

