"""Data classification for AEGIS v2 (Public, Internal, Confidential, Restricted)."""

from __future__ import annotations

import json
from enum import Enum
from typing import Any

from security.detectors import PIIDetector, SecretDetector


class DataClassification(str, Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


class DataClassifier:
    """Classifies operational payloads into the four AEGIS security tiers."""

    def __init__(
        self,
        secret_detector: SecretDetector | None = None,
        pii_detector: PIIDetector | None = None,
    ) -> None:
        self.secret_detector = secret_detector or SecretDetector()
        self.pii_detector = pii_detector or PIIDetector()

    def classify(self, payload: Any) -> DataClassification:
        text = payload if isinstance(payload, str) else json.dumps(payload, default=str)
        if self.secret_detector.has_findings(text) or self.pii_detector.has_findings(text):
            return DataClassification.RESTRICTED

        lowered = text.lower()
        if any(tok in lowered for tok in ("traceback", "exception", "error", "stack", "log", "latency", "db_pool")):
            return DataClassification.CONFIDENTIAL
        if any(tok in lowered for tok in ("service", "metric", "deploy", "incident_id", "proposal_id")):
            return DataClassification.INTERNAL
        return DataClassification.PUBLIC

