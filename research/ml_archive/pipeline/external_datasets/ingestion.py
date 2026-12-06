"""Dataset-specific streaming adapters and reproducible external ingestion for AEGIS ML v1.0."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from ml.extractors import sha256_file
from ml.external_datasets.registry import get_dataset_entry
from ml.external_datasets.schemas import (
    ExternalIngestionManifest,
    ExternalLogRecord,
)
from ml.manifest import sha256_bytes
from ml.masking import detect_diagnostic_leakage, mask_entities
from ml.schema import DatasetOrigin, LabelTier, VerificationStatus

TRANSFORMATION_VERSION = "ext-v1.0"

_RE_APACHE_LINE = re.compile(
    r"^\[(?P<ts>[A-Za-z]{3}\s+[A-Za-z]{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}\s+\d{4})\]\s+"
    r"\[(?P<level>[^\]]+)\]\s*(?:\[client\s+[^\]]+\]\s*)?(?P<msg>.+)$"
)
_RE_SSH_LINE = re.compile(
    r"^(?P<mon>[A-Za-z]{3})\s+(?P<day>\d{1,2})\s+(?P<hms>\d{2}:\d{2}:\d{2})\s+"
    r"(?P<host>\S+)\s+sshd\[(?P<pid>\d+)\]:\s*(?P<msg>.+)$"
)
_RE_HDFS_LINE = re.compile(
    r"^(?P<yymmdd>\d{6})\s+(?P<hhmmss>\d{6})\s+(?P<pid>\d+)\s+"
    r"(?P<level>[A-Z]+)\s+(?P<comp>[^:]+):\s*(?P<msg>.+)$"
)
_RE_HDFS_BLK = re.compile(r"\b(blk_-?\d+)\b")
_RE_OPENSTACK_LINE = re.compile(
    r"^(?P<file_prefix>\S+\.log\s+)?(?P<ts>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+"
    r"(?P<pid>\d+)\s+(?P<level>[A-Z]+)\s+(?P<comp>\S+)\s+(?:\[(?P<req>[^\]]+)\]\s+)?(?P<msg>.+)$"
)
_RE_HADOOP_LINE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}),(?P<ms>\d{3})\s+"
    r"(?P<level>[A-Z]+)\s+\[(?P<thread>[^\]]+)\]\s+(?P<comp>[^:]+):\s*(?P<msg>.+)$"
)
_RE_SSH_USER = re.compile(
    r"\b(?:invalid user|illegal user|for invalid user|for user|user=|for)\s+([A-Za-z0-9_.-]+)\b",
    re.IGNORECASE,
)


def _sha256_str(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _mask_external_text(text: str, *, component: Optional[str] = None, extra_tokens: Optional[List[str]] = None) -> str:
    pre_cleaned = _RE_HDFS_BLK.sub("<block_id>", text)
    pre_cleaned = re.sub(r"\[[^\]]*req-[0-9a-f-]+\]", "[<req_ctx>]", pre_cleaned, flags=re.IGNORECASE)
    masked, _ = mask_entities(
        pre_cleaned,
        service_name=component,
        extra_services=extra_tokens,
        mask_numbers=True,
    )
    return masked


def _to_template(masked_text: str) -> str:
    # Collapse repeated whitespace and parameter tokens to canonical template signature
    tmpl = re.sub(r"<num>(?:[.:,]<num>)*", "<num>", masked_text)
    return re.sub(r"\s+", " ", tmpl).strip()


def _assert_safe_masked(masked_text: str, raw_source: str, line_no: int) -> None:
    leaks = detect_diagnostic_leakage(masked_text)
    if leaks:
        raise ValueError(
            f"Diagnostic leakage detected during external ingestion ({raw_source}:{line_no}): {leaks}"
        )


def iter_apache(source_path: Path, *, source_checksum: Optional[str] = None) -> Iterator[ExternalLogRecord]:
    checksum = source_checksum or sha256_file(source_path)
    entry = get_dataset_entry("apache")
    with open(source_path, "r", encoding="utf-8", errors="replace") as f:
        for line_no, raw in enumerate(f, start=1):
            line = raw.strip()
            if not line:
                continue
            m = _RE_APACHE_LINE.match(line)
            if not m:
                ts = None
                sev = "UNKNOWN"
                msg = line
            else:
                sev = m.group("level").strip().upper()
                msg = m.group("msg").strip()
                try:
                    ts = datetime.strptime(m.group("ts"), "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc)
                except ValueError:
                    ts = None

            masked = _mask_external_text(msg, component="apache")
            _assert_safe_masked(masked, source_path.name, line_no)
            hour_bucket = ts.strftime("%Y%m%d%H") if ts else f"line_{line_no // 500}"
            yield ExternalLogRecord(
                dataset_origin=DatasetOrigin.EXTERNAL_PUBLIC,
                source_dataset="apache",
                source_record_id=f"apache:{line_no}",
                source_checksum=checksum,
                original_label=None,
                original_label_semantics=entry.label_semantics,
                mapped_label=None,
                mapping_rationale="Apache LogHub file has no verified ground-truth anomaly or root-cause labels.",
                label_tier=LabelTier.UNLABELED,
                verification_status=VerificationStatus.UNVERIFIED,
                transformation_version=TRANSFORMATION_VERSION,
                provenance={"file": source_path.name, "line_number": line_no, "naive_ts_assumed_utc": ts is not None},
                normalized_timestamp=ts,
                severity=sev,
                component="httpd",
                event_category=sev.lower(),
                masked_message=masked,
                masked_template=_to_template(masked),
                anomaly_indicator=None,
                split_group=f"apache_window:{hour_bucket}",
            )


def _classify_ssh_event(msg: str) -> str:
    low = msg.lower()
    if "invalid user" in low or "illegal user" in low:
        return "auth_invalid_user"
    if "failed password" in low or "authentication failure" in low:
        return "auth_failed"
    if "accepted password" in low or "accepted publickey" in low:
        return "auth_accepted"
    if "too many authentication failures" in low or "maximum authentication attempts" in low:
        return "auth_rate_threshold"
    if "connection closed" in low or "disconnected" in low:
        return "session_closed"
    return "sshd_other"


def _mask_ssh_line(msg: str, host: str) -> str:
    # Mask usernames before generic entity masking
    cleaned = _RE_SSH_USER.sub(lambda m: m.group(0).replace(m.group(1), "<user>"), msg)
    return _mask_external_text(cleaned, component="sshd", extra_tokens=[host])


def iter_openssh(
    source_path: Path,
    *,
    assumed_year: int = 2016,
    source_checksum: Optional[str] = None,
) -> Iterator[ExternalLogRecord]:
    checksum = source_checksum or sha256_file(source_path)
    entry = get_dataset_entry("openssh")
    with open(source_path, "r", encoding="utf-8", errors="replace") as f:
        for line_no, raw in enumerate(f, start=1):
            line = raw.strip()
            if not line:
                continue
            m = _RE_SSH_LINE.match(line)
            if m:
                host = m.group("host")
                msg = m.group("msg")
                try:
                    ts = datetime.strptime(
                        f"{assumed_year} {m.group('mon')} {m.group('day')} {m.group('hms')}",
                        "%Y %b %d %H:%M:%S",
                    ).replace(tzinfo=timezone.utc)
                except ValueError:
                    ts = None
            else:
                host = "unknown-host"
                msg = line
                ts = None

            ev_cat = _classify_ssh_event(msg)
            masked = _mask_ssh_line(msg, host=host)
            _assert_safe_masked(masked, source_path.name, line_no)
            hour_bucket = ts.strftime("%Y%m%d%H") if ts else f"line_{line_no // 500}"
            yield ExternalLogRecord(
                dataset_origin=DatasetOrigin.EXTERNAL_PUBLIC,
                source_dataset="openssh",
                source_record_id=f"openssh:{line_no}",
                source_checksum=checksum,
                original_label=None,
                original_label_semantics=entry.label_semantics,
                mapped_label=None,
                mapping_rationale=(
                    f"Event classified structurally as '{ev_cat}' only; failed auth does NOT establish "
                    "confirmed compromise or AEGIS root cause."
                ),
                label_tier=LabelTier.UNLABELED,
                verification_status=VerificationStatus.UNVERIFIED,
                transformation_version=TRANSFORMATION_VERSION,
                provenance={
                    "file": source_path.name,
                    "line_number": line_no,
                    "host_sha256": _sha256_str(host)[:16],
                    "naive_ts_assumed_utc": ts is not None,
                },
                normalized_timestamp=ts,
                severity="WARN" if ev_cat.startswith("auth_") and ev_cat != "auth_accepted" else "INFO",
                component="sshd",
                event_category=ev_cat,
                masked_message=masked,
                masked_template=_to_template(masked),
                anomaly_indicator=None,
                split_group=f"openssh_window:{hour_bucket}",
            )


def _load_hdfs_labels(labels_csv_path: Optional[Path]) -> Dict[str, str]:
    if not labels_csv_path or not labels_csv_path.exists():
        return {}
    mapping: Dict[str, str] = {}
    with open(labels_csv_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            bid = str(row.get("BlockId") or row.get("block_id") or "").strip()
            lbl = str(row.get("Label") or row.get("label") or "").strip()
            if bid and lbl:
                mapping[bid] = lbl
    return mapping


def iter_hdfs(
    source_path: Path,
    *,
    labels_csv_path: Optional[Path] = None,
    source_checksum: Optional[str] = None,
) -> Iterator[ExternalLogRecord]:
    """Stream HDFS logs, grouping block identifiers in protected provenance hashes."""
    checksum = source_checksum or sha256_file(source_path)
    entry = get_dataset_entry("hdfs")
    block_labels = _load_hdfs_labels(labels_csv_path)

    with open(source_path, "r", encoding="utf-8", errors="replace") as f:
        for line_no, raw in enumerate(f, start=1):
            line = raw.strip()
            if not line:
                continue
            m = _RE_HDFS_LINE.match(line)
            if m:
                comp = m.group("comp").strip()
                level = m.group("level").strip().upper()
                msg = m.group("msg").strip()
                try:
                    ts = datetime.strptime(
                        f"20{m.group('yymmdd')} {m.group('hhmmss')}",
                        "%Y%m%d %H%M%S",
                    ).replace(tzinfo=timezone.utc)
                except ValueError:
                    ts = None
            else:
                comp = "hdfs"
                level = "INFO"
                msg = line
                ts = None

            blk_match = _RE_HDFS_BLK.search(msg)
            blk_id = blk_match.group(1) if blk_match else f"unscoped_{line_no}"
            blk_hash = _sha256_str(blk_id)[:16]
            orig_label = block_labels.get(blk_id) if blk_match else None
            anom: Optional[bool] = None
            if orig_label is not None:
                anom = orig_label.strip().lower() != "normal"

            masked = _mask_external_text(msg, component=comp)
            _assert_safe_masked(masked, source_path.name, line_no)
            yield ExternalLogRecord(
                dataset_origin=DatasetOrigin.EXTERNAL_PUBLIC,
                source_dataset="hdfs",
                source_record_id=f"hdfs:{line_no}",
                source_checksum=checksum,
                original_label=orig_label,
                original_label_semantics=entry.label_semantics,
                mapped_label=None,
                mapping_rationale=(
                    "HDFS BlockId labels indicate Normal vs Anomaly block sessions; "
                    "unsupported for AEGIS root-cause mapping."
                ),
                label_tier=LabelTier.EXTERNAL_SOURCE_LABEL if orig_label is not None else LabelTier.UNLABELED,
                verification_status=VerificationStatus.UNVERIFIED,
                transformation_version=TRANSFORMATION_VERSION,
                provenance={
                    "file": source_path.name,
                    "line_number": line_no,
                    "hdfs_block_id_sha256": blk_hash,
                    "labels_file": labels_csv_path.name if labels_csv_path else None,
                },
                normalized_timestamp=ts,
                severity=level,
                component=comp,
                event_category=level.lower(),
                masked_message=masked,
                masked_template=_to_template(masked),
                anomaly_indicator=anom,
                split_group=f"hdfs_block:{blk_hash}",
            )


def iter_openstack(
    source_path: Path,
    *,
    source_file_label: Optional[str] = None,
    source_checksum: Optional[str] = None,
) -> Iterator[ExternalLogRecord]:
    checksum = source_checksum or sha256_file(source_path)
    entry = get_dataset_entry("openstack")
    inferred_file_label = source_file_label
    if inferred_file_label is None:
        low_name = source_path.name.lower()
        if "abnormal" in low_name:
            inferred_file_label = "abnormal"
        elif "normal" in low_name:
            inferred_file_label = "normal"

    anom: Optional[bool] = None
    if inferred_file_label is not None:
        anom = inferred_file_label.lower() != "normal"

    with open(source_path, "r", encoding="utf-8", errors="replace") as f:
        for line_no, raw in enumerate(f, start=1):
            line = raw.strip()
            if not line:
                continue
            m = _RE_OPENSTACK_LINE.match(line)
            if m:
                comp = m.group("comp").strip()
                level = m.group("level").strip().upper()
                req_raw = (m.group("req") or "").strip()
                msg = m.group("msg").strip()
                ts_raw = m.group("ts").split(".")[0]
                try:
                    ts = datetime.strptime(ts_raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                except ValueError:
                    ts = None
            else:
                comp = "openstack"
                level = "INFO"
                req_raw = ""
                msg = line
                ts = None

            req_hash = _sha256_str(req_raw or f"{source_path.name}:{line_no}")[:16]
            masked = _mask_external_text(msg, component=comp)
            _assert_safe_masked(masked, source_path.name, line_no)
            yield ExternalLogRecord(
                dataset_origin=DatasetOrigin.EXTERNAL_PUBLIC,
                source_dataset="openstack",
                source_record_id=f"openstack:{source_path.name}:{line_no}",
                source_checksum=checksum,
                original_label=inferred_file_label,
                original_label_semantics=entry.label_semantics,
                mapped_label=None,
                mapping_rationale=(
                    "OpenStack file-level trace label preserved; unsupported for line-level AEGIS root-cause mapping."
                ),
                label_tier=LabelTier.EXTERNAL_SOURCE_LABEL if inferred_file_label else LabelTier.UNLABELED,
                verification_status=VerificationStatus.UNVERIFIED,
                transformation_version=TRANSFORMATION_VERSION,
                provenance={
                    "file": source_path.name,
                    "line_number": line_no,
                    "request_ctx_sha256": req_hash,
                },
                normalized_timestamp=ts,
                severity=level,
                component=comp,
                event_category=level.lower(),
                masked_message=masked,
                masked_template=_to_template(masked),
                anomaly_indicator=anom,
                split_group=f"openstack_file:{_sha256_str(source_path.name)[:8]}:req:{req_hash[:8]}",
            )


def iter_hadoop(
    source_path: Path,
    *,
    app_id: Optional[str] = None,
    original_label: Optional[str] = None,
    source_checksum: Optional[str] = None,
) -> Iterator[ExternalLogRecord]:
    checksum = source_checksum or sha256_file(source_path)
    entry = get_dataset_entry("hadoop")
    eff_app = app_id or source_path.parent.name
    anom: Optional[bool] = None
    if original_label is not None:
        anom = original_label.strip().lower() != "normal"

    with open(source_path, "r", encoding="utf-8", errors="replace") as f:
        for line_no, raw in enumerate(f, start=1):
            line = raw.strip()
            if not line:
                continue
            m = _RE_HADOOP_LINE.match(line)
            if m:
                comp = m.group("comp").strip()
                level = m.group("level").strip().upper()
                msg = m.group("msg").strip()
                try:
                    ts = datetime.strptime(m.group("ts"), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                except ValueError:
                    ts = None
            else:
                comp = "hadoop"
                level = "INFO"
                msg = line
                ts = None

            masked = _mask_external_text(msg, component=comp)
            _assert_safe_masked(masked, source_path.name, line_no)
            yield ExternalLogRecord(
                dataset_origin=DatasetOrigin.EXTERNAL_PUBLIC,
                source_dataset="hadoop",
                source_record_id=f"hadoop:{eff_app}:{line_no}",
                source_checksum=checksum,
                original_label=original_label,
                original_label_semantics=entry.label_semantics,
                mapped_label=None,
                mapping_rationale=(
                    "Hadoop MapReduce application fault-injection label preserved in original_label only; "
                    "AEGIS multi-signal root-cause mapping requires corroborating metrics/deploys."
                ),
                label_tier=LabelTier.EXTERNAL_SOURCE_LABEL if original_label else LabelTier.UNLABELED,
                verification_status=VerificationStatus.UNVERIFIED,
                transformation_version=TRANSFORMATION_VERSION,
                provenance={
                    "file": source_path.name,
                    "line_number": line_no,
                    "hadoop_app_id": eff_app,
                },
                normalized_timestamp=ts,
                severity=level,
                component=comp,
                event_category=level.lower(),
                masked_message=masked,
                masked_template=_to_template(masked),
                anomaly_indicator=anom,
                split_group=f"hadoop_app:{_sha256_str(eff_app)[:12]}",
            )


def iter_bgl(source_path: Path, *, source_checksum: Optional[str] = None) -> Iterator[ExternalLogRecord]:
    """Streaming parser for BGL supercomputer RAS logs."""
    checksum = source_checksum or sha256_file(source_path)
    entry = get_dataset_entry("bgl")
    with open(source_path, "r", encoding="utf-8", errors="replace") as f:
        for line_no, raw in enumerate(f, start=1):
            line = raw.strip()
            if not line:
                continue
            parts = line.split(None, 9)
            if len(parts) >= 10:
                alert_tag, unix_s, _date_s, node, _time_s, _node2, _ras_type, comp, level, msg = parts
                try:
                    ts = datetime.fromtimestamp(int(unix_s), tz=timezone.utc)
                except ValueError:
                    ts = None
            else:
                alert_tag = "-"
                node = "unknown-node"
                comp = "BGL"
                level = "INFO"
                msg = line
                ts = None

            is_anom = alert_tag != "-"
            node_hash = _sha256_str(node)[:10]
            hour_bucket = ts.strftime("%Y%m%d%H") if ts else f"line_{line_no // 1000}"
            masked = _mask_external_text(msg, component=comp, extra_tokens=[node])
            _assert_safe_masked(masked, source_path.name, line_no)
            yield ExternalLogRecord(
                dataset_origin=DatasetOrigin.EXTERNAL_PUBLIC,
                source_dataset="bgl",
                source_record_id=f"bgl:{line_no}",
                source_checksum=checksum,
                original_label=alert_tag,
                original_label_semantics=entry.label_semantics,
                mapped_label=None,
                mapping_rationale=(
                    "BGL RAS alert tag preserved in original_label / anomaly_indicator; supercomputer hardware tags "
                    "are NOT mapped to AEGIS web-service root causes."
                ),
                label_tier=LabelTier.EXTERNAL_SOURCE_LABEL,
                verification_status=VerificationStatus.UNVERIFIED,
                transformation_version=TRANSFORMATION_VERSION,
                provenance={
                    "file": source_path.name,
                    "line_number": line_no,
                    "bgl_node_sha256": node_hash,
                },
                normalized_timestamp=ts,
                severity=level.upper(),
                component=comp,
                event_category="ras_alert" if is_anom else "ras_normal",
                masked_message=masked,
                masked_template=_to_template(masked),
                anomaly_indicator=is_anom,
                split_group=f"bgl_node_hour:{node_hash}:{hour_bucket}",
            )


ADAPTER_MAP = {
    "apache": iter_apache,
    "openssh": iter_openssh,
    "hdfs": iter_hdfs,
    "openstack": iter_openstack,
    "hadoop": iter_hadoop,
    "bgl": iter_bgl,
}


def ingest_external_file(
    dataset_name: str,
    source_path: Path,
    *,
    output_root: Path = Path("data/ml/external"),
    expected_sha256: Optional[str] = None,
    max_records: Optional[int] = None,
    generated_at: Optional[datetime] = None,
    **adapter_kwargs,
) -> Tuple[Path, Path, ExternalIngestionManifest]:
    """Stream-ingest an external source file into separate JSONL + SHA-256 manifest."""
    key = dataset_name.strip().lower()
    if key not in ADAPTER_MAP:
        raise ValueError(f"Unsupported external dataset '{dataset_name}'")
    if not source_path.exists():
        raise FileNotFoundError(f"External dataset source not found: {source_path}")

    actual_sha = sha256_file(source_path)
    if expected_sha256 and actual_sha != expected_sha256:
        raise ValueError(
            f"Source checksum mismatch for {source_path}: expected {expected_sha256}, got {actual_sha}"
        )

    out_dir = output_root / key
    out_dir.mkdir(parents=True, exist_ok=True)
    out_jsonl = out_dir / f"{key}_records.jsonl"
    out_manifest = out_dir / "manifest.json"

    label_counts: Counter[str] = Counter()
    record_count = 0
    adapter = ADAPTER_MAP[key]

    # True streaming write so multi-million-line datasets do not live in RAM
    with open(out_jsonl, "wb") as f_out:
        for rec in adapter(source_path, source_checksum=actual_sha, **adapter_kwargs):
            line_bytes = (rec.model_dump_json() + "\n").encode("utf-8")
            f_out.write(line_bytes)
            label_counts[rec.original_label or "unlabeled"] += 1
            record_count += 1
            if max_records is not None and record_count >= max_records:
                break

    out_sha = sha256_file(out_jsonl)
    ts_str = (generated_at or datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()
    manifest = ExternalIngestionManifest(
        dataset_name=key,
        source_file=source_path.as_posix(),
        source_checksum=actual_sha,
        output_jsonl=out_jsonl.as_posix(),
        output_checksum=out_sha,
        record_count=record_count,
        generated_at=ts_str,
        transformations_applied=[
            f"adapter:{key}",
            "entity_and_identifier_masking",
            "template_normalization",
            "diagnostic_leakage_assertion",
        ],
        label_distribution=dict(sorted(label_counts.items())),
    )
    out_manifest.write_bytes((manifest.model_dump_json(indent=2) + "\n").encode("utf-8"))
    return out_jsonl, out_manifest, manifest


def verify_external_manifest(manifest_path: Path) -> bool:
    manifest = ExternalIngestionManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    out_jsonl = Path(manifest.output_jsonl)
    if not out_jsonl.exists():
        return False
    if sha256_file(out_jsonl) != manifest.output_checksum:
        return False
    count = 0
    with open(out_jsonl, "r", encoding="utf-8") as f:
        for ln in f:
            if ln.strip():
                count += 1
    return count == manifest.record_count
