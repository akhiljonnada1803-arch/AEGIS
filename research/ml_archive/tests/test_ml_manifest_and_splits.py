from datetime import datetime, timezone
import hashlib
from pathlib import Path
import pytest

from ml.dataset_builder import build_dataset
from ml.manifest import build_manifest, verify_manifest
from ml.schema import RecommendedActionCategory, RootCauseCategory
from ml.validation import ValidationViolationError, validate_split_isolation
from tests.ml_tests.test_ml_schema import _sample_record


def test_split_isolation_rejects_shared_split_group_or_lineage() -> None:
    r1 = _sample_record()
    r2 = r1.model_copy(update={"metadata": r1.metadata.model_copy(update={"incident_id": "IR-002"})})

    with pytest.raises(ValidationViolationError, match="Split leakage detected"):
        validate_split_isolation([r1], [r2])


def test_split_isolation_allows_disjoint_lineage_despite_same_service() -> None:
    r1 = _sample_record()
    r2 = r1.model_copy(
        update={
            "metadata": r1.metadata.model_copy(
                update={
                    "incident_id": "IR-005",
                    "scenario_name": "decoy_deploy",
                    "lineage_id": "decoy_payment_validation",
                    "split_group": "lineage:decoy_payment_validation",
                    "service_raw": "checkout-api",
                }
            )
        }
    )
    validate_split_isolation([r1], [r2])


def test_manifest_detects_tampered_dataset(tmp_path: Path) -> None:
    rec = _sample_record()
    ds_path = tmp_path / "curated.jsonl"
    raw = rec.model_dump_json() + "\n"
    raw_bytes = raw.encode("utf-8")
    ds_path.write_bytes(raw_bytes)

    import hashlib
    ds_sha = hashlib.sha256(raw_bytes).hexdigest()
    manifest = build_manifest(
        [rec],
        incidents_root=Path("data/incidents"),
        dataset_jsonl_path=ds_path,
        dataset_jsonl_sha256=ds_sha,
    )
    m_path = tmp_path / "manifest.json"
    m_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    assert verify_manifest(m_path, ds_path, Path("data/incidents")) is True

    ds_path.write_text(raw + "\n# tampered\n", encoding="utf-8")
    assert verify_manifest(m_path, ds_path, Path("data/incidents")) is False


def test_end_to_end_nine_scenarios_reproducibility_and_grouping(tmp_path: Path) -> None:
    fixed_ts = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    out1 = tmp_path / "run1"
    out2 = tmp_path / "run2"

    j1, m1, recs1, man1 = build_dataset(output_dir=out1, generated_at=fixed_ts)
    j2, m2, recs2, man2 = build_dataset(output_dir=out2, generated_at=fixed_ts)

    assert len(recs1) == 9
    assert man1.record_count == 9
    assert j1.read_bytes() == j2.read_bytes()
    assert man1.dataset_jsonl_sha256 == man2.dataset_jsonl_sha256
    assert man1.model_dump(exclude={"dataset_jsonl_path"}) == man2.model_dump(exclude={"dataset_jsonl_path"})
    assert verify_manifest(m1, j1, Path("data/incidents")) is True

    by_name = {r.metadata.scenario_name: r for r in recs1}
    assert by_name["db_conn_leak"].metadata.split_group == by_name["db_conn_leak_repeat"].metadata.split_group
    assert by_name["bad_deploy"].metadata.split_group != by_name["decoy_deploy"].metadata.split_group
    assert by_name["bad_deploy"].metadata.split_group != by_name["stress_test_10k"].metadata.split_group
    assert by_name["retry_path"].metadata.split_group != by_name["db_conn_leak"].metadata.split_group

    assert by_name["stress_test_10k"].targets.root_cause.category == RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE
    assert by_name["stress_test_10k"].targets.recommended_action.action == RecommendedActionCategory.UNLABELED
    assert by_name["retry_path"].targets.root_cause.category == RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE

    with pytest.raises(ValidationViolationError, match="Split leakage detected"):
        validate_split_isolation([by_name["db_conn_leak"]], [by_name["db_conn_leak_repeat"]])
