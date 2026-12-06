"""Dataset lineage manifest generation and verification for AEGIS ML v1.0."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field

from ml.extractors import sha256_file
from ml.schema import (
    CanonicalIncidentRecord,
    LabelTier,
    RecommendedActionCategory,
    RootCauseCategory,
)


class ScenarioInputFingerprints(BaseModel):
    model_config = ConfigDict(frozen=True)

    scenario_name: str
    incident_id: str
    lineage_id: str
    split_group: str
    grouping_rationale: str
    files_sha256: Dict[str, str]
    excluded_artifacts_present: List[str]
    missing_optional_files: List[str]


class DatasetManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    manifest_version: str = "1.0.0"
    schema_version: str
    extractor_version: str
    extraction_mode: str
    generated_at: str
    record_count: int
    dataset_jsonl_path: str
    dataset_jsonl_sha256: str
    scenarios: List[ScenarioInputFingerprints]
    lineage_groups: Dict[str, List[str]] = Field(default_factory=dict)
    root_cause_distribution: Dict[str, int] = Field(default_factory=dict)
    recommended_action_distribution: Dict[str, int] = Field(default_factory=dict)
    label_tier_distribution: Dict[str, int] = Field(default_factory=dict)
    zero_example_root_cause_classes: List[str] = Field(default_factory=list)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_manifest(
    records: List[CanonicalIncidentRecord],
    *,
    incidents_root: Path,
    dataset_jsonl_path: Path,
    dataset_jsonl_sha256: str,
    generated_at: Optional[datetime] = None,
) -> DatasetManifest:
    """Create a complete reproducible lineage manifest for a built canonical dataset."""
    ts_str = (generated_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    scenarios: List[ScenarioInputFingerprints] = []
    lineage_groups: Dict[str, List[str]] = {}
    rc_counts: Counter[str] = Counter()
    ra_counts: Counter[str] = Counter()
    tier_counts: Counter[str] = Counter()

    for rec in sorted(records, key=lambda r: r.metadata.scenario_name):
        sname = rec.metadata.scenario_name
        sdir = incidents_root / sname
        files_sha: Dict[str, str] = {}
        missing_opt: List[str] = []
        excluded_present: List[str] = []

        for fn in ("alert.json", "app.log", "metrics.csv", "deploys.json", "outcomes.json"):
            fp = sdir / fn
            if fp.exists():
                files_sha[fn] = sha256_file(fp)
            else:
                missing_opt.append(fn)

        for ex in rec.metadata.excluded_artifacts:
            if (sdir / ex).exists():
                excluded_present.append(ex)

        scenarios.append(
            ScenarioInputFingerprints(
                scenario_name=sname,
                incident_id=rec.metadata.incident_id,
                lineage_id=rec.metadata.lineage_id,
                split_group=rec.metadata.split_group,
                grouping_rationale=rec.metadata.grouping_rationale,
                files_sha256=files_sha,
                excluded_artifacts_present=sorted(excluded_present),
                missing_optional_files=sorted(missing_opt),
            )
        )
        lineage_groups.setdefault(rec.metadata.split_group, []).append(sname)
        rc_counts[rec.targets.root_cause.category.value] += 1
        ra_counts[rec.targets.recommended_action.action.value] += 1
        tier_counts[rec.targets.root_cause.governance.label_tier.value] += 1

    rc_full = {c.value: rc_counts.get(c.value, 0) for c in RootCauseCategory}
    ra_full = {a.value: ra_counts.get(a.value, 0) for a in RecommendedActionCategory}
    tier_full = {t.value: tier_counts.get(t.value, 0) for t in LabelTier}
    zero_classes = [k for k, v in rc_full.items() if v == 0]

    sample_meta = records[0].metadata if records else None
    return DatasetManifest(
        schema_version=sample_meta.schema_version if sample_meta else "1.1.0",
        extractor_version="ml-v1.0",
        extraction_mode=sample_meta.extraction_mode.value if sample_meta else "alert_time",
        generated_at=ts_str,
        record_count=len(records),
        dataset_jsonl_path=dataset_jsonl_path.as_posix(),
        dataset_jsonl_sha256=dataset_jsonl_sha256,
        scenarios=scenarios,
        lineage_groups={k: sorted(v) for k, v in sorted(lineage_groups.items())},
        root_cause_distribution=rc_full,
        recommended_action_distribution=ra_full,
        label_tier_distribution=tier_full,
        zero_example_root_cause_classes=zero_classes,
    )


def verify_manifest(manifest_path: Path, dataset_jsonl_path: Path, incidents_root: Path) -> bool:
    """Verify SHA-256 dataset digest and every recorded scenario input file hash."""
    manifest = DatasetManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    if not dataset_jsonl_path.exists():
        return False
    actual_ds_sha = sha256_file(dataset_jsonl_path)
    if actual_ds_sha != manifest.dataset_jsonl_sha256:
        return False

    lines = [ln for ln in dataset_jsonl_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(lines) != manifest.record_count:
        return False

    for sc in manifest.scenarios:
        sdir = incidents_root / sc.scenario_name
        for fn, expected_sha in sc.files_sha256.items():
            fp = sdir / fn
            if not fp.exists() or sha256_file(fp) != expected_sha:
                return False
        # Ensure json loads validly
        json.loads(lines[0])
    return True


class SyntheticRecordChecksum(BaseModel):
    model_config = ConfigDict(frozen=True)

    incident_id: str
    template_id: str
    seed: int
    lineage_id: str
    split_group: str
    record_sha256: str
    feature_projection_sha256: str
    missing_modalities: List[str] = Field(default_factory=list)


class SyntheticManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    manifest_version: str = "1.0.0"
    schema_version: str
    extractor_version: str
    generator_name: str
    generator_version: str
    master_seed: int
    config: Dict[str, object] = Field(default_factory=dict)
    extraction_mode: str
    generated_at: str
    record_count: int
    dataset_jsonl_path: str
    dataset_jsonl_sha256: str
    records: List[SyntheticRecordChecksum] = Field(default_factory=list)
    template_distribution: Dict[str, int] = Field(default_factory=dict)
    root_cause_distribution: Dict[str, int] = Field(default_factory=dict)
    recommended_action_distribution: Dict[str, int] = Field(default_factory=dict)
    label_tier_distribution: Dict[str, int] = Field(default_factory=dict)
    lineage_groups: Dict[str, List[str]] = Field(default_factory=dict)
    split_groups: Dict[str, List[str]] = Field(default_factory=dict)
    missing_data_statistics: Dict[str, int] = Field(default_factory=dict)
    validation_failures: int = 0
    reproducibility_info: Dict[str, object] = Field(default_factory=dict)


def build_synthetic_manifest(
    records: List[CanonicalIncidentRecord],
    *,
    generator_name: str,
    generator_version: str,
    master_seed: int,
    config: Dict[str, object],
    dataset_jsonl_path: Path,
    dataset_jsonl_sha256: str,
    validation_failures: int = 0,
    generated_at: Optional[datetime] = None,
) -> SyntheticManifest:
    ts_str = (generated_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    rec_checksums: List[SyntheticRecordChecksum] = []
    tmpl_counts: Counter[str] = Counter()
    rc_counts: Counter[str] = Counter()
    ra_counts: Counter[str] = Counter()
    tier_counts: Counter[str] = Counter()
    lineage_groups: Dict[str, List[str]] = {}
    split_groups: Dict[str, List[str]] = {}
    missing_counts: Counter[str] = Counter({"app.log": 0, "metrics.csv": 0, "deploys.json": 0})

    for rec in records:
        sm = rec.metadata.synthetic_metadata
        tmpl_id = sm.template_id if sm else "unknown"
        rec_seed = sm.seed if sm else master_seed
        missing_mods = list(sm.missing_modalities) if sm else []
        for mod in missing_mods:
            missing_counts[mod] += 1

        rec_sha = sha256_bytes(rec.model_dump_json().encode("utf-8"))
        feat_sha = sha256_bytes(json.dumps(rec.to_model_input(), sort_keys=True).encode("utf-8"))

        rec_checksums.append(
            SyntheticRecordChecksum(
                incident_id=rec.metadata.incident_id,
                template_id=tmpl_id,
                seed=rec_seed,
                lineage_id=rec.metadata.lineage_id,
                split_group=rec.metadata.split_group,
                record_sha256=rec_sha,
                feature_projection_sha256=feat_sha,
                missing_modalities=missing_mods,
            )
        )
        tmpl_counts[tmpl_id] += 1
        rc_counts[rec.targets.root_cause.category.value] += 1
        ra_counts[rec.targets.recommended_action.action.value] += 1
        tier_counts[rec.targets.root_cause.governance.label_tier.value] += 1
        lineage_groups.setdefault(rec.metadata.lineage_id, []).append(rec.metadata.incident_id)
        split_groups.setdefault(rec.metadata.split_group, []).append(rec.metadata.incident_id)

    rc_full = {c.value: rc_counts.get(c.value, 0) for c in RootCauseCategory}
    ra_full = {a.value: ra_counts.get(a.value, 0) for a in RecommendedActionCategory}
    tier_full = {t.value: tier_counts.get(t.value, 0) for t in LabelTier}
    sample_meta = records[0].metadata if records else None

    return SyntheticManifest(
        schema_version=sample_meta.schema_version if sample_meta else "1.1.0",
        extractor_version="ml-v1.0",
        generator_name=generator_name,
        generator_version=generator_version,
        master_seed=master_seed,
        config=config,
        extraction_mode=sample_meta.extraction_mode.value if sample_meta else "alert_time",
        generated_at=ts_str,
        record_count=len(records),
        dataset_jsonl_path=dataset_jsonl_path.as_posix(),
        dataset_jsonl_sha256=dataset_jsonl_sha256,
        records=rec_checksums,
        template_distribution=dict(sorted(tmpl_counts.items())),
        root_cause_distribution=rc_full,
        recommended_action_distribution=ra_full,
        label_tier_distribution=tier_full,
        lineage_groups={k: sorted(v) for k, v in sorted(lineage_groups.items())},
        split_groups={k: sorted(v) for k, v in sorted(split_groups.items())},
        missing_data_statistics=dict(sorted(missing_counts.items())),
        validation_failures=validation_failures,
        reproducibility_info={
            "deterministic": True,
            "master_seed": master_seed,
            "note": "Identical master_seed and config yield byte-identical JSONL output.",
        },
    )


def verify_synthetic_manifest(manifest_path: Path, dataset_jsonl_path: Path) -> bool:
    """Verify synthetic JSONL digest, line count, and every per-record SHA-256 digest."""
    manifest = SyntheticManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    if not dataset_jsonl_path.exists():
        return False
    if sha256_file(dataset_jsonl_path) != manifest.dataset_jsonl_sha256:
        return False

    lines = [ln for ln in dataset_jsonl_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(lines) != manifest.record_count or len(manifest.records) != manifest.record_count:
        return False

    for line, expected in zip(lines, manifest.records):
        rec = CanonicalIncidentRecord.model_validate_json(line)
        if rec.metadata.incident_id != expected.incident_id:
            return False
        if sha256_bytes(line.encode("utf-8")) != expected.record_sha256:
            return False
        feat_sha = sha256_bytes(json.dumps(rec.to_model_input(), sort_keys=True).encode("utf-8"))
        if feat_sha != expected.feature_projection_sha256:
            return False
    return True
