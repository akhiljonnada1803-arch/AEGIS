from datetime import datetime, timezone
import json

from ml.schema import (
    AlertFeatures,
    CanonicalIncidentRecord,
    DatasetOrigin,
    DeploymentFeatures,
    ExtractionMode,
    FeatureProvenance,
    IncidentFeatures,
    IncidentMetadata,
    IncidentTargetLabels,
    LabelEvidenceSource,
    LabelGovernance,
    LabelTier,
    LogFeatures,
    RawAlertAudit,
    RecommendedActionCategory,
    RecommendedActionLabel,
    RootCauseCategory,
    RootCauseLabel,
    TelemetryFeatures,
    VerificationStatus,
)


def _prov(path: str) -> FeatureProvenance:
    return FeatureProvenance(
        source_file=path,
        source_sha256="a" * 64,
        records_read=1,
        records_kept=1,
    )


def _sample_record() -> CanonicalIncidentRecord:
    ts = datetime(2026, 11, 20, 11, 30, tzinfo=timezone.utc)
    return CanonicalIncidentRecord(
        metadata=IncidentMetadata(
            incident_id="IR-003",
            scenario_name="bad_deploy",
            lineage_id="checkout_npe_deploy_087",
            split_group="lineage:checkout_npe_deploy_087",
            grouping_rationale="Curated deployment NPE fixture.",
            dataset_origin=DatasetOrigin.CURATED_SCENARIO,
            extraction_mode=ExtractionMode.ALERT_TIME,
            service_raw="checkout-api",
            triggered_at=ts,
            observation_cutoff=ts,
            raw_alert_audit=RawAlertAudit(
                raw_alert_name="checkout-api-5xx-error-rate-high",
                raw_description="Checkout API 5xx error rate spiked immediately following DEPLOY-087.",
                detected_leakage_flags=["causal_attribution:DEPLOY-087"],
            ),
        ),
        features=IncidentFeatures(
            alert=AlertFeatures(
                severity_norm="P1",
                severity_rank=1,
                trigger_metric_canonical="5xx_rate_pct",
                trigger_value=15.2,
                trigger_threshold=1.0,
                threshold_exceedance_ratio=15.2,
                sanitized_alert_title="<service>-5xx-error-rate-high",
                symptom_summary="<service> 5xx error rate spiked to <num>%.",
                provenance=_prov("data/incidents/bad_deploy/alert.json"),
            ),
            logs=LogFeatures(
                total_lines=10,
                info_count=5,
                warn_count=0,
                error_count=5,
                critical_count=0,
                other_count=0,
                error_ratio=0.5,
                warn_or_higher_ratio=0.5,
                unique_masked_error_templates=1,
                top_masked_error_signature="<timestamp> [ERROR] <service>: NullPointerException",
                masked_error_corpus="<timestamp> [ERROR] <service>: NullPointerException",
                first_error_offset_seconds=-60.0,
                has_pre_trigger_baseline=True,
                provenance=_prov("data/incidents/bad_deploy/app.log"),
            ),
            telemetry=TelemetryFeatures(
                csv_schema_variant="legacy_4col",
                total_rows_parsed=10,
                distinct_metric_count=1,
                anomalous_metric_count=1,
                max_z_score_overall=5.0,
                earliest_anomaly_offset_seconds=-60.0,
                metrics={},
                provenance=_prov("data/incidents/bad_deploy/metrics.csv"),
            ),
            deployments=DeploymentFeatures(
                total_events_in_window=1,
                same_service_change_count=1,
                other_service_change_count=0,
                same_service_deploy_count=1,
                same_service_config_change_count=0,
                other_change_type_count=0,
                min_same_service_change_offset_seconds=-180.0,
                closest_change_precedes_first_error=True,
                max_declared_risk_score=2,
                has_code_file_changes=True,
                masked_change_corpus="deploy <service>: new discount engine",
                provenance=_prov("data/incidents/bad_deploy/deploys.json"),
            ),
        ),
        targets=IncidentTargetLabels(
            root_cause=RootCauseLabel(
                category=RootCauseCategory.BAD_CODE_DEPLOYMENT,
                governance=LabelGovernance(
                    label_tier=LabelTier.CURATED_FIXTURE,
                    verification_status=VerificationStatus.CURATED_SPEC_REVIEWED,
                    supporting_sources=[
                        LabelEvidenceSource(
                            source_file="data/incidents/bad_deploy/deploys.json",
                            source_sha256="b" * 64,
                            evidence_kind="corroborated_logs_and_change",
                            excerpt="Deploy preceded NPE error spike.",
                        )
                    ],
                    rationale="Temporal deploy precedence corroborated with NPE logs.",
                ),
            ),
            recommended_action=RecommendedActionLabel(
                action=RecommendedActionCategory.ROLLBACK_DEPLOY,
                requires_change_id_target=True,
                governance=LabelGovernance(
                    label_tier=LabelTier.CURATED_FIXTURE,
                    verification_status=VerificationStatus.CURATED_SPEC_REVIEWED,
                    supporting_sources=[
                        LabelEvidenceSource(
                            source_file="data/incidents/bad_deploy/outcomes.json",
                            source_sha256="c" * 64,
                            evidence_kind="remediation_outcome_rule",
                            excerpt="rollback_deploy yields recovered verdict.",
                        )
                    ],
                    rationale="Validated against fixture outcome simulation.",
                ),
            ),
        ),
    )


def test_taxonomy_contains_all_twelve_categories() -> None:
    expected = {
        "bad_code_deployment",
        "configuration_regression",
        "database_connection_exhaustion",
        "memory_exhaustion",
        "cpu_resource_exhaustion",
        "network_failure",
        "application_server_failure",
        "authentication_abuse",
        "access_control_misconfiguration",
        "disk_storage_exhaustion",
        "unknown_insufficient_evidence",
        "ambiguous_decoy_incident",
    }
    assert {c.value for c in RootCauseCategory} == expected


def test_label_governance_has_no_confidence_weight() -> None:
    rec = _sample_record()
    gov_dump = rec.targets.root_cause.governance.model_dump()
    assert "confidence_weight" not in gov_dump


def test_model_input_projection_excludes_raw_audit_metadata_and_targets() -> None:
    rec = _sample_record()
    projected = rec.to_model_input()
    serialized = json.dumps(projected)

    assert set(projected.keys()) == {"alert", "logs", "telemetry", "deployments"}
    assert "raw_alert_audit" not in serialized
    assert "DEPLOY-087" not in serialized
    assert "checkout-api" not in serialized
    assert "IR-003" not in serialized
    assert "bad_code_deployment" not in serialized
    assert "rollback_deploy" not in serialized
    assert "provenance" not in serialized
