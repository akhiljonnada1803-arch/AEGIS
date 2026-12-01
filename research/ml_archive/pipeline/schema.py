"""Canonical Pydantic v2 data models for AEGIS ML v1.0."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class DatasetOrigin(str, Enum):
    CURATED_SCENARIO = "curated_scenario"
    SYNTHETIC_AUGMENTED = "synthetic_augmented"
    EXTERNAL_PUBLIC = "external_public"
    PRODUCTION_REPLAY = "production_replay"


class ExtractionMode(str, Enum):
    ALERT_TIME = "alert_time"
    INVESTIGATION_WINDOW = "investigation_window"


class LabelTier(str, Enum):
    CURATED_FIXTURE = "curated_fixture"
    SYNTHETIC_TEMPLATE = "synthetic_template"
    EXTERNAL_SOURCE_LABEL = "external_source_label"
    WEAK_HEURISTIC = "weak_heuristic"
    HUMAN_VERIFIED = "human_verified"
    UNLABELED = "unlabeled"


class VerificationStatus(str, Enum):
    UNVERIFIED = "unverified"
    CURATED_SPEC_REVIEWED = "curated_spec_reviewed"
    HUMAN_VERIFIED = "human_verified"


class SyntheticProvenanceMetadata(BaseModel):
    """Generator provenance attached only to synthetic incident records."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    generator_name: str
    generator_version: str
    template_id: str
    seed: int
    variant_index: int = Field(ge=0)
    missing_modalities: List[str] = Field(default_factory=list)


class FeatureProvenance(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_file: str
    source_sha256: str
    extractor_version: str = "ml-v1.0"
    records_read: int = Field(default=0, ge=0)
    records_kept: int = Field(default=0, ge=0)
    masked_entity_types: List[str] = Field(default_factory=list)
    stripped_diagnostic_clauses: List[str] = Field(default_factory=list)
    notes: Optional[str] = None


class RawAlertAudit(BaseModel):
    """Quarantined raw alert metadata for audit only; never exposed in model projections."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    raw_alert_name: str
    raw_description: str
    detected_leakage_flags: List[str] = Field(default_factory=list)


class IncidentMetadata(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    incident_id: str
    scenario_name: str
    lineage_id: str
    split_group: str
    grouping_rationale: str
    dataset_origin: DatasetOrigin
    extraction_mode: ExtractionMode
    service_raw: str
    triggered_at: datetime
    observation_cutoff: datetime
    schema_version: str = "1.1.0"
    excluded_artifacts: List[str] = Field(
        default_factory=lambda: ["report.md", "escalation_summary.md"]
    )
    raw_alert_audit: RawAlertAudit
    synthetic_metadata: Optional[SyntheticProvenanceMetadata] = None


class AlertFeatures(BaseModel):
    """Model-safe, masked symptom features derived from alert payloads."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    severity_norm: Literal["P1", "P2", "P3", "P4", "UNKNOWN"]
    severity_rank: int = Field(ge=1)
    trigger_metric_canonical: str
    trigger_value: float
    trigger_threshold: float
    threshold_exceedance_ratio: float = Field(ge=0.0)
    sanitized_alert_title: str
    symptom_summary: str
    provenance: FeatureProvenance


class LogFeatures(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    total_lines: int = Field(ge=0)
    info_count: int = Field(ge=0)
    warn_count: int = Field(ge=0)
    error_count: int = Field(ge=0)
    critical_count: int = Field(ge=0)
    other_count: int = Field(ge=0)
    error_ratio: float = Field(ge=0.0, le=1.0)
    warn_or_higher_ratio: float = Field(ge=0.0, le=1.0)
    unique_masked_error_templates: int = Field(ge=0)
    top_masked_error_signature: str
    masked_error_corpus: str
    first_error_offset_seconds: Optional[float] = None
    has_pre_trigger_baseline: bool
    provenance: FeatureProvenance


class NormalizedMetricSummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    metric_canonical: str
    unit: str
    sample_count: int = Field(ge=1)
    baseline_mean: Optional[float] = None
    baseline_std: Optional[float] = None
    peak_value: float
    min_value: float
    latest_value: float
    peak_to_baseline_ratio: Optional[float] = None
    max_z_score: Optional[float] = None
    pre_trigger_slope: Optional[float] = None
    first_anomaly_offset_seconds: Optional[float] = None


class TelemetryFeatures(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    csv_schema_variant: Literal["legacy_4col", "extended_6col", "missing"]
    total_rows_parsed: int = Field(ge=0)
    distinct_metric_count: int = Field(ge=0)
    anomalous_metric_count: int = Field(ge=0)
    max_z_score_overall: Optional[float] = None
    earliest_anomaly_offset_seconds: Optional[float] = None
    metrics: Dict[str, NormalizedMetricSummary] = Field(default_factory=dict)
    provenance: FeatureProvenance


class DeploymentFeatures(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    total_events_in_window: int = Field(ge=0)
    same_service_change_count: int = Field(ge=0)
    other_service_change_count: int = Field(ge=0)
    same_service_deploy_count: int = Field(ge=0)
    same_service_config_change_count: int = Field(ge=0)
    other_change_type_count: int = Field(ge=0)
    min_same_service_change_offset_seconds: Optional[float] = None
    closest_change_precedes_first_error: Optional[bool] = None
    max_declared_risk_score: int = Field(ge=0, le=3)
    has_code_file_changes: bool
    masked_change_corpus: str
    provenance: FeatureProvenance


class IncidentFeatures(BaseModel):
    """Strict model-input feature container without metadata, raw audit, or targets."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    alert: AlertFeatures
    logs: LogFeatures
    telemetry: TelemetryFeatures
    deployments: DeploymentFeatures

    def to_model_input(self) -> Dict[str, Any]:
        """Explicit allowlist projection for downstream ML inference/training pipelines."""
        return {
            "alert": {
                "severity_norm": self.alert.severity_norm,
                "severity_rank": self.alert.severity_rank,
                "trigger_metric_canonical": self.alert.trigger_metric_canonical,
                "trigger_value": self.alert.trigger_value,
                "trigger_threshold": self.alert.trigger_threshold,
                "threshold_exceedance_ratio": self.alert.threshold_exceedance_ratio,
                "sanitized_alert_title": self.alert.sanitized_alert_title,
                "symptom_summary": self.alert.symptom_summary,
            },
            "logs": {
                "total_lines": self.logs.total_lines,
                "info_count": self.logs.info_count,
                "warn_count": self.logs.warn_count,
                "error_count": self.logs.error_count,
                "critical_count": self.logs.critical_count,
                "other_count": self.logs.other_count,
                "error_ratio": self.logs.error_ratio,
                "warn_or_higher_ratio": self.logs.warn_or_higher_ratio,
                "unique_masked_error_templates": self.logs.unique_masked_error_templates,
                "top_masked_error_signature": self.logs.top_masked_error_signature,
                "masked_error_corpus": self.logs.masked_error_corpus,
                "first_error_offset_seconds": self.logs.first_error_offset_seconds,
                "has_pre_trigger_baseline": self.logs.has_pre_trigger_baseline,
            },
            "telemetry": {
                "total_rows_parsed": self.telemetry.total_rows_parsed,
                "distinct_metric_count": self.telemetry.distinct_metric_count,
                "anomalous_metric_count": self.telemetry.anomalous_metric_count,
                "max_z_score_overall": self.telemetry.max_z_score_overall,
                "earliest_anomaly_offset_seconds": self.telemetry.earliest_anomaly_offset_seconds,
                "metrics": {
                    name: {
                        "metric_canonical": m.metric_canonical,
                        "unit": m.unit,
                        "sample_count": m.sample_count,
                        "baseline_mean": m.baseline_mean,
                        "baseline_std": m.baseline_std,
                        "peak_value": m.peak_value,
                        "min_value": m.min_value,
                        "latest_value": m.latest_value,
                        "peak_to_baseline_ratio": m.peak_to_baseline_ratio,
                        "max_z_score": m.max_z_score,
                        "pre_trigger_slope": m.pre_trigger_slope,
                        "first_anomaly_offset_seconds": m.first_anomaly_offset_seconds,
                    }
                    for name, m in sorted(self.telemetry.metrics.items())
                },
            },
            "deployments": {
                "total_events_in_window": self.deployments.total_events_in_window,
                "same_service_change_count": self.deployments.same_service_change_count,
                "other_service_change_count": self.deployments.other_service_change_count,
                "same_service_deploy_count": self.deployments.same_service_deploy_count,
                "same_service_config_change_count": self.deployments.same_service_config_change_count,
                "other_change_type_count": self.deployments.other_change_type_count,
                "min_same_service_change_offset_seconds": self.deployments.min_same_service_change_offset_seconds,
                "closest_change_precedes_first_error": self.deployments.closest_change_precedes_first_error,
                "max_declared_risk_score": self.deployments.max_declared_risk_score,
                "has_code_file_changes": self.deployments.has_code_file_changes,
                "masked_change_corpus": self.deployments.masked_change_corpus,
            },
        }


class RootCauseCategory(str, Enum):
    BAD_CODE_DEPLOYMENT = "bad_code_deployment"
    CONFIGURATION_REGRESSION = "configuration_regression"
    DATABASE_CONNECTION_EXHAUSTION = "database_connection_exhaustion"
    MEMORY_EXHAUSTION = "memory_exhaustion"
    CPU_RESOURCE_EXHAUSTION = "cpu_resource_exhaustion"
    NETWORK_FAILURE = "network_failure"
    APPLICATION_SERVER_FAILURE = "application_server_failure"
    AUTHENTICATION_ABUSE = "authentication_abuse"
    ACCESS_CONTROL_MISCONFIGURATION = "access_control_misconfiguration"
    DISK_STORAGE_EXHAUSTION = "disk_storage_exhaustion"
    UNKNOWN_INSUFFICIENT_EVIDENCE = "unknown_insufficient_evidence"
    AMBIGUOUS_DECOY_INCIDENT = "ambiguous_decoy_incident"


class RecommendedActionCategory(str, Enum):
    ROLLBACK_DEPLOY = "rollback_deploy"
    REVERT_CONFIG = "revert_config"
    RESTART_SERVICE = "restart_service"
    SCALE_DOWN = "scale_down"
    ESCALATE = "escalate"
    UNLABELED = "unlabeled"


class LabelEvidenceSource(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_file: str
    source_sha256: str
    evidence_kind: Literal[
        "corroborated_logs_and_change",
        "telemetry_threshold_pattern",
        "curated_scenario_spec",
        "synthetic_template_rule",
        "remediation_outcome_rule",
        "human_review",
    ]
    excerpt: str


class LabelGovernance(BaseModel):
    """Label governance contract without arbitrary sample weights."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    label_tier: LabelTier
    verification_status: VerificationStatus
    supporting_sources: List[LabelEvidenceSource] = Field(default_factory=list)
    rationale: str
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[datetime] = None


class RootCauseLabel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    category: RootCauseCategory
    governance: LabelGovernance


class RecommendedActionLabel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    action: RecommendedActionCategory
    requires_change_id_target: bool = False
    governance: LabelGovernance


class IncidentTargetLabels(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    root_cause: RootCauseLabel
    recommended_action: RecommendedActionLabel


class CanonicalIncidentRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    metadata: IncidentMetadata
    features: IncidentFeatures
    targets: IncidentTargetLabels

    def to_model_input(self) -> Dict[str, Any]:
        """Projects strictly model-safe features, excluding metadata, raw audit, and targets."""
        return self.features.to_model_input()
