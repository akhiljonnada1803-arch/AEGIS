"""AEGIS v2 Security & Privacy package."""

from security.audit_integrity import AuditChain, AuditIntegrityError
from security.data_classifier import DataClassification, DataClassifier
from security.detectors import PIIDetector, SecretDetector
from security.encryption_manager import EncryptionError, EncryptionManager
from security.key_manager import KeyManagementError, KeyManager
from security.privacy_gateway import (
    EvidenceSanitizer,
    OutboundDataPolicy,
    PrivacyGateway,
    PrivacyPolicyViolation,
)

__all__ = [
    "AuditChain",
    "AuditIntegrityError",
    "DataClassification",
    "DataClassifier",
    "EncryptionError",
    "EncryptionManager",
    "EvidenceSanitizer",
    "KeyManagementError",
    "KeyManager",
    "OutboundDataPolicy",
    "PIIDetector",
    "PrivacyGateway",
    "PrivacyPolicyViolation",
    "SecretDetector",
]

