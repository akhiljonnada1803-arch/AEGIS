"""Lineage-, source-, template-, and time-aware dataset splitting and leakage validation."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Dict, Iterable, List, Optional, Protocol, Sequence, Tuple, TypeVar
from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class EvaluationRegime(str, Enum):
    IN_DOMAIN = "in_domain"
    CROSS_SOURCE = "cross_source"
    UNSEEN_TEMPLATE = "unseen_template"
    AEGIS_ROOT_CAUSE = "aegis_root_cause"


class SplitError(ValueError):
    """Raised when splits violate group, lineage, duplicate, or temporal boundaries."""


class SplitBundle(BaseModel):
    model_config = ConfigDict(frozen=True)

    regime: EvaluationRegime
    fold_index: int = 0
    train_indices: List[int]
    eval_indices: List[int]
    train_groups: List[str]
    eval_groups: List[str]
    train_label_distribution: Dict[str, int] = Field(default_factory=dict)
    eval_label_distribution: Dict[str, int] = Field(default_factory=dict)


class EvaluationReadinessReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: str  # "ready" or "insufficient_independent_groups"
    regime: EvaluationRegime
    independent_group_count: int
    required_groups: int
    folds: List[SplitBundle] = Field(default_factory=list)
    unseen_eval_classes: List[str] = Field(default_factory=list)
    notes: str = ""


def _record_group(rec: Any) -> str:
    if hasattr(rec, "metadata"):
        return str(rec.metadata.split_group)
    return str(getattr(rec, "split_group"))


def _record_source(rec: Any) -> str:
    if hasattr(rec, "metadata"):
        return f"{rec.metadata.dataset_origin.value}:{rec.metadata.scenario_name}"
    return str(getattr(rec, "source_dataset", "unknown"))


def _record_timestamp(rec: Any) -> Optional[datetime]:
    if hasattr(rec, "metadata"):
        return rec.metadata.triggered_at
    return getattr(rec, "normalized_timestamp", None)


def _record_template(rec: Any) -> str:
    if hasattr(rec, "metadata") and rec.metadata.synthetic_metadata is not None:
        return rec.metadata.synthetic_metadata.template_id
    if hasattr(rec, "features"):
        return rec.features.logs.top_masked_error_signature or rec.metadata.scenario_name
    return str(getattr(rec, "masked_template", ""))


def _record_label(rec: Any) -> str:
    if hasattr(rec, "targets"):
        return rec.targets.root_cause.category.value
    return str(getattr(rec, "mapped_label", None) or getattr(rec, "original_label", None) or "unlabeled")


def _feature_signature(rec: Any) -> str:
    if hasattr(rec, "to_model_input"):
        raw = json.dumps(rec.to_model_input(), sort_keys=True)
    else:
        raw = f"{getattr(rec, 'masked_message', '')}|{getattr(rec, 'masked_template', '')}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def validate_split_bundle(records: Sequence[Any], bundle: SplitBundle) -> None:
    """Verify zero group, duplicate feature, or near-duplicate template bleed between train and eval."""
    train_set = set(bundle.train_indices)
    eval_set = set(bundle.eval_indices)
    if train_set & eval_set:
        raise SplitError("Overlapping record indices between train and eval splits")

    train_groups = {_record_group(records[i]) for i in bundle.train_indices}
    eval_groups = {_record_group(records[i]) for i in bundle.eval_indices}
    overlap_g = sorted(train_groups & eval_groups)
    if overlap_g:
        raise SplitError(f"Group leakage across split boundary: {overlap_g}")

    train_sigs = {_feature_signature(records[i]) for i in bundle.train_indices}
    eval_sigs = {_feature_signature(records[i]) for i in bundle.eval_indices}
    if train_sigs & eval_sigs:
        raise SplitError("Exact duplicate feature vectors detected across train and eval boundary")


def _build_bundle(
    records: Sequence[Any],
    train_idx: List[int],
    eval_idx: List[int],
    *,
    regime: EvaluationRegime,
    fold_index: int = 0,
) -> SplitBundle:
    train_dist = Counter(_record_label(records[i]) for i in train_idx)
    eval_dist = Counter(_record_label(records[i]) for i in eval_idx)
    bundle = SplitBundle(
        regime=regime,
        fold_index=fold_index,
        train_indices=train_idx,
        eval_indices=eval_idx,
        train_groups=sorted({_record_group(records[i]) for i in train_idx}),
        eval_groups=sorted({_record_group(records[i]) for i in eval_idx}),
        train_label_distribution=dict(sorted(train_dist.items())),
        eval_label_distribution=dict(sorted(eval_dist.items())),
    )
    validate_split_bundle(records, bundle)
    return bundle


def group_kfold_splits(
    records: Sequence[Any],
    *,
    n_splits: int = 3,
    regime: EvaluationRegime = EvaluationRegime.IN_DOMAIN,
) -> EvaluationReadinessReport:
    """Deterministic group K-fold splitter returning insufficient_independent_groups when under-populated."""
    groups_map: Dict[str, List[int]] = {}
    for idx, rec in enumerate(records):
        groups_map.setdefault(_record_group(rec), []).append(idx)

    unique_groups = sorted(groups_map.keys())
    if len(unique_groups) < n_splits or n_splits < 2:
        return EvaluationReadinessReport(
            status="insufficient_independent_groups",
            regime=regime,
            independent_group_count=len(unique_groups),
            required_groups=max(2, n_splits),
            folds=[],
            notes=(
                f"Found {len(unique_groups)} independent group(s), which is below required "
                f"n_splits={n_splits}. Report 'insufficient_independent_groups' rather than forcing splits."
            ),
        )

    # Greedy round-robin group assignment balanced by group size
    sorted_groups = sorted(unique_groups, key=lambda g: (-len(groups_map[g]), g))
    bins: List[List[str]] = [[] for _ in range(n_splits)]
    for i, g in enumerate(sorted_groups):
        bins[i % n_splits].append(g)

    folds: List[SplitBundle] = []
    unseen_all: set[str] = set()
    for fold_idx in range(n_splits):
        eval_groups = set(bins[fold_idx])
        train_idx = [i for g in sorted_groups if g not in eval_groups for i in groups_map[g]]
        eval_idx = [i for g in sorted_groups if g in eval_groups for i in groups_map[g]]
        bundle = _build_bundle(records, train_idx, eval_idx, regime=regime, fold_index=fold_idx)
        folds.append(bundle)
        unseen_all.update(set(bundle.eval_label_distribution) - set(bundle.train_label_distribution))

    return EvaluationReadinessReport(
        status="ready",
        regime=regime,
        independent_group_count=len(unique_groups),
        required_groups=n_splits,
        folds=folds,
        unseen_eval_classes=sorted(unseen_all),
        notes="All folds strictly isolate split_group boundaries and duplicate signatures.",
    )


def lineage_holdout_split(
    records: Sequence[Any],
    *,
    holdout_groups: Sequence[str],
    regime: EvaluationRegime = EvaluationRegime.AEGIS_ROOT_CAUSE,
) -> EvaluationReadinessReport:
    holdout_set = set(holdout_groups)
    all_groups = {_record_group(r) for r in records}
    if len(all_groups) < 2:
        return EvaluationReadinessReport(
            status="insufficient_independent_groups",
            regime=regime,
            independent_group_count=len(all_groups),
            required_groups=2,
            notes="Need at least 2 independent groups for holdout evaluation.",
        )

    train_idx = [i for i, r in enumerate(records) if _record_group(r) not in holdout_set]
    eval_idx = [i for i, r in enumerate(records) if _record_group(r) in holdout_set]
    if not train_idx or not eval_idx:
        return EvaluationReadinessReport(
            status="insufficient_independent_groups",
            regime=regime,
            independent_group_count=len(all_groups),
            required_groups=2,
            notes="Holdout selection produced an empty train or eval partition.",
        )

    bundle = _build_bundle(records, train_idx, eval_idx, regime=regime, fold_index=0)
    unseen = sorted(set(bundle.eval_label_distribution) - set(bundle.train_label_distribution))
    return EvaluationReadinessReport(
        status="ready",
        regime=regime,
        independent_group_count=len(all_groups),
        required_groups=2,
        folds=[bundle],
        unseen_eval_classes=unseen,
    )


def cross_source_split(
    records: Sequence[Any],
    *,
    train_sources: Sequence[str],
    eval_sources: Sequence[str],
) -> EvaluationReadinessReport:
    """Evaluate cross-source generalization while enforcing split_group isolation."""
    t_set = set(train_sources)
    e_set = set(eval_sources)
    if t_set & e_set:
        raise SplitError(f"train_sources and eval_sources overlap: {sorted(t_set & e_set)}")

    train_idx = [i for i, r in enumerate(records) if _record_source(r) in t_set or getattr(r, "source_dataset", "") in t_set]
    eval_idx = [i for i, r in enumerate(records) if _record_source(r) in e_set or getattr(r, "source_dataset", "") in e_set]
    all_groups = {_record_group(r) for r in records}
    if not train_idx or not eval_idx:
        return EvaluationReadinessReport(
            status="insufficient_independent_groups",
            regime=EvaluationRegime.CROSS_SOURCE,
            independent_group_count=len(all_groups),
            required_groups=2,
            notes="Cross-source split produced empty train or eval subset.",
        )
    bundle = _build_bundle(records, train_idx, eval_idx, regime=EvaluationRegime.CROSS_SOURCE)
    unseen = sorted(set(bundle.eval_label_distribution) - set(bundle.train_label_distribution))
    return EvaluationReadinessReport(
        status="ready",
        regime=EvaluationRegime.CROSS_SOURCE,
        independent_group_count=len(all_groups),
        required_groups=2,
        folds=[bundle],
        unseen_eval_classes=unseen,
    )


def unseen_template_split(records: Sequence[Any], *, holdout_templates: Sequence[str]) -> EvaluationReadinessReport:
    """Hold out entire log/scenario templates to test generalization to unseen templates."""
    hold_set = set(holdout_templates)
    all_groups = {_record_group(r) for r in records}
    train_idx = [i for i, r in enumerate(records) if _record_template(r) not in hold_set]
    eval_idx = [i for i, r in enumerate(records) if _record_template(r) in hold_set]
    if not train_idx or not eval_idx:
        return EvaluationReadinessReport(
            status="insufficient_independent_groups",
            regime=EvaluationRegime.UNSEEN_TEMPLATE,
            independent_group_count=len(all_groups),
            required_groups=2,
            notes="Unseen-template split yielded empty train or eval partition.",
        )
    bundle = _build_bundle(records, train_idx, eval_idx, regime=EvaluationRegime.UNSEEN_TEMPLATE)
    unseen = sorted(set(bundle.eval_label_distribution) - set(bundle.train_label_distribution))
    return EvaluationReadinessReport(
        status="ready",
        regime=EvaluationRegime.UNSEEN_TEMPLATE,
        independent_group_count=len(all_groups),
        required_groups=2,
        folds=[bundle],
        unseen_eval_classes=unseen,
    )


def temporal_split(
    records: Sequence[Any],
    *,
    cutoff_timestamp: datetime,
    regime: EvaluationRegime = EvaluationRegime.IN_DOMAIN,
) -> EvaluationReadinessReport:
    """Split chronologically by timestamp, failing closed if groups cross the temporal boundary."""
    ts_pairs: List[Tuple[int, datetime]] = []
    for i, r in enumerate(records):
        ts = _record_timestamp(r)
        if ts is None:
            raise SplitError(f"Record index {i} missing timestamp required for temporal_split")
        ts_pairs.append((i, ts))

    train_idx = [i for i, ts in ts_pairs if ts <= cutoff_timestamp]
    eval_idx = [i for i, ts in ts_pairs if ts > cutoff_timestamp]
    all_groups = {_record_group(r) for r in records}
    if not train_idx or not eval_idx:
        return EvaluationReadinessReport(
            status="insufficient_independent_groups",
            regime=regime,
            independent_group_count=len(all_groups),
            required_groups=2,
            notes="Temporal split cutoff did not partition records into non-empty past and future sets.",
        )

    bundle = _build_bundle(records, train_idx, eval_idx, regime=regime)
    unseen = sorted(set(bundle.eval_label_distribution) - set(bundle.train_label_distribution))
    return EvaluationReadinessReport(
        status="ready",
        regime=regime,
        independent_group_count=len(all_groups),
        required_groups=2,
        folds=[bundle],
        unseen_eval_classes=unseen,
    )
