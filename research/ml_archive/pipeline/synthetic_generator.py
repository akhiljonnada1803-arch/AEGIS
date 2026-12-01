"""Controlled, deterministic synthetic incident generator for AEGIS ML v1.0 (Phase 3A)."""

from __future__ import annotations

import argparse
import csv
import json
import random
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from ml.extractors import (
    extract_alert,
    extract_deployments,
    extract_logs,
    extract_telemetry,
)
from ml.manifest import (
    SyntheticManifest,
    build_synthetic_manifest,
    sha256_bytes,
    verify_synthetic_manifest,
)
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
    SyntheticProvenanceMetadata,
    VerificationStatus,
)
from ml.validation import validate_dataset, validate_no_duplicates

GENERATOR_NAME = "aegis_synthetic_generator"
GENERATOR_VERSION = "1.0.0"

SYNTHETIC_SERVICES: Tuple[str, ...] = (
    "orders-api",
    "billing-engine",
    "catalog-service",
    "payments-proxy",
    "auth-gateway",
    "inventory-worker",
    "search-cluster",
    "ledger-sync",
    "profile-service",
    "EdgeIngress",
    "session-broker",
    "media-indexer",
)


@dataclass(frozen=True)
class SyntheticTemplateSpec:
    template_id: str
    root_cause: RootCauseCategory
    recommended_action: RecommendedActionCategory
    requires_change_id: bool
    label_tier: LabelTier
    severity_choices: Tuple[str, ...]
    primary_metric: str
    secondary_metric: Optional[str]
    unit: str
    threshold: float
    baseline_range: Tuple[float, float]
    spike_range: Tuple[float, float]
    alert_symptom_templates: Tuple[str, ...]
    error_log_templates: Tuple[str, ...]
    warn_log_templates: Tuple[str, ...]
    change_type: Optional[str]  # "deploy", "config_change", "ambiguous", or None
    change_descriptions: Tuple[str, ...]
    has_code_files: bool
    rationale_root_cause: str
    rationale_action: str
    allow_missing_deploys_prob: float = 0.0


SYNTHETIC_TEMPLATES: Tuple[SyntheticTemplateSpec, ...] = (
    SyntheticTemplateSpec(
        template_id="tpl_bad_code_deploy_npe",
        root_cause=RootCauseCategory.BAD_CODE_DEPLOYMENT,
        recommended_action=RecommendedActionCategory.ROLLBACK_DEPLOY,
        requires_change_id=True,
        label_tier=LabelTier.SYNTHETIC_TEMPLATE,
        severity_choices=("P1", "P2"),
        primary_metric="5xx_rate_pct",
        secondary_metric="latency_p99_ms",
        unit="percent",
        threshold=2.0,
        baseline_range=(0.1, 0.5),
        spike_range=(9.5, 28.0),
        alert_symptom_templates=(
            "HTTP 5xx error rate elevated to {val:.1f}% above {thresh:.1f}% threshold with latency surge.",
            "Server 5xx error ratio reached {val:.1f}% across request handlers.",
        ),
        error_log_templates=(
            "java.lang.NullPointerException: Cannot invoke method on null entity in request pipeline",
            "HTTP 500 Internal Server Error on POST /api/orders unhandled exception",
            "TypeError: Cannot read properties of undefined during payload serialization",
        ),
        warn_log_templates=(
            "Retry budget decreasing as upstream handler returned HTTP 500",
        ),
        change_type="deploy",
        change_descriptions=(
            "Rolled out feature module release with updated checkout pricing handler",
            "Deployed request serializer refactor and discount validation hooks",
        ),
        has_code_files=True,
        rationale_root_cause="Synthetic template pairs post-deploy unhandled exception logs with 5xx spike.",
        rationale_action="Template maps verified defective deployment lineage to rollback_deploy.",
    ),
    SyntheticTemplateSpec(
        template_id="tpl_config_regression_routing",
        root_cause=RootCauseCategory.CONFIGURATION_REGRESSION,
        recommended_action=RecommendedActionCategory.REVERT_CONFIG,
        requires_change_id=True,
        label_tier=LabelTier.SYNTHETIC_TEMPLATE,
        severity_choices=("P1", "P2"),
        primary_metric="error_rate_pct",
        secondary_metric="latency_p99_ms",
        unit="percent",
        threshold=1.5,
        baseline_range=(0.1, 0.4),
        spike_range=(12.0, 35.0),
        alert_symptom_templates=(
            "Request failure rate jumped to {val:.1f}% exceeding {thresh:.1f}% SLA threshold.",
            "Elevated error rate ({val:.1f}%) detected across service endpoints.",
        ),
        error_log_templates=(
            "Configuration validation failed: invalid upstream route timeout=0ms",
            "HTTP 502 Bad Gateway: missing cluster upstream alias after config reload",
            "TLS cipher negotiation rejected request due to strict policy flag mismatch",
        ),
        warn_log_templates=(
            "Dynamic configuration reload applied new runtime parameters",
        ),
        change_type="config_change",
        change_descriptions=(
            "Updated runtime routing timeouts and feature flag overrides",
            "Applied cluster proxy policy parameters in service config map",
        ),
        has_code_files=False,
        rationale_root_cause="Synthetic template pairs config reload errors with preceding config_change.",
        rationale_action="Template maps config regression lineage to revert_config.",
    ),
    SyntheticTemplateSpec(
        template_id="tpl_db_conn_exhaustion_pool",
        root_cause=RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION,
        recommended_action=RecommendedActionCategory.REVERT_CONFIG,
        requires_change_id=True,
        label_tier=LabelTier.SYNTHETIC_TEMPLATE,
        severity_choices=("P1",),
        primary_metric="error_rate_pct",
        secondary_metric="db_connections_active",
        unit="percent",
        threshold=1.0,
        baseline_range=(0.2, 0.6),
        spike_range=(15.0, 32.0),
        alert_symptom_templates=(
            "Database-backed endpoint error rate reached {val:.1f}% (threshold {thresh:.1f}%).",
            "Transaction error ratio spiked to {val:.1f}% with elevated DB wait times.",
        ),
        error_log_templates=(
            "HikariPool-2 - Connection is not available, request timed out after 30000ms",
            "SQLTransientConnectionException: pool exhausted acquiring connection slot",
            "FATAL: remaining connection slots reserved for superuser operations",
        ),
        warn_log_templates=(
            "Connection acquisition wait exceeded 2500ms threshold",
        ),
        change_type="config_change",
        change_descriptions=(
            "Adjusted datasource maxPoolSize and idleTimeout settings",
            "Modified database connection pool limits for read-write split",
        ),
        has_code_files=False,
        rationale_root_cause="Synthetic template corroborates pool timeout errors with DB saturation metrics and config change.",
        rationale_action="Template maps pool limit misconfiguration lineage to revert_config.",
    ),
    SyntheticTemplateSpec(
        template_id="tpl_memory_exhaustion_heap",
        root_cause=RootCauseCategory.MEMORY_EXHAUSTION,
        recommended_action=RecommendedActionCategory.RESTART_SERVICE,
        requires_change_id=False,
        label_tier=LabelTier.SYNTHETIC_TEMPLATE,
        severity_choices=("P1", "P2"),
        primary_metric="mem_used_pct",
        secondary_metric="gc_pause_ms",
        unit="percent",
        threshold=85.0,
        baseline_range=(52.0, 66.0),
        spike_range=(89.0, 98.5),
        alert_symptom_templates=(
            "Heap memory utilization climbed to {val:.1f}% exceeding {thresh:.1f}% limit.",
            "Sustained memory pressure at {val:.1f}% with elevated garbage collection pauses.",
        ),
        error_log_templates=(
            "java.lang.OutOfMemoryError: Java heap space exceeded allocation quota",
            "GC overhead limit exceeded: pause duration surpassed 6500ms",
            "Worker allocation failed: native buffer cache could not reserve memory pages",
        ),
        warn_log_templates=(
            "Old generation heap occupancy remained above 82% after full GC",
        ),
        change_type=None,
        change_descriptions=(),
        has_code_files=False,
        rationale_root_cause="Synthetic template models gradual heap/GC escalation paired with OOM logs.",
        rationale_action="Template maps non-deploy heap exhaustion to restart_service.",
        allow_missing_deploys_prob=0.35,
    ),
    SyntheticTemplateSpec(
        template_id="tpl_cpu_exhaustion_loop",
        root_cause=RootCauseCategory.CPU_RESOURCE_EXHAUSTION,
        recommended_action=RecommendedActionCategory.RESTART_SERVICE,
        requires_change_id=False,
        label_tier=LabelTier.SYNTHETIC_TEMPLATE,
        severity_choices=("P1", "P2"),
        primary_metric="cpu_pct",
        secondary_metric="latency_p99_ms",
        unit="percent",
        threshold=85.0,
        baseline_range=(28.0, 46.0),
        spike_range=(92.0, 99.6),
        alert_symptom_templates=(
            "CPU utilization saturated at {val:.1f}% (threshold {thresh:.1f}%) with latency degradation.",
            "Compute saturation alert: CPU load reached {val:.1f}% across worker threads.",
        ),
        error_log_templates=(
            "Worker thread pool starved: event loop blocked for 4800ms on regex backtracking",
            "Cgroup CPU CFS quota throttled: request deadline exceeded",
            "Task scheduler queue overflow under sustained 98% CPU utilization",
        ),
        warn_log_templates=(
            "Run queue length exceeded core count for 4 consecutive intervals",
        ),
        change_type=None,
        change_descriptions=(),
        has_code_files=False,
        rationale_root_cause="Synthetic template pairs sustained CPU saturation and throttling telemetry with starvation logs.",
        rationale_action="Template maps compute saturation without config target to restart_service.",
        allow_missing_deploys_prob=0.30,
    ),
    SyntheticTemplateSpec(
        template_id="tpl_network_failure_upstream",
        root_cause=RootCauseCategory.NETWORK_FAILURE,
        recommended_action=RecommendedActionCategory.ESCALATE,
        requires_change_id=False,
        label_tier=LabelTier.SYNTHETIC_TEMPLATE,
        severity_choices=("P1", "P2"),
        primary_metric="error_rate_pct",
        secondary_metric="latency_p99_ms",
        unit="percent",
        threshold=2.0,
        baseline_range=(0.1, 0.3),
        spike_range=(18.0, 44.0),
        alert_symptom_templates=(
            "Transport error rate rose to {val:.1f}% (threshold {thresh:.1f}%) on outbound calls.",
            "Packet/socket connection failures affected {val:.1f}% of requests.",
        ),
        error_log_templates=(
            "dial tcp 10.24.8.19:443: i/o timeout connecting to upstream transit endpoint",
            "ECONNRESET: upstream socket closed unexpectedly before TLS handshake completion",
            "DNS resolution failed for internal-mesh peer: temporary failure in name resolution",
        ),
        warn_log_templates=(
            "TCP retransmit rate elevated on egress interface eth0",
        ),
        change_type=None,
        change_descriptions=(),
        has_code_files=False,
        rationale_root_cause="Synthetic template combines socket/DNS/ECONNRESET transport failures with 5xx/latency spike.",
        rationale_action="Network transit infrastructure fault escalated to platform network operators.",
        allow_missing_deploys_prob=0.40,
    ),
    SyntheticTemplateSpec(
        template_id="tpl_app_server_worker_stall",
        root_cause=RootCauseCategory.APPLICATION_SERVER_FAILURE,
        recommended_action=RecommendedActionCategory.RESTART_SERVICE,
        requires_change_id=False,
        label_tier=LabelTier.SYNTHETIC_TEMPLATE,
        severity_choices=("P1", "P2"),
        primary_metric="5xx_rate_pct",
        secondary_metric="latency_p99_ms",
        unit="percent",
        threshold=2.0,
        baseline_range=(0.1, 0.5),
        spike_range=(14.0, 38.0),
        alert_symptom_templates=(
            "Application container returned {val:.1f}% 5xx responses (threshold {thresh:.1f}%).",
            "Worker process instability caused {val:.1f}% HTTP 502/503 errors.",
        ),
        error_log_templates=(
            "mod_jk child workerEnv in error state 2: backend socket unresponsive",
            "Gunicorn worker pid 4182 exited with SIGABRT on keepalive drain",
            "Servlet container acceptor queue full: dropping incoming HTTP keepalive sessions",
        ),
        warn_log_templates=(
            "Application worker heartbeat missed 3 consecutive health probes",
        ),
        change_type=None,
        change_descriptions=(),
        has_code_files=False,
        rationale_root_cause="Synthetic template models worker process/container hang logs with 5xx error spike.",
        rationale_action="Template maps hung worker pool to restart_service.",
    ),
    SyntheticTemplateSpec(
        template_id="tpl_auth_abuse_rate_spike",
        root_cause=RootCauseCategory.AUTHENTICATION_ABUSE,
        recommended_action=RecommendedActionCategory.REVERT_CONFIG,
        requires_change_id=True,
        label_tier=LabelTier.SYNTHETIC_TEMPLATE,
        severity_choices=("P1",),
        primary_metric="auth_failure_rate_per_sec",
        secondary_metric="active_ssh_sessions",
        unit="per_sec",
        threshold=5.0,
        baseline_range=(0.2, 1.2),
        spike_range=(42.0, 125.0),
        alert_symptom_templates=(
            "Authentication failure rate reached {val:.1f}/sec (threshold {thresh:.1f}/sec).",
            "Abnormal surge of {val:.1f} failed auth attempts per second observed on ingress.",
        ),
        error_log_templates=(
            "Failed password for invalid user admin from 198.51.100.44 port 54120 ssh2",
            "pam_unix(sshd:auth): authentication failure for user root rhost=203.0.113.19",
            "Maximum authentication attempts exceeded from external peer 192.0.2.88",
        ),
        warn_log_templates=(
            "Connection slot utilization above 85% from unauthenticated client bursts",
        ),
        change_type="config_change",
        change_descriptions=(
            "Modified ingress firewall and auth rate-limiting jail thresholds",
            "Updated security throttle policy on authentication gateway",
        ),
        has_code_files=False,
        rationale_root_cause="Synthetic template corroborates credential-stuffing/auth failure telemetry with jail config change.",
        rationale_action="Template maps disabled auth rate limit policy to revert_config.",
    ),
    SyntheticTemplateSpec(
        template_id="tpl_access_control_misconfig",
        root_cause=RootCauseCategory.ACCESS_CONTROL_MISCONFIGURATION,
        recommended_action=RecommendedActionCategory.REVERT_CONFIG,
        requires_change_id=True,
        label_tier=LabelTier.SYNTHETIC_TEMPLATE,
        severity_choices=("P1", "P2"),
        primary_metric="http_403_rate_pct",
        secondary_metric="request_rate_rps",
        unit="percent",
        threshold=2.0,
        baseline_range=(0.1, 0.4),
        spike_range=(22.0, 58.0),
        alert_symptom_templates=(
            "HTTP 403 Forbidden rate surged to {val:.1f}% above {thresh:.1f}% threshold.",
            "Access denial responses spiked to {val:.1f}% across public routes.",
        ),
        error_log_templates=(
            "AH01276: Directory index forbidden by rule: /var/www/html/assets/",
            "client denied by server configuration: /srv/api/public/index.json",
            "ACL policy rejected GET request with HTTP 403 Forbidden",
        ),
        warn_log_templates=(
            "HTTP access policy table reloaded with updated Deny directives",
        ),
        change_type="config_change",
        change_descriptions=(
            "Tightened HTTP directory listing and ACL route permissions",
            "Updated RBAC gateway policy directives on edge virtual host",
        ),
        has_code_files=False,
        rationale_root_cause="Synthetic template pairs HTTP 403 rule-denial logs with ACL config change.",
        rationale_action="Template maps access-control config regression to revert_config.",
    ),
    SyntheticTemplateSpec(
        template_id="tpl_disk_exhaustion_volume",
        root_cause=RootCauseCategory.DISK_STORAGE_EXHAUSTION,
        recommended_action=RecommendedActionCategory.ESCALATE,
        requires_change_id=False,
        label_tier=LabelTier.SYNTHETIC_TEMPLATE,
        severity_choices=("P1", "P2"),
        primary_metric="disk_used_pct",
        secondary_metric="error_rate_pct",
        unit="percent",
        threshold=90.0,
        baseline_range=(64.0, 76.0),
        spike_range=(95.5, 99.9),
        alert_symptom_templates=(
            "Root volume utilization reached {val:.1f}% exceeding {thresh:.1f}% threshold.",
            "Critical storage capacity at {val:.1f}% with write I/O failures.",
        ),
        error_log_templates=(
            "OSError: [Errno 28] No space left on device writing WAL segment /var/lib/data/wal.004",
            "EXT4-fs error: failed to flush journal page; filesystem remounted read-only",
            "Write amplification failure: disk buffer flush aborted due to zero free blocks",
        ),
        warn_log_templates=(
            "Storage utilization crossed 90% watermark; log rotation lagging",
        ),
        change_type=None,
        change_descriptions=(),
        has_code_files=False,
        rationale_root_cause="Synthetic template models storage saturation telemetry paired with ENOSPC write failures.",
        rationale_action="Volume expansion or journal pruning requires human/platform operator escalation.",
        allow_missing_deploys_prob=0.35,
    ),
    SyntheticTemplateSpec(
        template_id="tpl_ambiguous_decoy_mixed",
        root_cause=RootCauseCategory.AMBIGUOUS_DECOY_INCIDENT,
        recommended_action=RecommendedActionCategory.ESCALATE,
        requires_change_id=False,
        label_tier=LabelTier.SYNTHETIC_TEMPLATE,
        severity_choices=("P1", "P2"),
        primary_metric="5xx_rate_pct",
        secondary_metric="latency_p99_ms",
        unit="percent",
        threshold=2.0,
        baseline_range=(0.1, 0.5),
        spike_range=(11.0, 26.0),
        alert_symptom_templates=(
            "Endpoint 5xx error ratio elevated to {val:.1f}% (threshold {thresh:.1f}%).",
            "Intermittent request failures rose to {val:.1f}% with mixed subsystem warnings.",
        ),
        error_log_templates=(
            "Downstream dependency returned HTTP 503 during payment verification step",
            "Transient timeout calling external validation endpoint after 1200ms",
        ),
        warn_log_templates=(
            "Multiple subsystems reported concurrent latency jitter across availability zones",
        ),
        change_type="ambiguous",
        change_descriptions=(
            "Routine dependency bump on unrelated telemetry exporter",
            "Concurrent config refresh and minor helper library release with no error trace match",
        ),
        has_code_files=True,
        rationale_root_cause="Synthetic decoy scenario mixes conflicting change metadata with non-localized downstream errors.",
        rationale_action="Conflicting/ambiguous evidence must escalate to human operators.",
    ),
    SyntheticTemplateSpec(
        template_id="tpl_unknown_insufficient_evidence",
        root_cause=RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE,
        recommended_action=RecommendedActionCategory.UNLABELED,
        requires_change_id=False,
        label_tier=LabelTier.UNLABELED,
        severity_choices=("P2", "P3"),
        primary_metric="error_rate_pct",
        secondary_metric=None,
        unit="percent",
        threshold=2.0,
        baseline_range=(0.1, 0.4),
        spike_range=(3.5, 9.0),
        alert_symptom_templates=(
            "Transient alert spike observed at {val:.1f}% (threshold {thresh:.1f}%) with sparse telemetry.",
            "Service reported brief anomaly ({val:.1f}%) while supporting streams were unavailable.",
        ),
        error_log_templates=(),
        warn_log_templates=(
            "Telemetry collector buffered partial heartbeat payload",
        ),
        change_type=None,
        change_descriptions=(),
        has_code_files=False,
        rationale_root_cause="Intentional sparse/missing-modality scenario; left UNKNOWN_INSUFFICIENT_EVIDENCE.",
        rationale_action="Insufficient evidence; target action preserved as UNLABELED.",
    ),
)


def _format_ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _generate_raw_artifacts(
    stage_dir: Path,
    spec: SyntheticTemplateSpec,
    *,
    variant_idx: int,
    variant_seed: int,
) -> Tuple[List[str], bool]:
    rng = random.Random(variant_seed)
    service = SYNTHETIC_SERVICES[(variant_idx + rng.randint(0, len(SYNTHETIC_SERVICES) - 1)) % len(SYNTHETIC_SERVICES)]
    incident_id = f"SYNTH-{spec.template_id.upper()[:8]}-{variant_idx + 1:03d}"

    base_date = datetime(2026, 10, 1, 8, 0, 0, tzinfo=timezone.utc) + timedelta(
        days=(variant_idx * 3 + rng.randint(0, 2)),
        hours=rng.randint(0, 14),
        minutes=rng.randint(0, 45),
    )
    triggered_at = base_date + timedelta(minutes=20)

    baseline_val = round(rng.uniform(*spec.baseline_range), 2)
    spike_val = round(rng.uniform(*spec.spike_range), 2)
    severity = rng.choice(spec.severity_choices)

    symptom_tmpl = rng.choice(spec.alert_symptom_templates)
    alert_desc = symptom_tmpl.format(val=spike_val, thresh=spec.threshold)
    alert_name = f"{service}-{spec.primary_metric.replace('_', '-')}-alert"

    alert_payload = {
        "incident_id": incident_id,
        "alert_name": alert_name,
        "service": service,
        "severity": severity,
        "triggered_at": _format_ts(triggered_at),
        "metric": spec.primary_metric,
        "value": spike_val,
        "threshold": spec.threshold,
        "description": alert_desc,
    }
    (stage_dir / "alert.json").write_bytes(json.dumps(alert_payload, indent=2).encode("utf-8"))

    # Decide intentional missing modalities
    missing_modalities: List[str] = []
    if spec.root_cause == RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE:
        # Systematically exercise missing logs, missing metrics, or both missing
        pattern = variant_idx % 3
        if pattern in (0, 2):
            missing_modalities.append("app.log")
        if pattern in (1, 2):
            missing_modalities.append("metrics.csv")
        missing_modalities.append("deploys.json")
    else:
        if spec.change_type is None and rng.random() < spec.allow_missing_deploys_prob:
            missing_modalities.append("deploys.json")

    use_extended_csv = (variant_idx % 2 == 1)

    # Generate app.log (including post-cutoff lines to verify cutoff filtering)
    if "app.log" not in missing_modalities:
        log_lines: List[str] = []
        pre_info_count = rng.randint(6, 18)
        for i in range(pre_info_count):
            t_info = base_date + timedelta(seconds=i * rng.randint(40, 60))
            if t_info >= triggered_at - timedelta(minutes=5):
                t_info = triggered_at - timedelta(minutes=6, seconds=pre_info_count - i)
            req_num = rng.randint(1000, 99999)
            log_lines.append(
                f"{_format_ts(t_info)} [INFO] {service}: req_id=REQ-{req_num:06d} health_check status=200 latency={rng.randint(8, 35)}ms"
            )

        for msg in spec.warn_log_templates:
            t_warn = triggered_at - timedelta(minutes=rng.randint(3, 5))
            log_lines.append(f"{_format_ts(t_warn)} [WARN] {service}: {msg}")

        err_count = rng.randint(3, 12) if spec.error_log_templates else 0
        for e_idx in range(err_count):
            t_err = triggered_at - timedelta(seconds=rng.randint(10, 240))
            err_msg = spec.error_log_templates[e_idx % len(spec.error_log_templates)]
            ip = f"10.{rng.randint(1, 250)}.{rng.randint(1, 250)}.{rng.randint(2, 250)}"
            log_lines.append(f"{_format_ts(t_err)} [ERROR] {service}: client={ip} {err_msg}")

        # Post-trigger line that MUST be excluded when ExtractionMode.ALERT_TIME is enforced
        t_future = triggered_at + timedelta(minutes=3)
        log_lines.append(
            f"{_format_ts(t_future)} [INFO] {service}: post_trigger_probe status=recovered_simulated"
        )
        log_lines.sort()
        (stage_dir / "app.log").write_bytes(("\n".join(log_lines) + "\n").encode("utf-8"))

    # Generate metrics.csv (alternating legacy_4col and extended_6col schemas)
    if "metrics.csv" not in missing_modalities:
        rows: List[List[str]] = []
        n_steps = rng.randint(8, 16)
        spike_start_idx = max(3, n_steps - rng.randint(3, 5))
        for step in range(n_steps):
            t_m = triggered_at - timedelta(minutes=(n_steps - 1 - step))
            if step < spike_start_idx:
                v = round(max(0.01, baseline_val + rng.uniform(-0.15 * baseline_val, 0.2 * baseline_val)), 2)
            else:
                frac = (step - spike_start_idx + 1) / max(1, (n_steps - spike_start_idx))
                v = round(baseline_val + frac * (spike_val - baseline_val) + rng.uniform(-0.3, 0.3), 2)
            if use_extended_csv:
                rows.append([_format_ts(t_m), spec.primary_metric, str(v), str(spec.threshold), spec.unit, "SYNTHETIC_TEMPLATE"])
            else:
                rows.append([_format_ts(t_m), service, spec.primary_metric, str(v)])

            if spec.secondary_metric:
                sec_val = round(rng.uniform(120.0, 2200.0) if step >= spike_start_idx else rng.uniform(25.0, 120.0), 2)
                sec_unit = "milliseconds" if "ms" in spec.secondary_metric else "count"
                if use_extended_csv:
                    rows.append([_format_ts(t_m), spec.secondary_metric, str(sec_val), "500.0", sec_unit, "SYNTHETIC_TEMPLATE"])
                else:
                    rows.append([_format_ts(t_m), service, spec.secondary_metric, str(sec_val)])

        # Post-cutoff point to verify cutoff filtering
        t_post = triggered_at + timedelta(minutes=2)
        if use_extended_csv:
            rows.append([_format_ts(t_post), spec.primary_metric, str(baseline_val), str(spec.threshold), spec.unit, "SYNTHETIC_TEMPLATE"])
        else:
            rows.append([_format_ts(t_post), service, spec.primary_metric, str(baseline_val)])

        with open(stage_dir / "metrics.csv", "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            if use_extended_csv:
                writer.writerow(["timestamp", "metric", "value", "threshold", "unit", "provenance"])
            else:
                writer.writerow(["timestamp", "service", "metric", "value"])
            writer.writerows(rows)

    # Generate deploys.json
    if "deploys.json" not in missing_modalities:
        events = []
        # Always include one unrelated background change on a different service
        other_svc = SYNTHETIC_SERVICES[(SYNTHETIC_SERVICES.index(service) + 3) % len(SYNTHETIC_SERVICES)]
        events.append(
            {
                "event_id": f"DEPLOY-{rng.randint(100, 499)}",
                "event_type": "deploy",
                "service": other_svc,
                "environment": "production",
                "timestamp": _format_ts(triggered_at - timedelta(minutes=rng.randint(60, 180))),
                "deployed_by": "ci-bot",
                "version": f"v1.{rng.randint(1, 9)}.{rng.randint(0, 9)}",
                "description": "Routine healthcheck telemetry dependency bump.",
                "risk": "low",
            }
        )

        if spec.change_type in ("deploy", "config_change"):
            chg_prefix = "DEPLOY" if spec.change_type == "deploy" else "CFG"
            ev = {
                "event_id": f"{chg_prefix}-{rng.randint(500, 999)}",
                "event_type": spec.change_type,
                "service": service,
                "environment": "production",
                "timestamp": _format_ts(triggered_at - timedelta(minutes=rng.randint(2, 12))),
                "deployed_by": "platform-ops",
                "version": f"v2.{rng.randint(0, 9)}.{rng.randint(0, 9)}",
                "description": rng.choice(spec.change_descriptions),
                "risk": rng.choice(("medium", "high")),
            }
            if spec.has_code_files:
                ev["changed_files"] = [f"src/handlers/Handler{variant_idx}.py"]
            events.append(ev)
        elif spec.change_type == "ambiguous":
            events.append(
                {
                    "event_id": f"CHG-{rng.randint(500, 999)}",
                    "event_type": rng.choice(("deploy", "config_change")),
                    "service": service,
                    "environment": "production",
                    "timestamp": _format_ts(triggered_at - timedelta(minutes=rng.randint(15, 35))),
                    "deployed_by": "ci-bot",
                    "version": f"v2.{rng.randint(0, 9)}.0",
                    "description": rng.choice(spec.change_descriptions),
                    "risk": "low",
                }
            )

        (stage_dir / "deploys.json").write_bytes(json.dumps(events, indent=2).encode("utf-8"))

    return missing_modalities, use_extended_csv


def generate_synthetic_record(
    spec: SyntheticTemplateSpec,
    *,
    variant_idx: int,
    master_seed: int,
    extraction_mode: ExtractionMode = ExtractionMode.ALERT_TIME,
) -> CanonicalIncidentRecord:
    # Use deterministic hash free of Python randomized PYTHONHASHSEED
    stable_offset = sum((idx + 1) * ord(ch) for idx, ch in enumerate(spec.template_id))
    variant_seed = master_seed + stable_offset * 1000 + variant_idx

    with tempfile.TemporaryDirectory() as tmp:
        stage_dir = Path(tmp) / f"{spec.template_id}_{variant_idx:03d}"
        stage_dir.mkdir(parents=True, exist_ok=True)
        missing_modalities, _ = _generate_raw_artifacts(
            stage_dir,
            spec,
            variant_idx=variant_idx,
            variant_seed=variant_seed,
        )

        def _det_prov(feat, fname: str):
            return feat.model_copy(
                update={
                    "provenance": feat.provenance.model_copy(
                        update={"source_file": f"synthetic://{spec.template_id}/{variant_idx:03d}/{fname}"}
                    )
                }
            )

        alert_features, raw_audit, alert_meta = extract_alert(
            stage_dir / "alert.json",
            extraction_mode=extraction_mode,
        )
        alert_features = _det_prov(alert_features, "alert.json")
        log_features = _det_prov(
            extract_logs(
                stage_dir / "app.log",
                service_name=alert_meta["service"],
                incident_id=alert_meta["incident_id"],
                triggered_at=alert_meta["triggered_at"],
                observation_cutoff=alert_meta["observation_cutoff"],
            ),
            "app.log",
        )
        telemetry_features = _det_prov(
            extract_telemetry(
                stage_dir / "metrics.csv",
                service_name=alert_meta["service"],
                triggered_at=alert_meta["triggered_at"],
                observation_cutoff=alert_meta["observation_cutoff"],
                alert_metric=alert_meta["metric"],
                alert_threshold=alert_meta["threshold"],
            ),
            "metrics.csv",
        )
        deploy_features = _det_prov(
            extract_deployments(
                stage_dir / "deploys.json",
                service_name=alert_meta["service"],
                incident_id=alert_meta["incident_id"],
                triggered_at=alert_meta["triggered_at"],
                observation_cutoff=alert_meta["observation_cutoff"],
                first_error_offset_seconds=log_features.first_error_offset_seconds,
            ),
            "deploys.json",
        )

        # Fail safe on sparse-evidence records that happened to drop logs & metrics
        if log_features.total_lines == 0 and telemetry_features.total_rows_parsed == 0:
            rc_cat = RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE
            ra_cat = RecommendedActionCategory.UNLABELED
            tier = LabelTier.UNLABELED
            rc_sources: List[LabelEvidenceSource] = []
            ra_sources: List[LabelEvidenceSource] = []
        else:
            rc_cat = spec.root_cause
            ra_cat = spec.recommended_action
            tier = spec.label_tier
            rc_sources = (
                [
                    LabelEvidenceSource(
                        source_file=f"synthetic://{spec.template_id}/alert.json",
                        source_sha256=alert_features.provenance.source_sha256,
                        evidence_kind="synthetic_template_rule",
                        excerpt=f"Generated by {spec.template_id} (variant={variant_idx}, seed={variant_seed})",
                    )
                ]
                if rc_cat != RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE
                else []
            )
            ra_sources = (
                [
                    LabelEvidenceSource(
                        source_file=f"synthetic://{spec.template_id}/policy",
                        source_sha256=alert_features.provenance.source_sha256,
                        evidence_kind="synthetic_template_rule",
                        excerpt=f"Template policy recommendation for {spec.template_id}",
                    )
                ]
                if ra_cat != RecommendedActionCategory.UNLABELED
                else []
            )

        lineage_id = f"template:{spec.template_id}"
        metadata = IncidentMetadata(
            incident_id=alert_meta["incident_id"],
            scenario_name=f"{spec.template_id}_{variant_idx:03d}",
            lineage_id=lineage_id,
            split_group=lineage_id,
            grouping_rationale=(
                f"All variants generated by '{spec.template_id}' share split_group='{lineage_id}' "
                "so related synthetic variants never cross evaluation boundaries."
            ),
            dataset_origin=DatasetOrigin.SYNTHETIC_AUGMENTED,
            extraction_mode=extraction_mode,
            service_raw=alert_meta["service"],
            triggered_at=alert_meta["triggered_at"],
            observation_cutoff=alert_meta["observation_cutoff"],
            raw_alert_audit=raw_audit,
            synthetic_metadata=SyntheticProvenanceMetadata(
                generator_name=GENERATOR_NAME,
                generator_version=GENERATOR_VERSION,
                template_id=spec.template_id,
                seed=variant_seed,
                variant_index=variant_idx,
                missing_modalities=sorted(missing_modalities),
            ),
        )

        features = IncidentFeatures(
            alert=alert_features,
            logs=log_features,
            telemetry=telemetry_features,
            deployments=deploy_features,
        )

        targets = IncidentTargetLabels(
            root_cause=RootCauseLabel(
                category=rc_cat,
                governance=LabelGovernance(
                    label_tier=tier,
                    verification_status=VerificationStatus.UNVERIFIED,
                    supporting_sources=rc_sources,
                    rationale=spec.rationale_root_cause,
                ),
            ),
            recommended_action=RecommendedActionLabel(
                action=ra_cat,
                requires_change_id_target=spec.requires_change_id,
                governance=LabelGovernance(
                    label_tier=tier,
                    verification_status=VerificationStatus.UNVERIFIED,
                    supporting_sources=ra_sources,
                    rationale=spec.rationale_action,
                ),
            ),
        )
        return CanonicalIncidentRecord(metadata=metadata, features=features, targets=targets)


def generate_synthetic_dataset(
    *,
    master_seed: int = 20261201,
    variants_per_template: int = 10,
    output_dir: Path = Path("data/ml"),
    extraction_mode: ExtractionMode = ExtractionMode.ALERT_TIME,
    generated_at: Optional[datetime] = None,
) -> tuple[Path, Path, List[CanonicalIncidentRecord], SyntheticManifest]:
    """Generate, validate, deduplicate, and write synthetic JSONL dataset + separate manifest."""
    if variants_per_template < 1:
        raise ValueError("variants_per_template must be >= 1")

    records: List[CanonicalIncidentRecord] = []
    for spec in SYNTHETIC_TEMPLATES:
        for v_idx in range(variants_per_template):
            records.append(
                generate_synthetic_record(
                    spec,
                    variant_idx=v_idx,
                    master_seed=master_seed,
                    extraction_mode=extraction_mode,
                )
            )

    validate_dataset(records)
    validate_no_duplicates(records)

    output_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = output_dir / "synthetic_incidents.jsonl"
    manifest_path = output_dir / "synthetic_manifest.json"

    jsonl_text = "\n".join(rec.model_dump_json() for rec in records) + "\n"
    jsonl_bytes = jsonl_text.encode("utf-8")
    jsonl_path.write_bytes(jsonl_bytes)

    manifest = build_synthetic_manifest(
        records,
        generator_name=GENERATOR_NAME,
        generator_version=GENERATOR_VERSION,
        master_seed=master_seed,
        config={
            "variants_per_template": variants_per_template,
            "template_count": len(SYNTHETIC_TEMPLATES),
            "extraction_mode": extraction_mode.value,
        },
        dataset_jsonl_path=jsonl_path,
        dataset_jsonl_sha256=sha256_bytes(jsonl_bytes),
        validation_failures=0,
        generated_at=generated_at or datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc),
    )
    manifest_path.write_bytes((manifest.model_dump_json(indent=2) + "\n").encode("utf-8"))

    if not verify_synthetic_manifest(manifest_path, jsonl_path):
        raise RuntimeError("Synthetic manifest verification failed immediately after build")

    return jsonl_path, manifest_path, records, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate controlled synthetic AEGIS ML v1.0 dataset.")
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--variants-per-template", type=int, default=10)
    parser.add_argument("--output-dir", type=Path, default=Path("data/ml"))
    args = parser.parse_args()

    jsonl_path, manifest_path, records, manifest = generate_synthetic_dataset(
        master_seed=args.seed,
        variants_per_template=args.variants_per_template,
        output_dir=args.output_dir,
    )
    print(f"Generated {len(records)} synthetic records -> {jsonl_path}")
    print(f"Manifest -> {manifest_path} (sha256={manifest.dataset_jsonl_sha256})")


if __name__ == "__main__":
    main()
