"""Strict schema, leakage, temporal, label-governance, and split-boundary validation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Dict, Iterable, List, Sequence

from ml.extractors import FORBIDDEN_FEATURE_ARTIFACTS
from ml.masking import detect_diagnostic_leakage, detect_unmasked_identifiers
from ml.schema import (
    CanonicalIncidentRecord,
    DatasetOrigin,
    ExtractionMode,
    LabelTier,
    RecommendedActionCategory,
    RootCauseCategory,
    VerificationStatus,
)


class ValidationViolationError(ValueError):
    """Raised when a CanonicalIncidentRecord or dataset split violates ML invariants."""


def _collect_feature_texts(rec: CanonicalIncidentRecord) -> List[tuple[str, str]]:
    f = rec.features
    return [
        ("alert.sanitized_alert_title", f.alert.sanitized_alert_title),
        ("alert.symptom_summary", f.alert.symptom_summary),
        ("logs.top_masked_error_signature", f.logs.top_masked_error_signature),
        ("logs.masked_error_corpus", f.logs.masked_error_corpus),
        ("deployments.masked_change_corpus", f.deployments.masked_change_corpus),
    ]


def validate_record(rec: CanonicalIncidentRecord) -> None:
    """Validate a single CanonicalIncidentRecord. Fails closed on any violation."""
    errors: List[str] = []
    f = rec.features

    # 1. Forbidden source provenance check
    for label, prov in (
        ("alert", f.alert.provenance),
        ("logs", f.logs.provenance),
        ("telemetry", f.telemetry.provenance),
        ("deployments", f.deployments.provenance),
    ):
        fname = Path(prov.source_file).name.lower()
        if fname in FORBIDDEN_FEATURE_ARTIFACTS:
            errors.append(f"{label}.provenance references forbidden artifact '{prov.source_file}'")
        if prov.records_kept > prov.records_read:
            errors.append(f"{label}.provenance records_kept ({prov.records_kept}) > records_read ({prov.records_read})")

    # 2. Temporal consistency and observation cutoff invariants
    if rec.metadata.observation_cutoff < rec.metadata.triggered_at:
        errors.append("observation_cutoff precedes triggered_at")
    if (
        rec.metadata.extraction_mode == ExtractionMode.ALERT_TIME
        and rec.metadata.observation_cutoff != rec.metadata.triggered_at
    ):
        errors.append("ALERT_TIME extraction must have observation_cutoff == triggered_at")
    if rec.metadata.extraction_mode == ExtractionMode.ALERT_TIME:
        if f.logs.first_error_offset_seconds is not None and f.logs.first_error_offset_seconds > 0:
            errors.append("ALERT_TIME logs contain post-trigger first_error_offset_seconds > 0")
        if (
            f.telemetry.earliest_anomaly_offset_seconds is not None
            and f.telemetry.earliest_anomaly_offset_seconds > 0
        ):
            errors.append("ALERT_TIME telemetry contains post-trigger anomaly_offset > 0")

    # 3. Diagnostic leakage and entity masking verification on all safe text fields
    for field_name, text in _collect_feature_texts(rec):
        diag_hits = detect_diagnostic_leakage(text)
        if diag_hits:
            errors.append(f"Diagnostic leakage in {field_name}: {diag_hits}")
        id_hits = detect_unmasked_identifiers(
            text,
            service_raw=rec.metadata.service_raw,
            incident_id=rec.metadata.incident_id,
        )
        if id_hits:
            errors.append(f"Unmasked identifiers in {field_name}: {id_hits}")

    # 4. Log & count consistency
    level_sum = (
        f.logs.info_count
        + f.logs.warn_count
        + f.logs.error_count
        + f.logs.critical_count
        + f.logs.other_count
    )
    if level_sum != f.logs.total_lines:
        errors.append(f"Log level counts ({level_sum}) != total_lines ({f.logs.total_lines})")

    # 5. Model projection boundary check
    projected = rec.to_model_input()
    if set(projected.keys()) != {"alert", "logs", "telemetry", "deployments"}:
        errors.append("Model input projection keys deviate from strict feature groups")
    proj_json = json.dumps(projected)
    for forbidden_key in ('"raw_alert_audit"', '"targets"', '"metadata"', '"provenance"'):
        if forbidden_key in proj_json:
            errors.append(f"Model input projection leaked key {forbidden_key}")

    # 6. Label governance invariants
    rc = rec.targets.root_cause
    ra = rec.targets.recommended_action

    for lbl_name, gov in (("root_cause", rc.governance), ("recommended_action", ra.governance)):
        if rec.metadata.dataset_origin in (DatasetOrigin.CURATED_SCENARIO, DatasetOrigin.SYNTHETIC_AUGMENTED):
            if gov.label_tier == LabelTier.HUMAN_VERIFIED or gov.verification_status == VerificationStatus.HUMAN_VERIFIED:
                errors.append(f"{lbl_name} on {rec.metadata.dataset_origin.value} cannot be marked HUMAN_VERIFIED")
        if not gov.rationale.strip():
            errors.append(f"{lbl_name} missing governance rationale")

    if rc.category != RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE:
        if not rc.governance.supporting_sources:
            errors.append("Labeled root_cause requires at least one supporting_source")
        elif all(src.evidence_kind == "remediation_outcome_rule" for src in rc.governance.supporting_sources):
            errors.append(
                "Root-cause label cannot rely solely on remediation_outcome_rule (outcomes.json)"
            )

    # 7. Unknown/ambiguous and missing-evidence governance
    if f.logs.total_lines == 0 and f.telemetry.total_rows_parsed == 0:
        if rc.category != RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE:
            errors.append("Incident lacking both logs and telemetry must remain UNKNOWN_INSUFFICIENT_EVIDENCE")

    if rc.category == RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE:
        if ra.action not in (RecommendedActionCategory.UNLABELED, RecommendedActionCategory.ESCALATE):
            errors.append(
                f"UNKNOWN_INSUFFICIENT_EVIDENCE cannot prescribe concrete remediation action '{ra.action.value}'"
            )

    if rc.category == RootCauseCategory.AMBIGUOUS_DECOY_INCIDENT:
        if ra.action not in (RecommendedActionCategory.ESCALATE, RecommendedActionCategory.UNLABELED):
            errors.append(
                f"AMBIGUOUS_DECOY_INCIDENT cannot prescribe concrete remediation action '{ra.action.value}'"
            )

    # 8. Synthetic metadata & tier isolation
    if rec.metadata.dataset_origin == DatasetOrigin.SYNTHETIC_AUGMENTED:
        sm = rec.metadata.synthetic_metadata
        if sm is None:
            errors.append("SYNTHETIC_AUGMENTED record missing synthetic_metadata")
        else:
            if not sm.generator_name.strip() or not sm.generator_version.strip() or not sm.template_id.strip():
                errors.append("synthetic_metadata missing generator_name, generator_version, or template_id")
            expected_lineage = f"template:{sm.template_id}"
            if rec.metadata.lineage_id != expected_lineage or rec.metadata.split_group != expected_lineage:
                errors.append(
                    f"Synthetic lineage/split_group must equal '{expected_lineage}' "
                    f"(got lineage_id='{rec.metadata.lineage_id}', split_group='{rec.metadata.split_group}')"
                )
        allowed_synth_tiers = (LabelTier.SYNTHETIC_TEMPLATE, LabelTier.UNLABELED)
        if rc.governance.label_tier not in allowed_synth_tiers:
            errors.append(f"Synthetic root_cause label_tier '{rc.governance.label_tier.value}' invalid")
        if ra.governance.label_tier not in allowed_synth_tiers:
            errors.append(f"Synthetic recommended_action label_tier '{ra.governance.label_tier.value}' invalid")

    if errors:
        raise ValidationViolationError(
            f"Validation failed for scenario '{rec.metadata.scenario_name}' ({rec.metadata.incident_id}): "
            + "; ".join(errors)
        )


def validate_no_duplicates(records: Sequence[CanonicalIncidentRecord]) -> None:
    """Fail closed if duplicate incident_ids or duplicate model-input feature projections exist."""
    seen_ids: set[str] = set()
    seen_features: Dict[str, str] = {}
    for rec in records:
        iid = rec.metadata.incident_id
        if iid in seen_ids:
            raise ValidationViolationError(f"Duplicate incident_id detected: '{iid}'")
        seen_ids.add(iid)

        proj_bytes = json.dumps(rec.to_model_input(), sort_keys=True).encode("utf-8")
        digest = hashlib.sha256(proj_bytes).hexdigest()
        if digest in seen_features:
            raise ValidationViolationError(
                f"Duplicate model-input feature vector detected between '{seen_features[digest]}' and '{iid}'"
            )
        seen_features[digest] = iid


def validate_split_isolation(
    train_records: Sequence[CanonicalIncidentRecord],
    eval_records: Sequence[CanonicalIncidentRecord],
) -> None:
    """Guarantee zero split_group or lineage_id overlap across train and evaluation splits."""
    train_groups = {r.metadata.split_group for r in train_records}
    eval_groups = {r.metadata.split_group for r in eval_records}
    overlap_groups = sorted(train_groups & eval_groups)
    if overlap_groups:
        raise ValidationViolationError(f"Split leakage detected on split_group: {overlap_groups}")

    train_lineages = {r.metadata.lineage_id for r in train_records}
    eval_lineages = {r.metadata.lineage_id for r in eval_records}
    overlap_lineages = sorted(train_lineages & eval_lineages)
    if overlap_lineages:
        raise ValidationViolationError(f"Split leakage detected on lineage_id: {overlap_lineages}")


def validate_dataset(records: Iterable[CanonicalIncidentRecord]) -> List[CanonicalIncidentRecord]:
    validated: List[CanonicalIncidentRecord] = []
    for rec in records:
        validate_record(rec)
        validated.append(rec)
    return validated
