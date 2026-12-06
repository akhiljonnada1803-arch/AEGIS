"""
evidence_mcp_server.py — MCP Evidence Server (Synthetic Data Provider)

Exposes read-only tools for incident investigation:
- search_logs: Extract error patterns and search query hits in application logs.
- query_metrics: Identify anomaly onset times and peak metric values.
- get_deploy_history: Retrieve recent deployments and configuration changes near the alert time.
"""

from __future__ import annotations

import csv
import hmac
import json
import logging
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from security.privacy_gateway import PrivacyGateway
from security.structured_logging import get_structured_logger, log_event

_EVIDENCE_PRIVACY_GATEWAY = PrivacyGateway()
_ev_logger = get_structured_logger("evidence-mcp", "aegis.evidence_mcp")

from state import DEFAULT_INVESTIGATION_WINDOW_MINUTES, sanitize_evidence_text

try:
    from mcp.server import MCPServer
except Exception:
    try:
        from mcp.server.fastmcp import FastMCP as MCPServer
    except Exception:
        class MCPServer:
            def __init__(self, name):
                self.name = name
            def tool(self, *args, **kwargs):
                def decorator(f):
                    return f
                return decorator

try:
    from mcp.types import ToolAnnotations
except Exception:
    class ToolAnnotations:  # type: ignore
        def __init__(self, **kwargs):
            self.kwargs = kwargs


mcp = MCPServer("incident-evidence")

DATA_DIR = Path(__file__).resolve().parent / "data" / "incidents"


_SAFE_INCIDENT_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _is_safe_contained_incident_dir(candidate: Path, resolved_data_dir: Path) -> Optional[Path]:
    """Validate candidate stays strictly inside DATA_DIR without symlink escape."""
    if candidate.is_symlink():
        return None
    try:
        resolved = candidate.resolve()
    except (OSError, ValueError):
        return None
    if resolved == resolved_data_dir or resolved.parent != resolved_data_dir or not resolved.is_relative_to(resolved_data_dir):
        return None
    if resolved.is_dir() and (resolved / "alert.json").is_file():
        return resolved
    return None


def _resolve_incident_path(incident_identifier: str) -> Tuple[Optional[Path], Optional[str]]:
    """Finds the directory in data/incidents matching either folder name or alert incident_id.

    Returns (path, None) on success, or (None, error_message) on failure/ambiguity.
    """
    if not isinstance(incident_identifier, str):
        return None, "Security violation: invalid incident identifier."
    raw = incident_identifier.strip()
    if not raw:
        return None, "Empty incident identifier provided."

    decoded = urllib.parse.unquote(urllib.parse.unquote(raw)).strip()
    drive, _ = os.path.splitdrive(raw)
    drive_dec, _ = os.path.splitdrive(decoded)
    if (
        not decoded
        or "\x00" in raw
        or "\x00" in decoded
        or "%" in raw
        or raw != decoded
        or ".." in raw
        or ".." in decoded
        or any(sep in raw or sep in decoded for sep in ("/", "\\", ":"))
        or bool(drive)
        or bool(drive_dec)
        or os.path.isabs(raw)
        or os.path.isabs(decoded)
        or Path(raw).is_absolute()
        or Path(decoded).is_absolute()
        or raw.endswith(".")
        or not _SAFE_INCIDENT_IDENT_RE.fullmatch(decoded)
    ):
        return None, "Security violation: invalid or unsafe incident identifier rejected."

    ident = decoded
    resolved_data_dir = DATA_DIR.resolve()

    # 1. Direct directory match (e.g. "db_conn_leak", "bad_deploy", "memory_leak")
    direct = _is_safe_contained_incident_dir(DATA_DIR / ident, resolved_data_dir)
    if direct is not None:
        return direct, None
    if (DATA_DIR / ident).is_symlink():
        return None, "Security violation: symlink escape rejected for incident identifier."

    # 2. Scan all subdirectories in data/incidents (supports run IDs like IR-001-<8hex>)
    candidates_to_match = [ident]
    run_suffix_match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9_-]*)-[0-9a-f]{8,32}", ident)
    if run_suffix_match:
        base_ident = run_suffix_match.group(1)
        direct_base = _is_safe_contained_incident_dir(DATA_DIR / base_ident, resolved_data_dir)
        if direct_base is not None:
            return direct_base, None
        candidates_to_match.append(base_ident)

    matched_by_id: List[Path] = []
    matched_by_service: List[Path] = []

    if resolved_data_dir.is_dir():
        for cand in candidates_to_match:
            for d in sorted(resolved_data_dir.iterdir()):
                safe_d = _is_safe_contained_incident_dir(d, resolved_data_dir)
                if safe_d is None:
                    continue
                alert_file = safe_d / "alert.json"
                try:
                    with open(alert_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if (
                            data.get("incident_id") == cand
                            or data.get("alert_id") == cand
                        ):
                            matched_by_id.append(safe_d)
                        elif cand == ident and data.get("service") == cand:
                            matched_by_service.append(safe_d)
                except Exception:
                    continue
            if matched_by_id:
                break

    # Priority A: Exact alert_id / incident_id match
    if len(matched_by_id) == 1:
        return matched_by_id[0], None
    if len(matched_by_id) > 1:
        names = [d.name for d in matched_by_id]
        return None, f"Ambiguous incident identifier '{ident}' matches multiple scenarios by ID: {names}"

    # Priority B: Service name match (only if unambiguous)
    if len(matched_by_service) == 1:
        return matched_by_service[0], None
    if len(matched_by_service) > 1:
        names = [d.name for d in matched_by_service]
        return None, f"Ambiguous service '{ident}' matches multiple scenarios: {names}. Please specify exact alert_id or scenario name."

    return None, f"Incident not found: '{ident}'. No scenario folder or alert.json matches this identifier."


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def search_logs(
    incident_id: str,
    query: str = "",
    limit: int = 50,
    raw_window: bool = False,
) -> Dict[str, Any]:
    """Search application logs for an incident to detect error patterns and specific query matches.
    incident_id: The incident ID (e.g. IR-001) or directory name (e.g. db_conn_leak).
    query: Optional search keyword or error message filter.
    limit: Maximum number of sample matching lines to return.
    raw_window: If True, returns unfiltered error/query window lines for Context Engineering large-tool evaluation.
    """
    inc_dir, err = _resolve_incident_path(incident_id)
    if err:
        return {"success": False, "error": err}
    if not inc_dir:
        return {"success": False, "error": f"Incident not found: {incident_id}"}

    log_file = inc_dir / "app.log"
    if not log_file.exists():
        return {"success": False, "error": f"Log file missing for incident: {incident_id}"}

    known_error_counts: Dict[str, int] = {}
    dynamic_error_counts: Dict[str, int] = {}
    first_seen: Dict[str, str] = {}
    last_seen: Dict[str, str] = {}
    sample_matches: List[str] = []
    raw_lines: List[str] = []

    known_patterns = [
        "connection pool exhausted",
        "NullPointerException",
        "OutOfMemoryError",
        "timeout connecting",
        "HikariPool",
        "Database connection timeout",
        "Transaction rolled back",
        "Directory index forbidden by rule",
        "POSSIBLE BREAK-IN ATTEMPT",
        "Failed password for invalid user",
        "Invalid user",
    ]

    query_lower = query.strip().lower() if query else ""

    with open(log_file, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue

            # Query match filtering
            if query_lower and query_lower in line_str.lower():
                if len(sample_matches) < limit:
                    sample_matches.append(sanitize_evidence_text(line_str))
            if raw_window and (query_lower in line_str.lower() if query_lower else ("[ERROR]" in line_str or "[WARN]" in line_str or len(raw_lines) < 400)):
                raw_lines.append(sanitize_evidence_text(line_str))

            # Error pattern extraction (canonical known patterns, with [ERROR] dynamic fallback if unlisted)
            if "[ERROR]" in line_str or "[WARN]" in line_str:
                matched_key: Optional[str] = None
                for pattern in known_patterns:
                    if pattern.lower() in line_str.lower():
                        matched_key = pattern
                        break
                ts_match = re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", line_str)
                ts = ts_match.group() if ts_match else ""
                if matched_key is not None:
                    known_error_counts[matched_key] = known_error_counts.get(matched_key, 0) + 1
                    if ts:
                        if matched_key not in first_seen or ts < first_seen[matched_key]:
                            first_seen[matched_key] = ts
                        if matched_key not in last_seen or ts > last_seen[matched_key]:
                            last_seen[matched_key] = ts
                elif "[ERROR]" in line_str:
                    stripped = re.sub(r"^\S+\s+\[ERROR\]\s*", "", line_str)
                    dynamic_sig = sanitize_evidence_text(stripped.split(":")[0][:64]).strip() or "unclassified_error"
                    dynamic_error_counts[dynamic_sig] = dynamic_error_counts.get(dynamic_sig, 0) + 1
                    if ts:
                        if dynamic_sig not in first_seen or ts < first_seen[dynamic_sig]:
                            first_seen[dynamic_sig] = ts
                        if dynamic_sig not in last_seen or ts > last_seen[dynamic_sig]:
                            last_seen[dynamic_sig] = ts

    error_counts = known_error_counts if known_error_counts else dynamic_error_counts

    patterns = [
        {
            "error": k,
            "count": v,
            "first_seen": first_seen.get(k, ""),
            "last_seen": last_seen.get(k, ""),
        }
        for k, v in sorted(error_counts.items(), key=lambda x: -x[1])
    ]
    top_error = patterns[0]["error"] if patterns else ""
    total = sum(p["count"] for p in patterns)

    payload: Dict[str, Any] = {
        "success": True,
        "incident_id": incident_id,
        "patterns": patterns,
        "top_error": top_error,
        "total_errors": total,
        "sample_matches": sample_matches,
    }
    if raw_window:
        payload["raw_window_lines"] = raw_lines
        payload["raw_line_count"] = len(raw_lines)
    return _EVIDENCE_PRIVACY_GATEWAY.prepare_for_llm(payload).sanitized_payload


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def query_metrics(
    incident_id: str,
    metric: str = "",
    threshold: float = 0.0,
    inject_timeout: bool = False,
    post_fix: bool = False,
    proposal_id: str = "",
    service: str = "",
    execution_id: str = "",
) -> Dict[str, Any]:
    """Retrieve metric anomalies and threshold crossing times for an incident.
    incident_id: The incident ID or directory name.
    metric: Optional specific metric to filter (e.g. error_rate_pct, db_connections_active).
    threshold: Optional custom threshold to evaluate against.
    inject_timeout: If True (or AEGIS_INJECT_METRICS_TIMEOUT=1), simulates a metrics backend timeout for failure-drill testing.
    post_fix: If True, overlays applied per-incident synthetic remediation state transitions onto current metric readings.
    """
    if inject_timeout or os.environ.get("AEGIS_INJECT_METRICS_TIMEOUT", "").strip() == "1":
        log_event(_ev_logger, logging.WARNING, "mcp.tool.timeout", incident_id=incident_id, tool="query_metrics")
        return {
            "success": False,
            "status": "timeout",
            "incident_id": incident_id,
            "error": "TIMEOUT: metrics tool did not respond within 30s; fall back to logs-only analysis and apply confidence penalty (0.85x).",
        }

    inc_s = (incident_id or "").strip()
    inc_dir, err = _resolve_incident_path(inc_s)
    if err:
        return {"success": False, "error": err}
    if not inc_dir:
        return {"success": False, "error": f"Incident not found: {incident_id}"}

    if post_fix:
        from outcome_model import evaluate_outcome, get_incident_operations, load_runtime_state, resolve_runtime_state_path

        alert_service = ""
        alert_f = inc_dir / "alert.json"
        if alert_f.exists():
            try:
                alert_data = json.loads(alert_f.read_text(encoding="utf-8"))
                if isinstance(alert_data, dict):
                    alert_service = str(alert_data.get("service") or "").strip()
            except Exception:
                alert_service = ""

        req_svc = (service or "").strip()
        expected_svc = req_svc or alert_service
        ops: List[Dict[str, Any]] = []
        if not (alert_service and req_svc and req_svc != alert_service):
            r_state = load_runtime_state(resolve_runtime_state_path())
            ops = get_incident_operations(
                r_state,
                incident_id=inc_s,
                expected_service=expected_svc,
                expected_target=expected_svc,
                expected_proposal_id=(proposal_id or "").strip(),
                expected_execution_id=(execution_id or "").strip(),
            )
        if ops and (inc_dir / "outcomes.json").exists():
            latest = ops[-1]
            eval_res = evaluate_outcome(
                inc_dir,
                action=latest.get("action", ""),
                change_id=latest.get("change_id", ""),
                target=latest.get("target", ""),
                service=latest.get("service", ""),
                incident_id=inc_s,
                proposal_id=latest.get("proposal_id", ""),
                execution_id=latest.get("execution_id", ""),
                operation_id=latest.get("operation_id", ""),
            )
            post_anomalies = [] if eval_res.get("verdict") == "recovered" else [{
                "metric": eval_res.get("metric_checked"),
                "peak_value": eval_res.get("post_fix_value"),
                "threshold": eval_res.get("threshold"),
                "status": eval_res.get("verdict"),
            }]
            return _EVIDENCE_PRIVACY_GATEWAY.prepare_for_llm({
                "success": True,
                "incident_id": inc_s,
                "post_fix": True,
                "metric_checked": eval_res.get("metric_checked"),
                "current_value": eval_res.get("post_fix_value"),
                "threshold": eval_res.get("threshold"),
                "verdict": eval_res.get("verdict"),
                "anomalies": post_anomalies,
                "service_state": latest.get("service_state"),
            }).sanitized_payload

    metrics_file = inc_dir / "metrics.csv"
    if not metrics_file.exists():
        return {"success": False, "error": f"Metrics file missing for incident: {incident_id}"}

    default_thresholds = {
        "error_rate_pct": 2.0,
        "5xx_rate_pct": 2.0,
        "db_connections_active": 9.0,
        "mem_used_pct": 85.0,
        "latency_p99_ms": 500.0,
    }

    series: Dict[str, List[tuple]] = {}
    with open(metrics_file, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            m = row.get("metric", "")
            if not m:
                continue
            if metric and m != metric:
                continue
            if m not in series:
                series[m] = []
            try:
                series[m].append((row["timestamp"], float(row["value"])))
            except (ValueError, KeyError):
                continue

    anomalies: List[Dict[str, Any]] = []
    for m_name, values in series.items():
        thresh = threshold if threshold > 0.0 else default_thresholds.get(m_name, 0.0)
        crossed_at = None
        peak = max(v for _, v in values) if values else 0.0
        for ts, val in sorted(values):
            if thresh > 0.0 and val > thresh and crossed_at is None:
                crossed_at = ts
        if crossed_at or (thresh == 0.0 and peak > 0.0):
            anomalies.append({
                "metric": m_name,
                "threshold_crossed_at": crossed_at,
                "peak_value": peak,
                "threshold": thresh,
            })

    payload = {
        "success": True,
        "incident_id": incident_id,
        "anomalies": anomalies,
    }
    return _EVIDENCE_PRIVACY_GATEWAY.prepare_for_llm(payload).sanitized_payload


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_deploy_history(
    incident_id: str,
    service: str = "",
    window_minutes: int = DEFAULT_INVESTIGATION_WINDOW_MINUTES,
) -> Dict[str, Any]:
    """Retrieve recent deployments and config changes for an incident within a time window.
    incident_id: The incident ID or directory name.
    service: Optional service name filter.
    window_minutes: Time window in minutes before the alert to consider (defaults to 240 minutes / 4 hours to catch slow-accumulating leaks and config changes).
    """
    inc_dir, err = _resolve_incident_path(incident_id)
    if err:
        return {"success": False, "error": err}
    if not inc_dir:
        return {"success": False, "error": f"Incident not found: {incident_id}"}

    deploys_file = inc_dir / "deploys.json"
    if not deploys_file.exists():
        return {"success": False, "error": f"Deploys file missing for incident: {incident_id}"}

    alert_time_str = "2026-11-20T09:02:00Z"
    alert_file = inc_dir / "alert.json"
    if alert_file.exists():
        try:
            with open(alert_file, "r", encoding="utf-8") as f:
                alert_data = json.load(f)
                alert_time_str = alert_data.get("triggered_at", alert_time_str)
        except Exception:
            pass

    with open(deploys_file, "r", encoding="utf-8") as f:
        deploys = json.load(f)

    alert_dt = datetime.fromisoformat(alert_time_str.replace("Z", "+00:00"))
    window_start = alert_dt - timedelta(minutes=window_minutes)

    suspect_changes: List[Dict[str, Any]] = []
    all_recent: List[Dict[str, Any]] = []

    for d in deploys:
        if service and d.get("service") and d.get("service") != service:
            continue
        ts = d.get("timestamp") or d.get("time", "")
        if not ts:
            continue
        try:
            d_dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except Exception:
            continue

        if window_start <= d_dt <= alert_dt:
            all_recent.append(d)
            etype = d.get("event_type") or d.get("type", "")
            if etype in ("config_change", "deploy"):
                suspect_changes.append(d)

    payload = {
        "success": True,
        "incident_id": incident_id,
        "suspect_changes": suspect_changes,
        "all_recent": all_recent,
    }
    return _EVIDENCE_PRIVACY_GATEWAY.prepare_for_llm(payload).sanitized_payload


def validate_evidence_mcp_startup(transport: str, token: str, env: Optional[Dict[str, str]] = None) -> None:
    """Fail closed when Evidence MCP HTTP/SSE transport has no EVIDENCE_MCP_TOKEN.

    Unauthenticated network startup is permitted ONLY outside production when
    ALLOW_INSECURE_MCP_DEV=1 is explicitly set. Production never allows this override.
    """
    e = env if env is not None else os.environ
    is_network = transport in ("sse", "--sse", "streamable-http", "--streamable-http")
    is_prod = (
        str(e.get("PRODUCTION_MODE", "")).strip() == "1"
        or str(e.get("AEGIS_ENV", "")).strip().lower() == "production"
    )
    if not is_network or (token or "").strip():
        return
    if is_prod:
        raise RuntimeError(
            "Security startup failure: EVIDENCE_MCP_TOKEN is required for Evidence MCP network transport in production."
        )
    if str(e.get("ALLOW_INSECURE_MCP_DEV", "")).strip() != "1":
        raise RuntimeError(
            "Security startup failure: EVIDENCE_MCP_TOKEN is required for Evidence MCP network transport "
            "(set ALLOW_INSECURE_MCP_DEV=1 only for explicit unauthenticated local development)."
        )


class BearerAuthMiddleware:
    """ASGI middleware enforcing Authorization: Bearer <token> when EVIDENCE_MCP_TOKEN is configured."""
    def __init__(self, app: Any, token: str):
        self.app = app
        self.token = token.strip()

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            headers = dict(scope.get("headers", []))
            auth_header = headers.get(b"authorization", b"").decode("utf-8", errors="replace").strip()
            expected = f"Bearer {self.token}" if self.token else ""
            is_valid = bool(self.token and hmac.compare_digest(auth_header, expected))
            if not is_valid:
                log_event(_ev_logger, logging.WARNING, "mcp.auth.failed", outcome="unauthorized", path=scope.get("path"))
                body = json.dumps({"error": "Unauthorized: invalid or missing bearer token"}).encode("utf-8")
                await send({
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        [b"content-type", b"application/json"],
                        [b"content-length", str(len(body)).encode("ascii")],
                    ],
                })
                await send({
                    "type": "http.response.body",
                    "body": body,
                })
                return
        await self.app(scope, receive, send)


if __name__ == "__main__":
    transport = sys.argv[1] if len(sys.argv) > 1 else "stdio"
    token = os.environ.get("EVIDENCE_MCP_TOKEN", "").strip()
    validate_evidence_mcp_startup(transport, token)
    log_event(
        _ev_logger,
        logging.INFO,
        "mcp.security.mode",
        outcome="ready",
        transport=transport,
        production_mode=(
            os.environ.get("PRODUCTION_MODE", "").strip() == "1"
            or os.environ.get("AEGIS_ENV", "").strip().lower() == "production"
        ),
        inject_metrics_timeout=os.environ.get("AEGIS_INJECT_METRICS_TIMEOUT", "0").strip() == "1",
    )
    if transport in ("sse", "--sse"):
        port = int(sys.argv[2]) if len(sys.argv) > 2 else 8791
        host = "127.0.0.1"
        log_event(_ev_logger, logging.INFO, "mcp.server.starting", outcome="starting", transport="sse", port=port)
        if token:
            log_event(_ev_logger, logging.INFO, "mcp.auth.enabled", outcome="enabled", transport="sse", port=port)
            import anyio
            import uvicorn

            starlette_app = mcp.sse_app(host=host)
            authed_app = BearerAuthMiddleware(starlette_app, token)
            config = uvicorn.Config(authed_app, host=host, port=port, log_level="info")
            server = uvicorn.Server(config)
            anyio.run(server.serve)
        else:
            mcp.run(transport="sse", host=host, port=port)
    elif transport in ("streamable-http", "--streamable-http"):
        port = int(sys.argv[2]) if len(sys.argv) > 2 else 8791
        host = "127.0.0.1"
        log_event(_ev_logger, logging.INFO, "mcp.server.starting", outcome="starting", transport="streamable-http", port=port)
        if token:
            log_event(_ev_logger, logging.INFO, "mcp.auth.enabled", outcome="enabled", transport="streamable-http", port=port)
            import anyio
            import uvicorn

            starlette_app = mcp.streamable_http_app()
            authed_app = BearerAuthMiddleware(starlette_app, token)
            config = uvicorn.Config(authed_app, host=host, port=port, log_level="info")
            server = uvicorn.Server(config)
            anyio.run(server.serve)
        else:
            mcp.run(transport="streamable-http", host=host, port=port)
    else:
        mcp.run(transport="stdio")

