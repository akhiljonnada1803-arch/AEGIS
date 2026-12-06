"""Canonical incident dataset builder and CLI for AEGIS ML v1.0."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from ml.extractors import (
    extract_alert,
    extract_deployments,
    extract_logs,
    extract_telemetry,
    sha256_file,
)
from ml.manifest import DatasetManifest, build_manifest, sha256_bytes, verify_manifest
from ml.schema import (
    CanonicalIncidentRecord,
    DatasetOrigin,
    ExtractionMode,
    IncidentFeatures,
    IncidentMetadata,
    IncidentTargetLabels,
    LabelEvidenceSource,
    LabelGovernance,
    LabelTier,
    RecommendedActionCategory,
    RecommendedActionLabel,
    RootCauseCategory,
    RootCauseLabel,
    VerificationStatus,
)
from ml.validation import validate_dataset


@dataclass(frozen=True)
class ScenarioSpec:
    lineage_id: str
    split_group: str
    grouping_rationale: str
    dataset_origin: DatasetOrigin
    root_cause: RootCauseCategory
    root_cause_evidence_files: tuple[tuple[str, str, str], ...]
    root_cause_rationale: str
    recommended_action: RecommendedActionCategory
    requires_change_id_target: bool
    action_evidence_files: tuple[tuple[str, str, str], ...]
    action_rationale: str
    label_tier: LabelTier
    verification_status: VerificationStatus


# Explicit scenario-level lineage, grouping rationale, and independent root-cause vs action labels.
# Never inferred solely from outcomes.json; missing/uncertain scenarios remain unknown/unlabeled.
SCENARIO_SPECS: Dict[str, ScenarioSpec] = {
    "bad_deploy": ScenarioSpec(
        lineage_id="checkout_npe_deploy_087",
        split_group="lineage:checkout_npe_deploy_087",
        grouping_rationale=(
            "Curated deployment NPE fixture; kept distinct from decoy_deploy and stress_test_10k "
            "despite sharing checkout-api and 5xx_rate_pct."
        ),
        dataset_origin=DatasetOrigin.CURATED_SCENARIO,
        root_cause=RootCauseCategory.BAD_CODE_DEPLOYMENT,
        root_cause_evidence_files=(
            (
                "deploys.json",
                "corroborated_logs_and_change",
                "Same-service deploy DEPLOY-087 (code changes in CartService.java) preceded 5xx error spike.",
            ),
            (
                "app.log",
                "corroborated_logs_and_change",
                "Application logs show NullPointerException errors starting immediately after deploy.",
            ),
        ),
        root_cause_rationale="Temporal deploy precedence corroborated with NPE stack traces and 5xx telemetry spike.",
        recommended_action=RecommendedActionCategory.ROLLBACK_DEPLOY,
        requires_change_id_target=True,
        action_evidence_files=(
            (
                "outcomes.json",
                "remediation_outcome_rule",
                "Simulated outcome model marks rollback_deploy (DEPLOY-087) as recovered.",
            ),
        ),
        action_rationale="Validated against curated remediation outcome simulation rules.",
        label_tier=LabelTier.CURATED_FIXTURE,
        verification_status=VerificationStatus.CURATED_SPEC_REVIEWED,
    ),
    "db_conn_leak": ScenarioSpec(
        lineage_id="db_conn_pool_fixture_v1",
        split_group="lineage:db_conn_pool_fixture_v1",
        grouping_rationale="Grouped with db_conn_leak_repeat due to shared pool-exhaustion fixture lineage.",
        dataset_origin=DatasetOrigin.CURATED_SCENARIO,
        root_cause=RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION,
        root_cause_evidence_files=(
            (
                "app.log",
                "corroborated_logs_and_change",
                "HikariPool connection pool exhausted timeouts present in logs.",
            ),
            (
                "deploys.json",
                "corroborated_logs_and_change",
                "Config change CFG-204 altered connection pool configuration shortly before onset.",
            ),
            (
                "metrics.csv",
                "telemetry_threshold_pattern",
                "db_connections_active saturated near pool cap alongside error_rate_pct spike.",
            ),
        ),
        root_cause_rationale="Pool exhaustion logs and saturated DB connection metrics corroborated by CFG-204.",
        recommended_action=RecommendedActionCategory.REVERT_CONFIG,
        requires_change_id_target=True,
        action_evidence_files=(
            (
                "outcomes.json",
                "remediation_outcome_rule",
                "Simulated outcome model marks revert_config (CFG-204) as recovered.",
            ),
        ),
        action_rationale="Validated against curated remediation outcome simulation rules.",
        label_tier=LabelTier.CURATED_FIXTURE,
        verification_status=VerificationStatus.CURATED_SPEC_REVIEWED,
    ),
    "db_conn_leak_repeat": ScenarioSpec(
        lineage_id="db_conn_pool_fixture_v1",
        split_group="lineage:db_conn_pool_fixture_v1",
        grouping_rationale="Grouped with db_conn_leak due to explicit repeat lineage of connection-pool fixture.",
        dataset_origin=DatasetOrigin.CURATED_SCENARIO,
        root_cause=RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION,
        root_cause_evidence_files=(
            (
                "app.log",
                "corroborated_logs_and_change",
                "Logs show degraded/exhausted connection pool errors.",
            ),
            (
                "deploys.json",
                "corroborated_logs_and_change",
                "Config change CFG-211 immediately preceded error onset.",
            ),
        ),
        root_cause_rationale="Corroborated pool-exhaustion logs and preceding config change CFG-211.",
        recommended_action=RecommendedActionCategory.REVERT_CONFIG,
        requires_change_id_target=True,
        action_evidence_files=(
            (
                "outcomes.json",
                "remediation_outcome_rule",
                "Simulated outcome model marks revert_config (CFG-211) as recovered.",
            ),
        ),
        action_rationale="Validated against curated remediation outcome simulation rules.",
        label_tier=LabelTier.CURATED_FIXTURE,
        verification_status=VerificationStatus.CURATED_SPEC_REVIEWED,
    ),
    "memory_leak": ScenarioSpec(
        lineage_id="notification_heap_oom_v1",
        split_group="lineage:notification_heap_oom_v1",
        grouping_rationale="Unique memory-leak OOM fixture lineage.",
        dataset_origin=DatasetOrigin.CURATED_SCENARIO,
        root_cause=RootCauseCategory.MEMORY_EXHAUSTION,
        root_cause_evidence_files=(
            (
                "metrics.csv",
                "telemetry_threshold_pattern",
                "mem_used_pct climbed above 90% with severe gc_pause_ms escalation.",
            ),
            (
                "app.log",
                "corroborated_logs_and_change",
                "Application logs report OutOfMemoryError / GC overhead limit errors without preceding deploy.",
            ),
        ),
        root_cause_rationale="Gradual memory & GC pause ramp paired with OOM log errors.",
        recommended_action=RecommendedActionCategory.RESTART_SERVICE,
        requires_change_id_target=False,
        action_evidence_files=(
            (
                "outcomes.json",
                "remediation_outcome_rule",
                "Simulated outcome model marks restart_service as recovered.",
            ),
        ),
        action_rationale="Validated against curated remediation outcome simulation rules.",
        label_tier=LabelTier.CURATED_FIXTURE,
        verification_status=VerificationStatus.CURATED_SPEC_REVIEWED,
    ),
    "Apache": ScenarioSpec(
        lineage_id="apache_dirindex_cfg301",
        split_group="lineage:apache_dirindex_cfg301",
        grouping_rationale="Unique Apache HTTP 403 DirectoryIndex misconfiguration fixture lineage.",
        dataset_origin=DatasetOrigin.CURATED_SCENARIO,
        root_cause=RootCauseCategory.ACCESS_CONTROL_MISCONFIGURATION,
        root_cause_evidence_files=(
            (
                "app.log",
                "corroborated_logs_and_change",
                "Apache error logs show HTTP 403 'Directory index forbidden by rule' bursts.",
            ),
            (
                "deploys.json",
                "corroborated_logs_and_change",
                "Config change CFG-301 at 14:12:00Z aligns with onset of 403 errors.",
            ),
        ),
        root_cause_rationale="Access-control 403 directory-index errors temporally aligned with CFG-301.",
        recommended_action=RecommendedActionCategory.REVERT_CONFIG,
        requires_change_id_target=True,
        action_evidence_files=(
            (
                "outcomes.json",
                "remediation_outcome_rule",
                "Simulated outcome model marks revert_config (CFG-301) as recovered.",
            ),
        ),
        action_rationale="Validated against curated remediation outcome simulation rules.",
        label_tier=LabelTier.CURATED_FIXTURE,
        verification_status=VerificationStatus.CURATED_SPEC_REVIEWED,
    ),
    "SSH": ScenarioSpec(
        lineage_id="ssh_auth_cfg302",
        split_group="lineage:ssh_auth_cfg302",
        grouping_rationale="Unique SSH auth failure burst fixture lineage.",
        dataset_origin=DatasetOrigin.CURATED_SCENARIO,
        root_cause=RootCauseCategory.AUTHENTICATION_ABUSE,
        root_cause_evidence_files=(
            (
                "app.log",
                "corroborated_logs_and_change",
                "SSH logs record high-volume failed password / possible break-in attempts.",
            ),
            (
                "metrics.csv",
                "telemetry_threshold_pattern",
                "auth_failure_rate_per_sec spiked to 89.2/s and active_ssh_sessions rose to 150.",
            ),
            (
                "deploys.json",
                "corroborated_logs_and_change",
                "Config change CFG-302 disabled rate limiting/fail2ban shortly prior to spike.",
            ),
        ),
        root_cause_rationale="Sustained SSH authentication-failure burst corroborated by telemetry and CFG-302.",
        recommended_action=RecommendedActionCategory.REVERT_CONFIG,
        requires_change_id_target=True,
        action_evidence_files=(
            (
                "outcomes.json",
                "remediation_outcome_rule",
                "Simulated outcome model marks revert_config (CFG-302) as recovered.",
            ),
        ),
        action_rationale="Validated against curated remediation outcome simulation rules.",
        label_tier=LabelTier.CURATED_FIXTURE,
        verification_status=VerificationStatus.CURATED_SPEC_REVIEWED,
    ),
    "decoy_deploy": ScenarioSpec(
        lineage_id="decoy_payment_validation",
        split_group="lineage:decoy_payment_validation",
        grouping_rationale=(
            "Unique decoy scenario designed to test escalation; kept separate from bad_deploy and "
            "stress_test_10k despite sharing checkout-api and 5xx_rate_pct."
        ),
        dataset_origin=DatasetOrigin.CURATED_SCENARIO,
        root_cause=RootCauseCategory.AMBIGUOUS_DECOY_INCIDENT,
        root_cause_evidence_files=(
            (
                "app.log",
                "curated_scenario_spec",
                "Fixture intentionally introduces ambiguous decoy change signals requiring escalation.",
            ),
            (
                "deploys.json",
                "curated_scenario_spec",
                "Recent deploy/config records fail deterministic corroboration criteria.",
            ),
        ),
        root_cause_rationale="Curated ambiguous/decoy fixture intentionally designed to escalate rather than auto-fix.",
        recommended_action=RecommendedActionCategory.ESCALATE,
        requires_change_id_target=False,
        action_evidence_files=(
            (
                "alert.json",
                "curated_scenario_spec",
                "Curated decoy_deploy scenario spec requires human escalation.",
            ),
        ),
        action_rationale="Ambiguous decoy scenario requires operator triage rather than automated remediation.",
        label_tier=LabelTier.CURATED_FIXTURE,
        verification_status=VerificationStatus.CURATED_SPEC_REVIEWED,
    ),
    "retry_path": ScenarioSpec(
        lineage_id="retry_path_enrolment_v1",
        split_group="lineage:retry_path_enrolment_v1",
        grouping_rationale=(
            "Unique retry-path fixture (13 log lines); NOT grouped with db_conn_leak merely for "
            "sharing registration-api and error_rate_pct."
        ),
        dataset_origin=DatasetOrigin.CURATED_SCENARIO,
        root_cause=RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE,
        root_cause_evidence_files=(),
        root_cause_rationale=(
            "Uncertain multi-step retry fixture: left UNKNOWN_INSUFFICIENT_EVIDENCE rather than inventing root cause."
        ),
        recommended_action=RecommendedActionCategory.UNLABELED,
        requires_change_id_target=False,
        action_evidence_files=(),
        action_rationale="Left UNLABELED due to uncertain primary cause across partial config vs restart outcomes.",
        label_tier=LabelTier.UNLABELED,
        verification_status=VerificationStatus.UNVERIFIED,
    ),
    "stress_test_10k": ScenarioSpec(
        lineage_id="synthetic_stress_10k_v1",
        split_group="generator:stress_10k_template_v1",
        grouping_rationale=(
            "Generated 10k stress-test template lineage; isolated from bad_deploy and decoy_deploy "
            "despite shared checkout-api service and 5xx_rate_pct."
        ),
        dataset_origin=DatasetOrigin.CURATED_SCENARIO,
        root_cause=RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE,
        root_cause_evidence_files=(),
        root_cause_rationale="outcomes.json missing and synthetic stress-test log template lacks root-cause verification.",
        recommended_action=RecommendedActionCategory.UNLABELED,
        requires_change_id_target=False,
        action_evidence_files=(),
        action_rationale="Missing outcomes.json; never invented.",
        label_tier=LabelTier.UNLABELED,
        verification_status=VerificationStatus.UNVERIFIED,
    ),
}


def _build_sources(scenario_dir: Path, spec_entries: tuple[tuple[str, str, str], ...]) -> List[LabelEvidenceSource]:
    out: List[LabelEvidenceSource] = []
    for fname, kind, excerpt in spec_entries:
        fp = scenario_dir / fname
        if fp.exists():
            out.append(
                LabelEvidenceSource(
                    source_file=fp.as_posix(),
                    source_sha256=sha256_file(fp),
                    evidence_kind=kind,  # type: ignore[arg-type]
                    excerpt=excerpt,
                )
            )
    return out


def build_incident_record(
    scenario_dir: Path,
    *,
    extraction_mode: ExtractionMode = ExtractionMode.ALERT_TIME,
    investigation_window_seconds: int = 300,
) -> CanonicalIncidentRecord:
    sname = scenario_dir.name
    alert_features, raw_audit, alert_meta = extract_alert(
        scenario_dir / "alert.json",
        extraction_mode=extraction_mode,
        investigation_window_seconds=investigation_window_seconds,
    )

    log_features = extract_logs(
        scenario_dir / "app.log",
        service_name=alert_meta["service"],
        incident_id=alert_meta["incident_id"],
        triggered_at=alert_meta["triggered_at"],
        observation_cutoff=alert_meta["observation_cutoff"],
    )

    telemetry_features = extract_telemetry(
        scenario_dir / "metrics.csv",
        service_name=alert_meta["service"],
        triggered_at=alert_meta["triggered_at"],
        observation_cutoff=alert_meta["observation_cutoff"],
        alert_metric=alert_meta["metric"],
        alert_threshold=alert_meta["threshold"],
    )

    deploy_features = extract_deployments(
        scenario_dir / "deploys.json",
        service_name=alert_meta["service"],
        incident_id=alert_meta["incident_id"],
        triggered_at=alert_meta["triggered_at"],
        observation_cutoff=alert_meta["observation_cutoff"],
        first_error_offset_seconds=log_features.first_error_offset_seconds,
    )

    spec = SCENARIO_SPECS.get(sname)
    if spec is None:
        spec = ScenarioSpec(
            lineage_id=f"unmapped:{sname}",
            split_group=f"lineage:{sname}",
            grouping_rationale=f"Unmapped scenario '{sname}' assigned isolated lineage split_group.",
            dataset_origin=DatasetOrigin.CURATED_SCENARIO,
            root_cause=RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE,
            root_cause_evidence_files=(),
            root_cause_rationale="No curated label spec registered; left unknown.",
            recommended_action=RecommendedActionCategory.UNLABELED,
            requires_change_id_target=False,
            action_evidence_files=(),
            action_rationale="No curated action spec registered; left unlabeled.",
            label_tier=LabelTier.UNLABELED,
            verification_status=VerificationStatus.UNVERIFIED,
        )

    metadata = IncidentMetadata(
        incident_id=alert_meta["incident_id"],
        scenario_name=sname,
        lineage_id=spec.lineage_id,
        split_group=spec.split_group,
        grouping_rationale=spec.grouping_rationale,
        dataset_origin=spec.dataset_origin,
        extraction_mode=extraction_mode,
        service_raw=alert_meta["service"],
        triggered_at=alert_meta["triggered_at"],
        observation_cutoff=alert_meta["observation_cutoff"],
        raw_alert_audit=raw_audit,
    )

    features = IncidentFeatures(
        alert=alert_features,
        logs=log_features,
        telemetry=telemetry_features,
        deployments=deploy_features,
    )

    targets = IncidentTargetLabels(
        root_cause=RootCauseLabel(
            category=spec.root_cause,
            governance=LabelGovernance(
                label_tier=spec.label_tier,
                verification_status=spec.verification_status,
                supporting_sources=_build_sources(scenario_dir, spec.root_cause_evidence_files),
                rationale=spec.root_cause_rationale,
            ),
        ),
        recommended_action=RecommendedActionLabel(
            action=spec.recommended_action,
            requires_change_id_target=spec.requires_change_id_target,
            governance=LabelGovernance(
                label_tier=spec.label_tier,
                verification_status=spec.verification_status,
                supporting_sources=_build_sources(scenario_dir, spec.action_evidence_files),
                rationale=spec.action_rationale,
            ),
        ),
    )

    return CanonicalIncidentRecord(metadata=metadata, features=features, targets=targets)


def build_dataset(
    *,
    incidents_root: Path = Path("data/incidents"),
    output_dir: Path = Path("data/ml"),
    extraction_mode: ExtractionMode = ExtractionMode.ALERT_TIME,
    investigation_window_seconds: int = 300,
    generated_at: Optional[datetime] = None,
) -> tuple[Path, Path, List[CanonicalIncidentRecord], DatasetManifest]:
    scenario_dirs = sorted(d for d in incidents_root.iterdir() if d.is_dir())
    records = [
        build_incident_record(
            d,
            extraction_mode=extraction_mode,
            investigation_window_seconds=investigation_window_seconds,
        )
        for d in scenario_dirs
    ]
    validate_dataset(records)

    output_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = output_dir / "curated_incidents.jsonl"
    manifest_path = output_dir / "dataset_manifest.json"

    jsonl_text = "\n".join(rec.model_dump_json() for rec in records) + "\n"
    jsonl_bytes = jsonl_text.encode("utf-8")
    jsonl_path.write_bytes(jsonl_bytes)

    manifest = build_manifest(
        records,
        incidents_root=incidents_root,
        dataset_jsonl_path=jsonl_path,
        dataset_jsonl_sha256=sha256_bytes(jsonl_bytes),
        generated_at=generated_at or datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc),
    )
    manifest_bytes = (manifest.model_dump_json(indent=2) + "\n").encode("utf-8")
    manifest_path.write_bytes(manifest_bytes)

    if not verify_manifest(manifest_path, jsonl_path, incidents_root):
        raise RuntimeError("Manifest verification failed immediately after build")

    return jsonl_path, manifest_path, records, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Build canonical AEGIS ML v1.0 incident dataset.")
    parser.add_argument("--incidents-root", type=Path, default=Path("data/incidents"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/ml"))
    parser.add_argument(
        "--mode",
        choices=[m.value for m in ExtractionMode],
        default=ExtractionMode.ALERT_TIME.value,
    )
    parser.add_argument("--investigation-window-seconds", type=int, default=300)
    args = parser.parse_args()

    jsonl_path, manifest_path, records, manifest = build_dataset(
        incidents_root=args.incidents_root,
        output_dir=args.output_dir,
        extraction_mode=ExtractionMode(args.mode),
        investigation_window_seconds=args.investigation_window_seconds,
    )
    print(f"Built {len(records)} records -> {jsonl_path}")
    print(f"Manifest -> {manifest_path} (sha256={manifest.dataset_jsonl_sha256})")


if __name__ == "__main__":
    main()
