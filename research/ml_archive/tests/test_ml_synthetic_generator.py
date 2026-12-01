from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import pytest

from ml.manifest import verify_synthetic_manifest
from ml.schema import (
    CanonicalIncidentRecord,
    DatasetOrigin,
    LabelTier,
    RecommendedActionCategory,
    RootCauseCategory,
    VerificationStatus,
)
from ml.synthetic_generator import SYNTHETIC_TEMPLATES, generate_synthetic_dataset
from ml.validation import (
    ValidationViolationError,
    validate_no_duplicates,
    validate_record,
    validate_split_isolation,
)


def test_01_deterministic_output_same_seed(tmp_path: Path) -> None:
    ts = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    j1, m1, recs1, man1 = generate_synthetic_dataset(
        master_seed=4242, variants_per_template=2, output_dir=tmp_path / "r1", generated_at=ts
    )
    j2, m2, recs2, man2 = generate_synthetic_dataset(
        master_seed=4242, variants_per_template=2, output_dir=tmp_path / "r2", generated_at=ts
    )
    assert j1.read_bytes() == j2.read_bytes()
    assert man1.dataset_jsonl_sha256 == man2.dataset_jsonl_sha256
    assert man1.model_dump(exclude={"dataset_jsonl_path"}) == man2.model_dump(exclude={"dataset_jsonl_path"})
    assert len(recs1) == len(recs2) == len(SYNTHETIC_TEMPLATES) * 2


def test_02_different_seeds_produce_controlled_variation(tmp_path: Path) -> None:
    _, _, r_a, _ = generate_synthetic_dataset(master_seed=1001, variants_per_template=2, output_dir=tmp_path / "a")
    _, _, r_b, _ = generate_synthetic_dataset(master_seed=9009, variants_per_template=2, output_dir=tmp_path / "b")
    assert r_a[0].to_model_input() != r_b[0].to_model_input()
    assert r_a[0].metadata.synthetic_metadata is not None
    assert r_b[0].metadata.synthetic_metadata is not None
    assert r_a[0].metadata.synthetic_metadata.seed != r_b[0].metadata.synthetic_metadata.seed


def test_03_canonical_schema_compatibility(tmp_path: Path) -> None:
    jsonl_path, _, records, _ = generate_synthetic_dataset(
        master_seed=2026, variants_per_template=2, output_dir=tmp_path
    )
    lines = [ln for ln in jsonl_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == len(records)
    for ln in lines:
        parsed = CanonicalIncidentRecord.model_validate_json(ln)
        validate_record(parsed)


def test_04_05_06_synthetic_provenance_tiers_and_label_separation(tmp_path: Path) -> None:
    _, _, records, _ = generate_synthetic_dataset(master_seed=2026, variants_per_template=2, output_dir=tmp_path)
    for rec in records:
        assert rec.metadata.dataset_origin == DatasetOrigin.SYNTHETIC_AUGMENTED
        sm = rec.metadata.synthetic_metadata
        assert sm is not None
        assert sm.generator_name == "aegis_synthetic_generator"
        assert sm.generator_version == "1.0.0"
        assert sm.template_id
        for gov in (rec.targets.root_cause.governance, rec.targets.recommended_action.governance):
            assert gov.label_tier in (LabelTier.SYNTHETIC_TEMPLATE, LabelTier.UNLABELED)
            assert gov.label_tier != LabelTier.CURATED_FIXTURE
            assert gov.label_tier != LabelTier.HUMAN_VERIFIED
            assert gov.verification_status != VerificationStatus.HUMAN_VERIFIED
        # Root-cause and action governance objects are distinct instances
        assert rec.targets.root_cause.governance is not rec.targets.recommended_action.governance


def test_07_unknown_and_ambiguous_governance_enforced(tmp_path: Path) -> None:
    _, _, records, _ = generate_synthetic_dataset(master_seed=2026, variants_per_template=3, output_dir=tmp_path)
    unknowns = [r for r in records if r.targets.root_cause.category == RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE]
    decoys = [r for r in records if r.targets.root_cause.category == RootCauseCategory.AMBIGUOUS_DECOY_INCIDENT]
    assert len(unknowns) >= 3
    assert len(decoys) >= 3
    for u in unknowns:
        assert u.targets.recommended_action.action in (
            RecommendedActionCategory.UNLABELED,
            RecommendedActionCategory.ESCALATE,
        )
    for d in decoys:
        assert d.targets.recommended_action.action in (
            RecommendedActionCategory.ESCALATE,
            RecommendedActionCategory.UNLABELED,
        )

    # Attempting to assign concrete remediation action to UNKNOWN_INSUFFICIENT_EVIDENCE fails closed
    bad = unknowns[0].model_copy(
        update={
            "targets": unknowns[0].targets.model_copy(
                update={
                    "recommended_action": unknowns[0].targets.recommended_action.model_copy(
                        update={"action": RecommendedActionCategory.ROLLBACK_DEPLOY}
                    )
                }
            )
        }
    )
    with pytest.raises(ValidationViolationError, match="UNKNOWN_INSUFFICIENT_EVIDENCE"):
        validate_record(bad)


def test_08_09_diagnostic_leakage_rejection_and_entity_masking(tmp_path: Path) -> None:
    _, _, records, _ = generate_synthetic_dataset(master_seed=2026, variants_per_template=2, output_dir=tmp_path)
    for rec in records:
        proj_str = json.dumps(rec.to_model_input())
        assert rec.metadata.service_raw not in proj_str
        assert rec.metadata.incident_id not in proj_str
        assert "root cause" not in proj_str.lower()

    leaked = records[0].model_copy(
        update={
            "features": records[0].features.model_copy(
                update={
                    "alert": records[0].features.alert.model_copy(
                        update={"symptom_summary": "Traced to CartService immediately following deployment DEPLOY-100."}
                    )
                }
            )
        }
    )
    with pytest.raises(ValidationViolationError, match="Diagnostic leakage"):
        validate_record(leaked)


def test_10_11_12_temporal_cutoff_telemetry_schemas_and_missing_data(tmp_path: Path) -> None:
    _, _, records, manifest = generate_synthetic_dataset(
        master_seed=2026, variants_per_template=4, output_dir=tmp_path
    )
    variants = {r.features.telemetry.csv_schema_variant for r in records}
    assert {"legacy_4col", "extended_6col", "missing"}.issubset(variants)
    assert manifest.missing_data_statistics["app.log"] > 0
    assert manifest.missing_data_statistics["metrics.csv"] > 0
    assert manifest.missing_data_statistics["deploys.json"] > 0
    for rec in records:
        # Post-trigger line ("post_trigger_probe") must be excluded at ALERT_TIME cutoff
        assert "post_trigger_probe" not in rec.features.logs.masked_error_corpus
        assert rec.features.logs.provenance.records_kept <= rec.features.logs.provenance.records_read


def test_13_14_15_duplicate_detection_lineage_and_split_isolation(tmp_path: Path) -> None:
    _, _, records, _ = generate_synthetic_dataset(master_seed=2026, variants_per_template=2, output_dir=tmp_path)
    dup = records[0].model_copy(
        update={"metadata": records[0].metadata.model_copy(update={"incident_id": "SYNTH-DUP-999"})}
    )
    with pytest.raises(ValidationViolationError, match="Duplicate model-input feature vector"):
        validate_no_duplicates([records[0], dup])

    same_tpl = [
        r for r in records if r.metadata.synthetic_metadata and r.metadata.synthetic_metadata.template_id == "tpl_bad_code_deploy_npe"
    ]
    assert len(same_tpl) == 2
    assert same_tpl[0].metadata.lineage_id == same_tpl[1].metadata.lineage_id
    assert same_tpl[0].metadata.split_group == same_tpl[1].metadata.split_group

    with pytest.raises(ValidationViolationError, match="Split leakage detected"):
        validate_split_isolation([same_tpl[0]], [same_tpl[1]])

    other_tpl = [
        r for r in records if r.metadata.synthetic_metadata and r.metadata.synthetic_metadata.template_id == "tpl_memory_exhaustion_heap"
    ]
    validate_split_isolation([same_tpl[0]], [other_tpl[0]])


def test_16_17_manifest_verification_and_tamper_detection(tmp_path: Path) -> None:
    jsonl_path, manifest_path, _, _ = generate_synthetic_dataset(
        master_seed=2026, variants_per_template=2, output_dir=tmp_path
    )
    assert verify_synthetic_manifest(manifest_path, jsonl_path) is True

    original = jsonl_path.read_bytes()
    jsonl_path.write_bytes(original + b"{\"tampered\": true}\n")
    assert verify_synthetic_manifest(manifest_path, jsonl_path) is False


def test_18_curated_dataset_unchanged_after_synthetic_generation(tmp_path: Path) -> None:
    curated_jsonl = Path("data/ml/curated_incidents.jsonl")
    curated_manifest = Path("data/ml/dataset_manifest.json")
    pre_jsonl = hashlib.sha256(curated_jsonl.read_bytes()).hexdigest()
    pre_man = hashlib.sha256(curated_manifest.read_bytes()).hexdigest()

    generate_synthetic_dataset(master_seed=20261201, variants_per_template=2, output_dir=tmp_path)

    assert hashlib.sha256(curated_jsonl.read_bytes()).hexdigest() == pre_jsonl
    assert hashlib.sha256(curated_manifest.read_bytes()).hexdigest() == pre_man
