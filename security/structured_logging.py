"""Shared structured JSON logging, correlation context, and secret sanitization for AEGIS 2.0."""

from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import secrets
import sys
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, Tuple

from state import sanitize_evidence_text

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_MAX_LOG_STR_LEN = 512

_SENSITIVE_ENV_KEYS = (
    "EVIDENCE_MCP_TOKEN",
    "ACTIONS_MCP_TOKEN",
    "INTEL_MCP_TOKEN",
    "APPROVAL_SIGNING_SECRET",
    "AEGIS_OPERATOR_PASSWORD",
    "AEGIS_DATA_ENCRYPTION_KEY",
    "GEMINI_API_KEY",
)

_request_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("aegis_request_id", default=None)
_correlation_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("aegis_correlation_id", default=None)


def validate_or_generate_request_id(incoming: Optional[str]) -> str:
    """Validate incoming X-Request-ID (1-64 safe chars) or generate a 32-hex cryptographic ID."""
    cand = (incoming or "").strip()
    if cand and _REQUEST_ID_RE.match(cand):
        return cand
    return secrets.token_hex(16)


def set_correlation_context(
    request_id: Optional[str],
    correlation_id: Optional[str] = None,
) -> Tuple[contextvars.Token[Optional[str]], contextvars.Token[Optional[str]]]:
    t_req = _request_id_var.set(request_id)
    t_cor = _correlation_id_var.set(correlation_id or request_id)
    return t_req, t_cor


def reset_correlation_context(
    tokens: Tuple[contextvars.Token[Optional[str]], contextvars.Token[Optional[str]]],
) -> None:
    t_req, t_cor = tokens
    _request_id_var.reset(t_req)
    _correlation_id_var.reset(t_cor)


def get_correlation_context() -> Tuple[Optional[str], Optional[str]]:
    return _request_id_var.get(), _correlation_id_var.get()


def run_with_current_context(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Callable[[], Any]:
    """Capture current contextvars so background worker threads inherit request/correlation IDs."""
    ctx = contextvars.copy_context()

    def _runner() -> Any:
        return ctx.run(fn, *args, **kwargs)

    return _runner


def sanitize_log_text(value: Any, max_len: int = _MAX_LOG_STR_LEN) -> str:
    """Sanitize tokens, credentials, PII, and truncate raw payloads before logging or persistence."""
    if value is None:
        return ""
    s = sanitize_evidence_text(str(value))
    for env_key in _SENSITIVE_ENV_KEYS:
        secret_val = os.environ.get(env_key, "").strip()
        if secret_val and len(secret_val) >= 6 and secret_val in s:
            s = s.replace(secret_val, "***REDACTED_SECRET***")
    if len(s) > max_len:
        s = s[:max_len] + "...[truncated]"
    return s


def _sanitize_json_value(val: Any) -> Any:
    if val is None or isinstance(val, (bool, int, float)):
        return val
    if isinstance(val, str):
        return sanitize_log_text(val)
    if isinstance(val, dict):
        return {str(k): _sanitize_json_value(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_sanitize_json_value(v) for v in val]
    return sanitize_log_text(str(val))


class JsonLogFormatter(logging.Formatter):
    """Formats Python LogRecord instances into single-line JSON with consistent AEGIS fields."""

    def __init__(self, service: str) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        req_id, cor_id = get_correlation_context()
        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": getattr(record, "aegis_service", self.service),
            "logger": record.name,
            "event_type": getattr(record, "event_type", None) or sanitize_log_text(record.getMessage(), 128),
            "request_id": getattr(record, "request_id", None) or req_id,
            "correlation_id": getattr(record, "correlation_id", None) or cor_id,
            "incident_id": getattr(record, "incident_id", None),
            "approval_id": getattr(record, "approval_id", None),
            "proposal_id": getattr(record, "proposal_id", None),
            "operation_id": getattr(record, "operation_id", None),
            "outcome": getattr(record, "outcome", None),
            "duration_ms": getattr(record, "duration_ms", None),
            "error": None,
        }
        err_val = getattr(record, "error", None)
        if err_val is not None:
            payload["error"] = sanitize_log_text(err_val)
        elif record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            payload["error"] = sanitize_log_text(f"{type(exc).__name__}: {exc}")

        extra_fields = getattr(record, "aegis_extra", None)
        if isinstance(extra_fields, dict):
            for k, v in extra_fields.items():
                if k not in payload:
                    payload[k] = _sanitize_json_value(v)

        return json.dumps(payload, separators=(",", ":"), default=str)


def get_structured_logger(service: str, name: Optional[str] = None) -> logging.Logger:
    """Return a logger configured with a single JsonLogFormatter StreamHandler (no duplicates)."""
    logger_name = name or f"aegis.{service}"
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not any(isinstance(getattr(h, "formatter", None), JsonLogFormatter) for h in logger.handlers):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JsonLogFormatter(service=service))
        logger.addHandler(handler)
    return logger


def log_event(
    logger: logging.Logger,
    level: int,
    event_type: str,
    *,
    request_id: Optional[str] = None,
    correlation_id: Optional[str] = None,
    incident_id: Optional[str] = None,
    approval_id: Optional[str] = None,
    proposal_id: Optional[str] = None,
    operation_id: Optional[str] = None,
    outcome: Optional[str] = None,
    duration_ms: Optional[float] = None,
    error: Optional[Any] = None,
    **extra: Any,
) -> None:
    """Emit a structured JSON log record with current correlation context."""
    req_ctx, cor_ctx = get_correlation_context()
    logger.log(
        level,
        event_type,
        extra={
            "event_type": event_type,
            "request_id": request_id or req_ctx,
            "correlation_id": correlation_id or cor_ctx,
            "incident_id": incident_id,
            "approval_id": approval_id,
            "proposal_id": proposal_id,
            "operation_id": operation_id,
            "outcome": outcome,
            "duration_ms": round(duration_ms, 2) if isinstance(duration_ms, (int, float)) else None,
            "error": error,
            "aegis_extra": extra if extra else None,
        },
    )
