from datetime import datetime, timezone
import pytest

from ml.schema import (
    LabelEvidenceSource,
    LabelGovernance,
    LabelTier,
    RecommendedActionCategory,
    RecommendedActionLabel,
    RootCauseCategory,
    RootCauseLabel,
    VerificationStatus,
)
from ml.validation import ValidationViolationError, validate_record
from tests.ml_tests.test_ml_schema import _sample_record


def test_rejects_root_cause_inferred_solely_from_outcomes_json() -> None:
    base = _sample_record()
    bad_targets = base.targets.model_copy(
        update={
            "root_cause": RootCauseLabel(
                category=RootCauseCategory.BAD_CODE_DEPLOYMENT,
                governance=LabelGovernance(
                    label_tier=LabelTier.CURATED_FIXTURE,
                    verification_status=VerificationStatus.CURATED_SPEC_REVIEWED,
                    supporting_sources=[
                        LabelEvidenceSource(
                            source_file="data/incidents/bad_deploy/outcomes.json",
                            source_sha256="d" * 64,
                            evidence_kind="remediation_outcome_rule",
                            excerpt="rollback_deploy recovered",
                        )
                    ],
                    rationale="Only inferred from outcomes.json",
                ),
            )
        }
    )
    bad_rec = base.model_copy(update={"targets": bad_targets})
    with pytest.raises(ValidationViolationError, match="remediation_outcome_rule"):
        validate_record(bad_rec)


def test_rejects_curated_fixture_marked_human_verified() -> None:
    base = _sample_record()
    bad_targets = base.targets.model_copy(
        update={
            "recommended_action": RecommendedActionLabel(
                action=RecommendedActionCategory.ROLLBACK_DEPLOY,
                requires_change_id_target=True,
                governance=LabelGovernance(
                    label_tier=LabelTier.HUMAN_VERIFIED,
                    verification_status=VerificationStatus.HUMAN_VERIFIED,
                    supporting_sources=[],
                    rationale="Falsely marked human verified",
                    reviewed_by="op",
                    reviewed_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
                ),
            )
        }
    )
    bad_rec = base.model_copy(update={"targets": bad_targets})
    with pytest.raises(ValidationViolationError, match="HUMAN_VERIFIED"):
        validate_record(bad_rec)


def test_allows_unknown_insufficient_evidence_without_inventing_labels() -> None:
    base = _sample_record()
    unk_targets = base.targets.model_copy(
        update={
            "root_cause": RootCauseLabel(
                category=RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE,
                governance=LabelGovernance(
                    label_tier=LabelTier.UNLABELED,
                    verification_status=VerificationStatus.UNVERIFIED,
                    supporting_sources=[],
                    rationale="Missing outcomes.json and ambiguous cause.",
                ),
            ),
            "recommended_action": RecommendedActionLabel(
                action=RecommendedActionCategory.UNLABELED,
                requires_change_id_target=False,
                governance=LabelGovernance(
                    label_tier=LabelTier.UNLABELED,
                    verification_status=VerificationStatus.UNVERIFIED,
                    supporting_sources=[],
                    rationale="Missing outcomes.json.",
                ),
            ),
        }
    )
    rec = base.model_copy(update={"targets": unk_targets})
    validate_record(rec)
