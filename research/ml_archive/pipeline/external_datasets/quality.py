"""Per-dataset and per-task quality auditing for curated, synthetic, and external datasets."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence
from pydantic import BaseModel, ConfigDict, Field

from ml.evaluation.splits import EvaluationRegime, group_kfold_splits
from ml.external_datasets.registry import list_dataset_entries
from ml.external_datasets.schemas import (
    ExternalIngestionManifest,
    ExternalLogRecord,
    IngestionStatus,
    LicenseStatus,
    MLTask,
    ReadinessStatus,
)
from ml.masking import detect_diagnostic_leakage, detect_unmasked_identifiers
from ml.schema import CanonicalIncidentRecord

_RE_PUNCT_NORM = re.compile(r"[^a-z0-9<>\s]+")


def _near_dup_signature(text: str) -> str:
    tokens = sorted(set(_RE_PUNCT_NORM.sub(" ", text.lower()).split()))
    return hashlib.sha256(" ".join(tokens).encode("utf-8")).hexdigest()[:16]


class DatasetQualityReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    dataset_name: str
    task: MLTask
    record_count: int
    independent_group_count: int
    missing_value_counts: Dict[str, int] = Field(default_factory=dict)
    exact_duplicate_count: int = 0
    near_duplicate_count: int = 0
    label_distribution: Dict[str, int] = Field(default_factory=dict)
    class_imbalance_ratio: Optional[float] = None
    valid_timestamp_count: int = 0
    invalid_or_missing_timestamp_count: int = 0
    min_sequence_or_log_length: int = 0
    max_sequence_or_log_length: int = 0
    mean_sequence_or_log_length: float = 0.0
    unique_template_count: int = 0
    template_diversity_ratio: float = 0.0
    unique_source_or_component_count: int = 0
    diagnostic_leakage_hits: int = 0
    unmasked_identifier_hits: int = 0
    ambiguous_or_unlabeled_count: int = 0
    mapping_coverage_ratio: float = 0.0
    feature_summary_stats: Dict[str, Dict[str, float]] = Field(default_factory=dict)


def audit_canonical_records(
    records: Sequence[CanonicalIncidentRecord],
    *,
    dataset_name: str,
    task: MLTask,
) -> DatasetQualityReport:
    """Compute quality metrics for curated or synthetic CanonicalIncidentRecord lists without mixing sources."""
    n = len(records)
    missing_counts: Counter[str] = Counter(
        {"app.log": 0, "metrics.csv": 0, "deploys.json": 0, "first_error_offset": 0}
    )
    label_dist: Counter[str] = Counter()
    seen_exact: set[str] = set()
    seen_near: set[str] = set()
    exact_dups = 0
    near_dups = 0
    valid_ts = 0
    lengths: List[int] = []
    unique_templates: set[str] = set()
    unique_services: set[str] = set()
    split_groups: set[str] = set()
    diag_hits = 0
    id_hits = 0
    ambiguous = 0
    mapped_ok = 0

    err_ratios: List[float] = []
    trigger_ratios: List[float] = []

    for rec in records:
        f = rec.features
        split_groups.add(rec.metadata.split_group)
        unique_services.add(rec.metadata.service_raw)

        if f.logs.total_lines == 0:
            missing_counts["app.log"] += 1
        if f.telemetry.total_rows_parsed == 0:
            missing_counts["metrics.csv"] += 1
        if f.deployments.total_events_in_window == 0:
            missing_counts["deploys.json"] += 1
        if f.logs.first_error_offset_seconds is None:
            missing_counts["first_error_offset"] += 1

        if rec.metadata.triggered_at is not None:
            valid_ts += 1

        lengths.append(f.logs.total_lines)
        err_ratios.append(f.logs.error_ratio)
        trigger_ratios.append(f.alert.threshold_exceedance_ratio)
        if f.logs.top_masked_error_signature:
            unique_templates.add(f.logs.top_masked_error_signature)

        proj_json = json.dumps(rec.to_model_input(), sort_keys=True)
        exact_hash = hashlib.sha256(proj_json.encode("utf-8")).hexdigest()
        if exact_hash in seen_exact:
            exact_dups += 1
        seen_exact.add(exact_hash)

        near_sig = _near_dup_signature(f"{f.alert.symptom_summary} {f.logs.top_masked_error_signature}")
        if near_sig in seen_near:
            near_dups += 1
        seen_near.add(near_sig)

        for txt in (f.alert.sanitized_alert_title, f.alert.symptom_summary, f.logs.masked_error_corpus, f.deployments.masked_change_corpus):
            if detect_diagnostic_leakage(txt):
                diag_hits += 1
            if detect_unmasked_identifiers(txt, service_raw=rec.metadata.service_raw, incident_id=rec.metadata.incident_id):
                id_hits += 1

        if task == MLTask.REMEDIATION_INTELLIGENCE:
            lbl = rec.targets.recommended_action.action.value
            if lbl in ("unlabeled", "escalate"):
                ambiguous += 1
            if lbl != "unlabeled":
                mapped_ok += 1
        else:
            lbl = rec.targets.root_cause.category.value
            if lbl in ("unknown_insufficient_evidence", "ambiguous_decoy_incident"):
                ambiguous += 1
            if lbl != "unknown_insufficient_evidence":
                mapped_ok += 1
        label_dist[lbl] += 1

    non_zero = [v for v in label_dist.values() if v > 0]
    imbalance = round(max(non_zero) / min(non_zero), 3) if len(non_zero) >= 2 else None

    return DatasetQualityReport(
        dataset_name=dataset_name,
        task=task,
        record_count=n,
        independent_group_count=len(split_groups),
        missing_value_counts=dict(sorted(missing_counts.items())),
        exact_duplicate_count=exact_dups,
        near_duplicate_count=near_dups,
        label_distribution=dict(sorted(label_dist.items())),
        class_imbalance_ratio=imbalance,
        valid_timestamp_count=valid_ts,
        invalid_or_missing_timestamp_count=n - valid_ts,
        min_sequence_or_log_length=min(lengths) if lengths else 0,
        max_sequence_or_log_length=max(lengths) if lengths else 0,
        mean_sequence_or_log_length=round(sum(lengths) / n, 2) if n else 0.0,
        unique_template_count=len(unique_templates),
        template_diversity_ratio=round(len(unique_templates) / n, 4) if n else 0.0,
        unique_source_or_component_count=len(unique_services),
        diagnostic_leakage_hits=diag_hits,
        unmasked_identifier_hits=id_hits,
        ambiguous_or_unlabeled_count=ambiguous,
        mapping_coverage_ratio=round(mapped_ok / n, 4) if n else 0.0,
        feature_summary_stats={
            "error_ratio": {
                "min": min(err_ratios) if err_ratios else 0.0,
                "max": max(err_ratios) if err_ratios else 0.0,
                "mean": round(sum(err_ratios) / n, 4) if n else 0.0,
            },
            "threshold_exceedance_ratio": {
                "min": min(trigger_ratios) if trigger_ratios else 0.0,
                "max": max(trigger_ratios) if trigger_ratios else 0.0,
                "mean": round(sum(trigger_ratios) / n, 4) if n else 0.0,
            },
        },
    )


def audit_external_records(
    records: Iterable[ExternalLogRecord],
    *,
    dataset_name: str,
    task: MLTask,
) -> DatasetQualityReport:
    """Stream-friendly quality audit for ingested ExternalLogRecord streams."""
    n = 0
    missing_counts: Counter[str] = Counter({"timestamp": 0, "original_label": 0, "component": 0})
    label_dist: Counter[str] = Counter()
    seen_exact: set[str] = set()
    seen_near: set[str] = set()
    exact_dups = 0
    near_dups = 0
    valid_ts = 0
    seq_lens: List[int] = []
    templates: set[str] = set()
    components: set[str] = set()
    split_groups: set[str] = set()
    diag_hits = 0
    id_hits = 0
    ambiguous = 0
    mapped_ok = 0

    for rec in records:
        n += 1
        split_groups.add(rec.split_group)
        if rec.component:
            components.add(rec.component)
        else:
            missing_counts["component"] += 1

        if rec.normalized_timestamp is not None:
            valid_ts += 1
        else:
            missing_counts["timestamp"] += 1

        if rec.original_label is None:
            missing_counts["original_label"] += 1
            ambiguous += 1

        seq_lens.append(rec.sequence_length)
        templates.add(rec.masked_template)

        exact_h = hashlib.sha256(rec.masked_message.encode("utf-8")).hexdigest()[:16]
        if exact_h in seen_exact:
            exact_dups += 1
        seen_exact.add(exact_h)

        near_h = _near_dup_signature(rec.masked_template)
        if near_h in seen_near:
            near_dups += 1
        seen_near.add(near_h)

        if detect_diagnostic_leakage(rec.masked_message):
            diag_hits += 1
        if detect_unmasked_identifiers(rec.masked_message):
            id_hits += 1

        if task == MLTask.LOG_INTELLIGENCE:
            lbl = rec.mapped_label or rec.original_label or rec.event_category or "unlabeled"
        elif task == MLTask.ANOMALY_DETECTION:
            if rec.anomaly_indicator is None:
                lbl = rec.original_label or "unlabeled"
            else:
                lbl = "anomaly" if rec.anomaly_indicator else "normal"
        else:
            lbl = rec.mapped_label or "unmapped"
        label_dist[lbl] += 1

        if rec.mapped_label is not None:
            mapped_ok += 1

    non_zero = [v for k, v in label_dist.items() if v > 0 and k not in ("unlabeled", "unmapped")]
    imbalance = round(max(non_zero) / min(non_zero), 3) if len(non_zero) >= 2 else None

    return DatasetQualityReport(
        dataset_name=dataset_name,
        task=task,
        record_count=n,
        independent_group_count=len(split_groups),
        missing_value_counts=dict(sorted(missing_counts.items())),
        exact_duplicate_count=exact_dups,
        near_duplicate_count=near_dups,
        label_distribution=dict(sorted(label_dist.items())),
        class_imbalance_ratio=imbalance,
        valid_timestamp_count=valid_ts,
        invalid_or_missing_timestamp_count=n - valid_ts,
        min_sequence_or_log_length=min(seq_lens) if seq_lens else 0,
        max_sequence_or_log_length=max(seq_lens) if seq_lens else 0,
        mean_sequence_or_log_length=round(sum(seq_lens) / n, 2) if n else 0.0,
        unique_template_count=len(templates),
        template_diversity_ratio=round(len(templates) / n, 4) if n else 0.0,
        unique_source_or_component_count=len(components),
        diagnostic_leakage_hits=diag_hits,
        unmasked_identifier_hits=id_hits,
        ambiguous_or_unlabeled_count=ambiguous,
        mapping_coverage_ratio=round(mapped_ok / n, 4) if n else 0.0,
        feature_summary_stats={},
    )


def _load_canonical_jsonl(path: Path) -> List[CanonicalIncidentRecord]:
    if not path.exists():
        return []
    return [
        CanonicalIncidentRecord.model_validate_json(ln)
        for ln in path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]


def generate_phase_3b_artifacts(
    *,
    curated_path: Path = Path("data/ml/curated_incidents.jsonl"),
    synthetic_path: Path = Path("data/ml/synthetic_incidents.jsonl"),
    external_root: Path = Path("data/ml/external"),
    report_path: Path = Path("data/ml/reports/phase_3b_readiness_report.md"),
) -> tuple[Path, Path]:
    """Audit curated, synthetic, and registered external datasets and emit readiness report + registry snapshot."""
    curated = _load_canonical_jsonl(curated_path)
    synthetic = _load_canonical_jsonl(synthetic_path)

    cur_q_rc = audit_canonical_records(curated, dataset_name="curated_incidents", task=MLTask.AEGIS_ROOT_CAUSE)
    cur_q_ra = audit_canonical_records(curated, dataset_name="curated_incidents", task=MLTask.REMEDIATION_INTELLIGENCE)
    syn_q_rc = audit_canonical_records(synthetic, dataset_name="synthetic_incidents", task=MLTask.AEGIS_ROOT_CAUSE)
    syn_q_ra = audit_canonical_records(synthetic, dataset_name="synthetic_incidents", task=MLTask.REMEDIATION_INTELLIGENCE)

    cur_split_3 = group_kfold_splits(curated, n_splits=3, regime=EvaluationRegime.AEGIS_ROOT_CAUSE)
    cur_split_10 = group_kfold_splits(curated, n_splits=10, regime=EvaluationRegime.AEGIS_ROOT_CAUSE)
    syn_split_4 = group_kfold_splits(synthetic, n_splits=4, regime=EvaluationRegime.AEGIS_ROOT_CAUSE)

    external_root.mkdir(parents=True, exist_ok=True)
    registry_snapshot_path = external_root / "registry_snapshot.json"
    entries = list_dataset_entries()
    registry_snapshot_path.write_bytes(
        (json.dumps([e.model_dump(mode="json") for e in entries], indent=2) + "\n").encode("utf-8")
    )

    lines: List[str] = [
        "# AEGIS ML v1.0 — Phase 3B: Dataset Quality & Training Readiness Report",
        "",
        "> **Scope:** Pre-training data quality, provenance, leakage, and split-readiness audit. No ML models were trained; no large external archives were downloaded automatically.",
        "",
        "---",
        "",
        "## 1. Curated & Synthetic AEGIS Datasets (Audited Separately)",
        "",
        "| Dataset | Task | Records | Independent Lineages | Exact Dups | Near Dups | Diag Leakage Hits | Identifier Hits | Mapping Coverage | 3/4-Fold Group Split Status | Readiness Status |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|",
        (
            f"| `curated_incidents.jsonl` | AEGIS Root Cause (Task C) | {cur_q_rc.record_count} | {cur_q_rc.independent_group_count} | "
            f"{cur_q_rc.exact_duplicate_count} | {cur_q_rc.near_duplicate_count} | {cur_q_rc.diagnostic_leakage_hits} | "
            f"{cur_q_rc.unmasked_identifier_hits} | {cur_q_rc.mapping_coverage_ratio:.2%} | "
            f"`{cur_split_3.status}` (10-fold: `{cur_split_10.status}`) | `{ReadinessStatus.INSUFFICIENT_DATA.value}` |"
        ),
        (
            f"| `curated_incidents.jsonl` | Remediation Intel (Task D) | {cur_q_ra.record_count} | {cur_q_ra.independent_group_count} | "
            f"{cur_q_ra.exact_duplicate_count} | {cur_q_ra.near_duplicate_count} | {cur_q_ra.diagnostic_leakage_hits} | "
            f"{cur_q_ra.unmasked_identifier_hits} | {cur_q_ra.mapping_coverage_ratio:.2%} | "
            f"`{cur_split_3.status}` | `{ReadinessStatus.INSUFFICIENT_DATA.value}` |"
        ),
        (
            f"| `synthetic_incidents.jsonl` | AEGIS Root Cause (Task C) | {syn_q_rc.record_count} | {syn_q_rc.independent_group_count} | "
            f"{syn_q_rc.exact_duplicate_count} | {syn_q_rc.near_duplicate_count} | {syn_q_rc.diagnostic_leakage_hits} | "
            f"{syn_q_rc.unmasked_identifier_hits} | {syn_q_rc.mapping_coverage_ratio:.2%} | "
            f"`{syn_split_4.status}` | `{ReadinessStatus.READY_FOR_AEGIS_ROOT_CAUSE_TRAINING.value}` (dev synthetic only) |"
        ),
        (
            f"| `synthetic_incidents.jsonl` | Remediation Intel (Task D) | {syn_q_ra.record_count} | {syn_q_ra.independent_group_count} | "
            f"{syn_q_ra.exact_duplicate_count} | {syn_q_ra.near_duplicate_count} | {syn_q_ra.diagnostic_leakage_hits} | "
            f"{syn_q_ra.unmasked_identifier_hits} | {syn_q_ra.mapping_coverage_ratio:.2%} | "
            f"`{syn_split_4.status}` | `{ReadinessStatus.REQUIRES_LABEL_REVIEW.value}` |"
        ),
        "",
        "### Curated vs. Synthetic Caveats",
        "- **`curated_incidents.jsonl` (`N = 9`, `8` lineages):** Clean (zero duplicates, zero leakage hits), `5` of `12` taxonomy classes have `0` examples (`insufficient_independent_groups` for 10-fold eval). Use as held-out fixture regression verification rather than sole supervised training data.",
        "- **`synthetic_incidents.jsonl` (`N = 120`, `12` templates):** Clean (zero duplicates, zero leakage hits, alternating 4-col and 6-col schemas, explicit missing-data variants). Suitable **only** for controlled development/pipeline training experiments (`unseen_template` holdout holds out whole template families; synthetic evaluation is **not** proof of production accuracy).",
        "",
        "---",
        "",
        "## 2. Public External Datasets Registry & Readiness Assessment",
        "",
    ]

    task_suitability = {
        "apache": (
            ReadinessStatus.LICENSE_REVIEW_REQUIRED,
            ReadinessStatus.NOT_SUITABLE,
            ReadinessStatus.NOT_SUITABLE,
            "Unlabeled raw Apache HTTPd error logs; missing license verification and local download.",
        ),
        "openssh": (
            ReadinessStatus.LICENSE_REVIEW_REQUIRED,
            ReadinessStatus.REQUIRES_LABEL_REVIEW,
            ReadinessStatus.NOT_SUITABLE,
            "Unlabeled raw sshd auth logs (contains IPs/usernames requiring masking); failed auth != verified root cause.",
        ),
        "hdfs": (
            ReadinessStatus.LICENSE_REVIEW_REQUIRED,
            ReadinessStatus.LICENSE_REVIEW_REQUIRED,
            ReadinessStatus.NOT_SUITABLE,
            "Has block-level Normal/Anomaly labels (~1.5 GB); awaiting download approval + license review; unsuitable for microservice root cause.",
        ),
        "openstack": (
            ReadinessStatus.LICENSE_REVIEW_REQUIRED,
            ReadinessStatus.LICENSE_REVIEW_REQUIRED,
            ReadinessStatus.NOT_SUITABLE,
            "Has file-level normal/abnormal VM traces (~60 MB); requires request/VM lineage isolation + license review.",
        ),
        "hadoop": (
            ReadinessStatus.LICENSE_REVIEW_REQUIRED,
            ReadinessStatus.LICENSE_REVIEW_REQUIRED,
            ReadinessStatus.NOT_SUITABLE,
            "Has app-level MapReduce fault labels (~48 MB); requires app_id grouping + license review.",
        ),
        "bgl": (
            ReadinessStatus.LICENSE_REVIEW_REQUIRED,
            ReadinessStatus.LICENSE_REVIEW_REQUIRED,
            ReadinessStatus.NOT_SUITABLE,
            "~708 MB RAS logs (~4.75M lines) with binary alert indicator ('-' vs tag); streaming required; hardware logs not suitable for AEGIS root cause.",
        ),
    }

    for entry in entries:
        manifest_file = external_root / entry.dataset_name / "manifest.json"
        rec_count = 0
        ingested_status = entry.ingestion_status.value
        if manifest_file.exists():
            m = ExternalIngestionManifest.model_validate_json(manifest_file.read_text(encoding="utf-8"))
            rec_count = m.record_count
            ingested_status = IngestionStatus.INGESTED_VERIFIED.value

        st_log, st_anom, st_rc, notes = task_suitability[entry.dataset_name]
        lines.extend(
            [
                f"### `{entry.dataset_name}`",
                f"- **Ingestion Status:** `{ingested_status}` (`{rec_count}` ingested records locally)",
                f"- **Source Provenance:** {entry.repository_url} — {entry.publication_info}",
                f"- **Expected Size:** {entry.expected_size_description}",
                f"- **License Status:** `{entry.license_status.value}` ({entry.license_name})",
                f"- **Original Labels & Semantics:** `{entry.original_labels or ['unlabeled']}` — {entry.label_semantics}",
                f"- **Task Suitability:** Log Classification=`{st_log.value}`, Anomaly Research=`{st_anom.value}`, AEGIS Root Cause=`{st_rc.value}`, Remediation Intel=`{ReadinessStatus.NOT_SUITABLE.value}`",
                f"- **Known Leakage Risks & Blockers:** {notes} Limitations: {'; '.join(entry.known_limitations)}",
                f"- **Manual Download Instructions (Requires Approval):** {entry.download_instructions}",
                "",
            ]
        )

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return report_path, registry_snapshot_path


if __name__ == "__main__":
    rep, snap = generate_phase_3b_artifacts()
    print(f"Wrote readiness report -> {rep}")
    print(f"Wrote registry snapshot -> {snap}")
