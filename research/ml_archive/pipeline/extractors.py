"""Source-specific data extractors and telemetry schema normalizers for AEGIS ML v1.0."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ml.masking import mask_entities, sanitize_alert
from ml.schema import (
    AlertFeatures,
    DeploymentFeatures,
    ExtractionMode,
    FeatureProvenance,
    LogFeatures,
    NormalizedMetricSummary,
    RawAlertAudit,
    TelemetryFeatures,
)

FORBIDDEN_FEATURE_ARTIFACTS = frozenset({"report.md", "escalation_summary.md", "memory.json", "outcomes.json"})

METRIC_UNIT_DEFAULTS: Dict[str, str] = {
    "error_rate_pct": "percent",
    "5xx_rate_pct": "percent",
    "http_403_rate_pct": "percent",
    "mem_used_pct": "percent",
    "cpu_pct": "percent",
    "latency_p99_ms": "milliseconds",
    "gc_pause_ms": "milliseconds",
    "request_rate_rpm": "rpm",
    "request_rate_rps": "rps",
    "auth_failure_rate_per_sec": "per_sec",
    "db_connections_active": "count",
    "active_ssh_sessions": "count",
}

METRIC_THRESHOLD_DEFAULTS: Dict[str, float] = {
    "error_rate_pct": 2.0,
    "5xx_rate_pct": 2.0,
    "http_403_rate_pct": 2.0,
    "db_connections_active": 9.0,
    "mem_used_pct": 85.0,
    "latency_p99_ms": 500.0,
    "auth_failure_rate_per_sec": 5.0,
}

_SEVERITY_RANK = {"P1": 1, "P2": 2, "P3": 3, "P4": 4}
_RISK_SCORE = {"low": 1, "medium": 2, "high": 3}
_RE_LINE_ISO_TS = re.compile(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)\b")


class ExtractionError(ValueError):
    """Raised when input files fail strict schema, timestamp, or numeric parsing."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _guard_not_forbidden(path: Path) -> None:
    if path.name.lower() in FORBIDDEN_FEATURE_ARTIFACTS:
        raise ExtractionError(f"Forbidden artifact referenced for feature extraction: {path.name}")


def parse_utc_timestamp(value: Any, *, field_name: str = "timestamp") -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ExtractionError(f"Missing or invalid {field_name}: {value!r}")
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ExtractionError(f"Unparseable ISO-8601 {field_name}: {value!r}") from exc
    if dt.tzinfo is None:
        raise ExtractionError(f"Timezone-naive {field_name} rejected: {value!r}")
    return dt.astimezone(timezone.utc)


def resolve_observation_cutoff(
    triggered_at: datetime,
    extraction_mode: ExtractionMode,
    *,
    investigation_window_seconds: int = 300,
) -> datetime:
    if extraction_mode == ExtractionMode.ALERT_TIME:
        return triggered_at
    if extraction_mode == ExtractionMode.INVESTIGATION_WINDOW:
        return triggered_at + timedelta(seconds=max(0, investigation_window_seconds))
    raise ExtractionError(f"Unsupported extraction_mode: {extraction_mode}")


def extract_alert(
    alert_path: Path,
    *,
    extraction_mode: ExtractionMode = ExtractionMode.ALERT_TIME,
    investigation_window_seconds: int = 300,
) -> Tuple[AlertFeatures, RawAlertAudit, Dict[str, Any]]:
    """Parse alert.json into model-safe AlertFeatures, quarantined RawAlertAudit, and alert metadata."""
    _guard_not_forbidden(alert_path)
    if not alert_path.exists():
        raise ExtractionError(f"Required alert.json missing at: {alert_path}")

    raw_bytes = alert_path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw_bytes)
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"Malformed JSON in {alert_path}: {exc}") from exc

    incident_id = str(data.get("incident_id", "")).strip()
    service = str(data.get("service", "")).strip()
    metric = str(data.get("metric", "")).strip()
    if not incident_id or not service or not metric:
        raise ExtractionError(f"Missing required alert fields in {alert_path}")

    try:
        value = float(data["value"])
        threshold = float(data["threshold"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ExtractionError(f"Invalid numeric value/threshold in {alert_path}: {exc}") from exc
    if math.isnan(value) or math.isnan(threshold) or math.isinf(value) or math.isinf(threshold):
        raise ExtractionError(f"Non-finite numeric value/threshold in {alert_path}")

    triggered_at = parse_utc_timestamp(data.get("triggered_at"), field_name="alert.triggered_at")
    cutoff = resolve_observation_cutoff(
        triggered_at,
        extraction_mode,
        investigation_window_seconds=investigation_window_seconds,
    )

    sev_raw = str(data.get("severity", "UNKNOWN")).strip().upper()
    sev_norm = sev_raw if sev_raw in ("P1", "P2", "P3", "P4") else "UNKNOWN"
    sev_rank = _SEVERITY_RANK.get(sev_norm, 99)

    raw_title = str(data.get("alert_name", "")).strip()
    raw_desc = str(data.get("description", "")).strip()
    sanitized = sanitize_alert(
        raw_title,
        raw_desc,
        service_name=service,
        incident_id=incident_id,
    )

    ratio = round(value / max(abs(threshold), 1e-6), 6)
    features = AlertFeatures(
        severity_norm=sev_norm,  # type: ignore[arg-type]
        severity_rank=sev_rank,
        trigger_metric_canonical=metric,
        trigger_value=value,
        trigger_threshold=threshold,
        threshold_exceedance_ratio=max(0.0, ratio),
        sanitized_alert_title=sanitized.sanitized_title,
        symptom_summary=sanitized.symptom_summary,
        provenance=FeatureProvenance(
            source_file=alert_path.as_posix(),
            source_sha256=sha256_file(alert_path),
            records_read=1,
            records_kept=1,
            masked_entity_types=sanitized.masked_entity_types,
            stripped_diagnostic_clauses=sanitized.stripped_diagnostic_clauses,
        ),
    )

    raw_audit = RawAlertAudit(
        raw_alert_name=raw_title,
        raw_description=raw_desc,
        detected_leakage_flags=sanitized.leakage_flags,
    )
    meta = {
        "incident_id": incident_id,
        "service": service,
        "metric": metric,
        "threshold": threshold,
        "triggered_at": triggered_at,
        "observation_cutoff": cutoff,
    }
    return features, raw_audit, meta


def extract_logs(
    log_path: Path,
    *,
    service_name: str,
    incident_id: str,
    triggered_at: datetime,
    observation_cutoff: datetime,
    extra_services: Optional[List[str]] = None,
) -> LogFeatures:
    """Extract cutoff-filtered, entity-masked log statistics and error templates."""
    _guard_not_forbidden(log_path)
    if not log_path.exists():
        return LogFeatures(
            total_lines=0,
            info_count=0,
            warn_count=0,
            error_count=0,
            critical_count=0,
            other_count=0,
            error_ratio=0.0,
            warn_or_higher_ratio=0.0,
            unique_masked_error_templates=0,
            top_masked_error_signature="",
            masked_error_corpus="",
            first_error_offset_seconds=None,
            has_pre_trigger_baseline=False,
            provenance=FeatureProvenance(
                source_file=log_path.as_posix(),
                source_sha256="0" * 64,
                records_read=0,
                records_kept=0,
                notes="Optional app.log missing.",
            ),
        )

    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    records_read = 0
    records_kept = 0
    info_count = warn_count = error_count = critical_count = other_count = 0
    first_error_dt: Optional[datetime] = None
    has_info_before_first_error = False
    error_counter: Counter[str] = Counter()
    masked_types: set[str] = set()
    current_ts: Optional[datetime] = None

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            continue
        records_read += 1

        ts_match = _RE_LINE_ISO_TS.match(stripped)
        if ts_match:
            current_ts = parse_utc_timestamp(ts_match.group(1), field_name="app.log timestamp")
        elif current_ts is None:
            # Lines before any timestamp cannot be verified as pre-cutoff; exclude safely
            continue

        if current_ts > observation_cutoff:
            continue

        records_kept += 1
        if "[CRITICAL]" in stripped or " CRITICAL " in stripped:
            critical_count += 1
            is_err = True
        elif "[ERROR]" in stripped or " ERROR " in stripped:
            error_count += 1
            is_err = True
        elif "[WARN" in stripped or " WARN " in stripped or " WARNING " in stripped:
            warn_count += 1
            is_err = False
        elif "[INFO]" in stripped or " INFO " in stripped:
            info_count += 1
            if first_error_dt is None:
                has_info_before_first_error = True
            is_err = False
        else:
            other_count += 1
            is_err = False

        if is_err:
            if first_error_dt is None:
                first_error_dt = current_ts
            masked_line, tags = mask_entities(
                stripped,
                service_name=service_name,
                incident_id=incident_id,
                extra_services=extra_services,
                mask_numbers=True,
            )
            masked_types.update(tags)
            error_counter[masked_line] += 1

    top_sig = error_counter.most_common(1)[0][0] if error_counter else ""
    corpus_lines = [sig for sig, _ in error_counter.most_common(50)]
    first_err_offset = (
        (first_error_dt - triggered_at).total_seconds() if first_error_dt is not None else None
    )
    err_total = error_count + critical_count
    warn_high = err_total + warn_count

    return LogFeatures(
        total_lines=records_kept,
        info_count=info_count,
        warn_count=warn_count,
        error_count=error_count,
        critical_count=critical_count,
        other_count=other_count,
        error_ratio=round(err_total / max(records_kept, 1), 6),
        warn_or_higher_ratio=round(warn_high / max(records_kept, 1), 6),
        unique_masked_error_templates=len(error_counter),
        top_masked_error_signature=top_sig,
        masked_error_corpus="\n".join(corpus_lines),
        first_error_offset_seconds=first_err_offset,
        has_pre_trigger_baseline=has_info_before_first_error,
        provenance=FeatureProvenance(
            source_file=log_path.as_posix(),
            source_sha256=sha256_file(log_path),
            records_read=records_read,
            records_kept=records_kept,
            masked_entity_types=sorted(masked_types),
        ),
    )


def extract_telemetry(
    metrics_path: Path,
    *,
    service_name: str,
    triggered_at: datetime,
    observation_cutoff: datetime,
    alert_metric: Optional[str] = None,
    alert_threshold: Optional[float] = None,
) -> TelemetryFeatures:
    """Normalize 4-column legacy and 6-column extended metrics CSVs into unified metric features."""
    _guard_not_forbidden(metrics_path)
    if not metrics_path.exists():
        return TelemetryFeatures(
            csv_schema_variant="missing",
            total_rows_parsed=0,
            distinct_metric_count=0,
            anomalous_metric_count=0,
            max_z_score_overall=None,
            earliest_anomaly_offset_seconds=None,
            metrics={},
            provenance=FeatureProvenance(
                source_file=metrics_path.as_posix(),
                source_sha256="0" * 64,
                records_read=0,
                records_kept=0,
                notes="Optional metrics.csv missing.",
            ),
        )

    with open(metrics_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = set(reader.fieldnames or [])
        if {"timestamp", "service", "metric", "value"}.issubset(fieldnames):
            variant = "legacy_4col"
        elif {"timestamp", "metric", "value", "threshold", "unit", "provenance"}.issubset(fieldnames):
            variant = "extended_6col"
        else:
            raise ExtractionError(
                f"Unsupported metrics.csv columns in {metrics_path}: {sorted(fieldnames)}"
            )
        raw_rows = list(reader)

    records_read = len(raw_rows)
    records_kept = 0
    grouped: Dict[str, List[Tuple[datetime, float, Optional[float], str]]] = {}

    for idx, row in enumerate(raw_rows, start=1):
        ts = parse_utc_timestamp(row.get("timestamp"), field_name=f"metrics.csv row {idx} timestamp")
        metric_name = str(row.get("metric") or "").strip()
        if not metric_name:
            raise ExtractionError(f"Empty metric name in {metrics_path} row {idx}")

        raw_val = row.get("value")
        try:
            val = float(raw_val)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ExtractionError(
                f"Malformed numeric telemetry value in {metrics_path} row {idx}: {raw_val!r}"
            ) from exc
        if math.isnan(val) or math.isinf(val):
            raise ExtractionError(f"Non-finite telemetry value in {metrics_path} row {idx}: {raw_val!r}")

        row_thresh: Optional[float] = None
        if variant == "extended_6col":
            raw_t = row.get("threshold")
            try:
                row_thresh = float(raw_t)  # type: ignore[arg-type]
            except (TypeError, ValueError) as exc:
                raise ExtractionError(
                    f"Malformed threshold in {metrics_path} row {idx}: {raw_t!r}"
                ) from exc
            unit = str(row.get("unit") or METRIC_UNIT_DEFAULTS.get(metric_name, "unknown")).strip()
        else:
            row_service = str(row.get("service") or "").strip()
            if not row_service:
                raise ExtractionError(f"Missing service in legacy_4col {metrics_path} row {idx}")
            unit = METRIC_UNIT_DEFAULTS.get(metric_name, "unknown")

        if ts > observation_cutoff:
            continue

        records_kept += 1
        grouped.setdefault(metric_name, []).append((ts, val, row_thresh, unit))

    summaries: Dict[str, NormalizedMetricSummary] = {}
    anomalous_count = 0
    max_z_overall: Optional[float] = None
    earliest_anom_offset: Optional[float] = None

    for metric_name, points in sorted(grouped.items()):
        points.sort(key=lambda p: p[0])
        values = [p[1] for p in points]
        unit = points[-1][3]
        explicit_thresh = points[-1][2]
        if explicit_thresh is None and alert_metric == metric_name and alert_threshold is not None:
            explicit_thresh = alert_threshold
        if explicit_thresh is None:
            explicit_thresh = METRIC_THRESHOLD_DEFAULTS.get(metric_name)

        n = len(values)
        peak_val = max(values)
        min_val = min(values)
        latest_val = values[-1]

        # Baseline window: initial half of observed points (minimum 2) when >= 4 samples exist
        baseline_mean: Optional[float] = None
        baseline_std: Optional[float] = None
        peak_ratio: Optional[float] = None
        max_z: Optional[float] = None
        slope: Optional[float] = None

        if n >= 2:
            split_idx = max(2, n // 2) if n >= 4 else max(1, n - 1)
            base_vals = values[:split_idx]
            baseline_mean = round(sum(base_vals) / len(base_vals), 6)
            var = sum((v - baseline_mean) ** 2 for v in base_vals) / max(len(base_vals) - 1, 1)
            baseline_std = round(math.sqrt(var), 6)
            peak_ratio = round(peak_val / max(abs(baseline_mean), 1e-6), 6)
            max_z = round((peak_val - baseline_mean) / max(baseline_std, 1e-3), 4)
            dt_mins = (points[-1][0] - points[0][0]).total_seconds() / 60.0
            if dt_mins > 0:
                slope = round((values[-1] - values[0]) / dt_mins, 6)

        first_anom_dt: Optional[datetime] = None
        if explicit_thresh is not None:
            for ts, val, _, _ in points:
                if val > explicit_thresh:
                    first_anom_dt = ts
                    break
        elif max_z is not None and max_z >= 3.0 and baseline_mean is not None and baseline_std is not None:
            cutoff_val = baseline_mean + 3.0 * max(baseline_std, 1e-3)
            for ts, val, _, _ in points:
                if val > cutoff_val:
                    first_anom_dt = ts
                    break

        first_anom_offset = (
            (first_anom_dt - triggered_at).total_seconds() if first_anom_dt is not None else None
        )
        if first_anom_offset is not None:
            anomalous_count += 1
            if earliest_anom_offset is None or first_anom_offset < earliest_anom_offset:
                earliest_anom_offset = first_anom_offset
        if max_z is not None and (max_z_overall is None or max_z > max_z_overall):
            max_z_overall = max_z

        summaries[metric_name] = NormalizedMetricSummary(
            metric_canonical=metric_name,
            unit=unit,
            sample_count=n,
            baseline_mean=baseline_mean,
            baseline_std=baseline_std,
            peak_value=peak_val,
            min_value=min_val,
            latest_value=latest_val,
            peak_to_baseline_ratio=peak_ratio,
            max_z_score=max_z,
            pre_trigger_slope=slope,
            first_anomaly_offset_seconds=first_anom_offset,
        )

    return TelemetryFeatures(
        csv_schema_variant=variant,  # type: ignore[arg-type]
        total_rows_parsed=records_kept,
        distinct_metric_count=len(summaries),
        anomalous_metric_count=anomalous_count,
        max_z_score_overall=max_z_overall,
        earliest_anomaly_offset_seconds=earliest_anom_offset,
        metrics=summaries,
        provenance=FeatureProvenance(
            source_file=metrics_path.as_posix(),
            source_sha256=sha256_file(metrics_path),
            records_read=records_read,
            records_kept=records_kept,
            notes=f"Normalized {variant} schema (service={service_name})",
        ),
    )


def extract_deployments(
    deploys_path: Path,
    *,
    service_name: str,
    incident_id: str,
    triggered_at: datetime,
    observation_cutoff: datetime,
    first_error_offset_seconds: Optional[float] = None,
) -> DeploymentFeatures:
    """Extract cutoff-filtered, entity-masked deployment/change features."""
    _guard_not_forbidden(deploys_path)
    if not deploys_path.exists():
        return DeploymentFeatures(
            total_events_in_window=0,
            same_service_change_count=0,
            other_service_change_count=0,
            same_service_deploy_count=0,
            same_service_config_change_count=0,
            other_change_type_count=0,
            min_same_service_change_offset_seconds=None,
            closest_change_precedes_first_error=None,
            max_declared_risk_score=0,
            has_code_file_changes=False,
            masked_change_corpus="",
            provenance=FeatureProvenance(
                source_file=deploys_path.as_posix(),
                source_sha256="0" * 64,
                records_read=0,
                records_kept=0,
                notes="Optional deploys.json missing.",
            ),
        )

    try:
        raw_events = json.loads(deploys_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"Malformed JSON in {deploys_path}: {exc}") from exc
    if not isinstance(raw_events, list):
        raise ExtractionError(f"Expected list in {deploys_path}")

    extra_svcs = [str(ev.get("service", "")).strip() for ev in raw_events if isinstance(ev, dict)]
    records_read = len(raw_events)
    records_kept = 0
    same_count = other_count = deploy_cnt = cfg_cnt = other_type_cnt = 0
    closest_offset: Optional[float] = None
    max_risk = 0
    has_code_files = False
    corpus_parts: List[str] = []
    masked_types: set[str] = set()

    for idx, ev in enumerate(raw_events, start=1):
        if not isinstance(ev, dict):
            raise ExtractionError(f"Invalid deploy entry at index {idx} in {deploys_path}")
        ts = parse_utc_timestamp(ev.get("timestamp"), field_name=f"deploys.json[{idx}].timestamp")
        if ts > observation_cutoff:
            continue

        records_kept += 1
        ev_service = str(ev.get("service") or "").strip()
        ev_type = str(ev.get("event_type") or ev.get("type") or "unknown").strip().lower()
        risk = _RISK_SCORE.get(str(ev.get("risk") or "").strip().lower(), 0)
        max_risk = max(max_risk, risk)
        if ev.get("changed_files"):
            has_code_files = True

        if ev_service.lower() == service_name.lower():
            same_count += 1
            if ev_type == "deploy":
                deploy_cnt += 1
            elif ev_type == "config_change":
                cfg_cnt += 1
            else:
                other_type_cnt += 1

            offset_s = (ts - triggered_at).total_seconds()
            if closest_offset is None or abs(offset_s) < abs(closest_offset):
                closest_offset = offset_s

            desc = str(ev.get("description") or "").strip()
            masked_desc, tags = mask_entities(
                f"{ev_type} {ev_service}: {desc}",
                service_name=service_name,
                incident_id=incident_id,
                extra_services=extra_svcs,
                mask_numbers=True,
            )
            masked_types.update(tags)
            corpus_parts.append(masked_desc)
        else:
            other_count += 1

    precedes_first_error: Optional[bool] = None
    if closest_offset is not None and first_error_offset_seconds is not None:
        precedes_first_error = closest_offset <= first_error_offset_seconds

    return DeploymentFeatures(
        total_events_in_window=records_kept,
        same_service_change_count=same_count,
        other_service_change_count=other_count,
        same_service_deploy_count=deploy_cnt,
        same_service_config_change_count=cfg_cnt,
        other_change_type_count=other_type_cnt,
        min_same_service_change_offset_seconds=closest_offset,
        closest_change_precedes_first_error=precedes_first_error,
        max_declared_risk_score=max_risk,
        has_code_file_changes=has_code_files,
        masked_change_corpus="\n".join(corpus_parts),
        provenance=FeatureProvenance(
            source_file=deploys_path.as_posix(),
            source_sha256=sha256_file(deploys_path),
            records_read=records_read,
            records_kept=records_kept,
            masked_entity_types=sorted(masked_types),
        ),
    )
