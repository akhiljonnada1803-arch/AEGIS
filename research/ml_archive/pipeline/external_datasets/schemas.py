"""Pydantic v2 data contracts for external log datasets and task-specific projections."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field

from ml.schema import DatasetOrigin, LabelTier, VerificationStatus


class MLTask(str, Enum):
    LOG_INTELLIGENCE = "log_intelligence"
    ANOMALY_DETECTION = "anomaly_detection"
    AEGIS_ROOT_CAUSE = "aegis_root_cause"
    REMEDIATION_INTELLIGENCE = "remediation_intelligence"


class LicenseStatus(str, Enum):
    VERIFIED_OPEN = "verified_open"
    LICENSE_REVIEW_REQUIRED = "license_review_required"
    RESTRICTED = "restricted"


class IngestionStatus(str, Enum):
    NOT_INGESTED = "not_ingested"
    AWAITING_DOWNLOAD = "awaiting_download"
    AWAITING_LICENSE_REVIEW = "awaiting_license_review"
    INGESTED_PARTIAL = "ingested_partial"
    INGESTED_VERIFIED = "ingested_verified"


class ReadinessStatus(str, Enum):
    READY_FOR_LOG_CLASSIFICATION = "READY_FOR_LOG_CLASSIFICATION"
    READY_FOR_ANOMALY_RESEARCH = "READY_FOR_ANOMALY_RESEARCH"
    READY_FOR_AEGIS_ROOT_CAUSE_TRAINING = "READY_FOR_AEGIS_ROOT_CAUSE_TRAINING"
    REQUIRES_CLEANING = "REQUIRES_CLEANING"
    REQUIRES_LABEL_REVIEW = "REQUIRES_LABEL_REVIEW"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    LICENSE_REVIEW_REQUIRED = "LICENSE_REVIEW_REQUIRED"
    NOT_SUITABLE = "NOT_SUITABLE"


class ExternalDatasetEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    dataset_name: str
    repository_url: str
    publication_info: str
    license_name: str
    license_status: LicenseStatus
    usage_restrictions: str
    original_files: List[str]
    original_format: str
    original_labels: List[str]
    label_semantics: str
    expected_size_description: str
    source_checksum: Optional[str] = None
    ingestion_status: IngestionStatus
    known_limitations: List[str]
    download_instructions: str


class ExternalLogRecord(BaseModel):
    """Canonical record for public external log datasets with strict provenance and unmapped-label guards."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    dataset_origin: DatasetOrigin = DatasetOrigin.EXTERNAL_PUBLIC
    source_dataset: str
    source_record_id: str
    source_checksum: str
    original_label: Optional[str] = None
    original_label_semantics: str
    mapped_label: Optional[str] = None
    mapping_rationale: str
    label_tier: LabelTier
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    transformation_version: str = "ext-v1.0"
    provenance: Dict[str, Any] = Field(default_factory=dict)

    # Normalized model-safe features (allowlisted per MLTask)
    normalized_timestamp: Optional[datetime] = None
    severity: Optional[str] = None
    component: Optional[str] = None
    event_category: Optional[str] = None
    masked_message: str
    masked_template: str
    sequence_length: int = Field(default=1, ge=1)
    anomaly_indicator: Optional[bool] = None
    split_group: str

    def to_task_view(self, task: MLTask) -> Dict[str, Any]:
        """Strict task-separated allowlist projection."""
        if task == MLTask.LOG_INTELLIGENCE:
            return {
                "task": task.value,
                "source_dataset": self.source_dataset,
                "split_group": self.split_group,
                "severity": self.severity,
                "component": self.component,
                "masked_message": self.masked_message,
                "masked_template": self.masked_template,
                "target_label": self.mapped_label or self.original_label or "unlabeled",
                "label_tier": self.label_tier.value,
            }
        if task == MLTask.ANOMALY_DETECTION:
            if self.original_label is None and self.anomaly_indicator is None:
                raise ValueError(
                    f"Dataset '{self.source_dataset}' has no verified anomaly labels for {task.value}"
                )
            return {
                "task": task.value,
                "source_dataset": self.source_dataset,
                "split_group": self.split_group,
                "severity": self.severity,
                "masked_message": self.masked_message,
                "masked_template": self.masked_template,
                "sequence_length": self.sequence_length,
                "anomaly_indicator": self.anomaly_indicator,
                "original_label": self.original_label,
                "label_tier": self.label_tier.value,
            }
        if task in (MLTask.AEGIS_ROOT_CAUSE, MLTask.REMEDIATION_INTELLIGENCE):
            if self.mapped_label is None:
                raise ValueError(
                    f"Record {self.source_record_id} from '{self.source_dataset}' has no supported "
                    f"mapping for {task.value}: {self.mapping_rationale}"
                )
            return {
                "task": task.value,
                "source_dataset": self.source_dataset,
                "split_group": self.split_group,
                "mapped_label": self.mapped_label,
                "label_tier": self.label_tier.value,
            }
        raise ValueError(f"Unsupported task: {task}")


class ExternalIngestionManifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    manifest_version: str = "1.0.0"
    transformation_version: str = "ext-v1.0"
    dataset_name: str
    source_file: str
    source_checksum: str
    output_jsonl: str
    output_checksum: str
    record_count: int = Field(ge=0)
    generated_at: str
    transformations_applied: List[str]
    label_distribution: Dict[str, int]
