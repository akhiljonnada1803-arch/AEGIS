import hashlib
import hmac
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

import logging
from state import (
    ALLOWED_REMEDIATION_ACTIONS,
    ALLOWED_REMEDIATION_TARGETS,
    SERVICE_ALLOWED_ACTIONS,
    build_canonical_action_payload,
    compute_action_payload_hash,
    resolve_production_mode,
    sanitize_evidence_text,
    verify_approval_token,
)
from security.structured_logging import get_structured_logger, log_event
from storage.approval_store import SQLiteApprovalStore
from storage.encrypted_records import append_jsonl_record, read_jsonl_records

_act_logger = get_structured_logger("actions-mcp", "aegis.actions_mcp")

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

mcp = MCPServer("incident-actions")

ALLOWED_ACTIONS = ALLOWED_REMEDIATION_ACTIONS
ALLOWED_TARGETS = ALLOWED_REMEDIATION_TARGETS
_APPROVAL_CONSUME_LOCK = threading.Lock()


def _is_production_mode(env: Optional[Dict[str, str]] = None) -> bool:
    """Returns True when production mode is active or contradictory (fail-closed)."""
    is_prod, prod_err = resolve_production_mode(env)
    return is_prod or (prod_err is not None)


def resolve_enforcement_policy(env: Optional[Dict[str, str]] = None) -> tuple[bool, bool, Optional[str]]:
    """Resolve (enforce_validation, enforce_approval, policy_error) using fail-closed defaults.

    Both controls default to ON even when env variables are unset or malformed.
    Disabling either control is permitted ONLY outside production when both
    ALLOW_UNENFORCED_DEV=1 and ENFORCE_<CONTROL>=0 are explicitly configured.
    Any opt-out attempt or contradictory configuration in production fails closed.
    """
    e = env if env is not None else os.environ
    is_prod, prod_err = resolve_production_mode(e)
    dev_opt_out = str(e.get("ALLOW_UNENFORCED_DEV", "")).strip() == "1"
    raw_val = e.get("ENFORCE_VALIDATION")
    raw_appr = e.get("ENFORCE_APPROVAL")
    val_off = raw_val is not None and str(raw_val).strip() == "0"
    appr_off = raw_appr is not None and str(raw_appr).strip() == "0"

    if (is_prod or prod_err) and (dev_opt_out or val_off or appr_off):
        return (
            True,
            True,
            "Security enforcement failure: disabling validation/approval enforcement or setting "
            "ALLOW_UNENFORCED_DEV=1 is forbidden in production mode.",
        )
    if prod_err:
        return True, True, prod_err

    enforce_val = not (not is_prod and dev_opt_out and val_off)
    enforce_appr = not (not is_prod and dev_opt_out and appr_off)
    return enforce_val, enforce_appr, None


def is_rust_ledger_index_enabled() -> bool:
    """Returns True only when AEGIS_USE_RUST_LEDGER_INDEX=1 (default is '0')."""
    return os.environ.get("AEGIS_USE_RUST_LEDGER_INDEX", "0").strip() == "1"


def _can_use_rust_ledger_index() -> bool:
    """Never use Rust index when encryption-at-rest or strict encrypted read is enabled."""
    if not is_rust_ledger_index_enabled():
        return False
    if os.environ.get("AEGIS_ENCRYPT_AT_REST", "0").strip() == "1":
        return False
    if os.environ.get("AEGIS_STRICT_ENCRYPTED_READ", "0").strip() == "1":
        return False
    return True


def get_fixes_log_path() -> Path:
    env_path = os.environ.get("APPLIED_FIXES_PATH", "").strip()
    if env_path:
        return Path(env_path).resolve()
    return Path(__file__).resolve().parent / "applied_fixes.jsonl"


def get_validations_path() -> Path:
    env_path = os.environ.get("VALIDATIONS_PATH", "").strip()
    if env_path:
        return Path(env_path).resolve()
    return Path(__file__).resolve().parent / "validations.jsonl"


@mcp.tool(annotations=ToolAnnotations(destructiveHint=True))
def apply_fix(
    action: str,
    target: str = "",
    change_id: str = "",
    reason: str = "",
    incident_id: str = "",
    proposal_id: str = "",
    target_service: str = "",
    approval_token: str = "",
    environment: str = "",
    config_key: str = "",
    expected_current_value: Any = None,
    proposed_value: Any = None,
    rollback_params: Optional[Dict[str, Any]] = None,
    action_payload_hash: str = "",
) -> dict:
    """Apply an approved remediation (SIMULATED: only writes a record, changes nothing real).
    action: one of revert_config, rollback_deploy, restart_service, scale_down.
    target: the service name, for example checkout-api.
    change_id: the config change or deploy being reverted, for example CFG-204.
    reason: one sentence of evidence for the fix.
    incident_id: incident identifier bound to the validation record.
    proposal_id: unique proposal/action identifier bound to the validation record.
    target_service: optional alias for target service name.
    approval_token: HMAC-signed human approval authorization token.
    """
    eff_target = (target_service or target or "").strip()
    if action not in ALLOWED_ACTIONS:
        return {"status": "rejected", "reason": f"Unknown action: {action}"}
    if eff_target not in ALLOWED_TARGETS:
        return {"status": "rejected", "reason": f"Unknown target: {eff_target}"}
    if action not in SERVICE_ALLOWED_ACTIONS.get(eff_target, set()):
        return {
            "status": "rejected",
            "reason": f"Action '{action}' is not allowed for target service '{eff_target}'.",
        }

    inc_s = (incident_id or "").strip()
    prop_s = (proposal_id or "").strip()
    act_s = action.strip()
    tgt_s = eff_target
    cid_s = (change_id or "").strip()
    env_s = (environment or "").strip().lower()
    key_s = (config_key or "").strip()
    explicit_hash = (action_payload_hash or "").strip()
    has_explicit_payload = any(
        [
            bool(env_s),
            bool(key_s),
            expected_current_value is not None,
            proposed_value is not None,
            bool(rollback_params),
        ]
    )
    caller_payload_hash = ""
    if has_explicit_payload:
        caller_payload = build_canonical_action_payload(
            action=act_s,
            target=tgt_s,
            change_id=cid_s,
            environment=env_s,
            config_key=key_s,
            expected_current_value=expected_current_value,
            proposed_value=proposed_value,
            rollback_params=rollback_params,
        )
        caller_payload_hash = compute_action_payload_hash(caller_payload)
        if explicit_hash and not hmac.compare_digest(explicit_hash, caller_payload_hash):
            return {
                "status": "rejected",
                "reason": "Payload integrity failed: provided action_payload_hash does not match action parameters.",
            }
    eff_payload_hash = caller_payload_hash or explicit_hash

    enforce_val, enforce_appr, policy_err = resolve_enforcement_policy()
    if policy_err:
        return {"status": "rejected", "reason": policy_err}

    # Server-side validation enforcement (fail-closed ON by default)
    if enforce_val:
        if not inc_s or not prop_s:
            return {
                "status": "rejected",
                "reason": (
                    "Validation enforcement failed: Missing required binding fields "
                    "'incident_id' and/or 'proposal_id'. validate_proposal and apply_fix must share exact binding IDs."
                ),
            }
        vpath = get_validations_path()
        bound_key = f"{inc_s}|{prop_s}|{act_s}|{tgt_s}|{cid_s}"
        bound_sha = hashlib.sha256(bound_key.encode("utf-8")).hexdigest()
        legacy_sha = hashlib.sha256(f"{act_s}|{tgt_s}|{cid_s}".encode("utf-8")).hexdigest()

        # Check for duplicate/replayed proposal_id already executed in applied_fixes.jsonl
        fixes_log = get_fixes_log_path()
        if prop_s and fixes_log.exists():
            used_rust_fix_scan = False
            if _can_use_rust_ledger_index():
                try:
                    import aegis_rust_engine  # type: ignore[import-not-found]

                    exists, _ = aegis_rust_engine.check_applied_fix_exists(str(fixes_log), prop_s, "")
                    used_rust_fix_scan = True
                    if exists:
                        return {
                            "status": "rejected",
                            "reason": f"Validation enforcement failed: Duplicate/replayed proposal_id '{prop_s}' already executed.",
                        }
                except Exception:
                    used_rust_fix_scan = False
            if not used_rust_fix_scan:
                try:
                    for frec in read_jsonl_records(fixes_log):
                        if frec.get("proposal_id") == prop_s:
                            return {
                                "status": "rejected",
                                "reason": f"Validation enforcement failed: Duplicate/replayed proposal_id '{prop_s}' already executed.",
                            }
                except Exception as e:
                    return {
                        "status": "rejected",
                        "reason": f"Validation enforcement failed: Could not read/decrypt fixes ledger: {e}",
                    }

        matching_records = []
        if vpath.exists():
            candidate_records = None
            if _can_use_rust_ledger_index():
                try:
                    import aegis_rust_engine  # type: ignore[import-not-found]

                    raw_candidates = aegis_rust_engine.find_validation_records(str(vpath), inc_s, prop_s)
                    candidate_records = json.loads(raw_candidates)
                except Exception:
                    candidate_records = None
            try:
                source_records = candidate_records if candidate_records is not None else read_jsonl_records(vpath)
                for rec in source_records:
                    rec_sha = rec.get("sha256", "")
                    rec_inc = (rec.get("incident_id") or "").strip()
                    rec_prop = (rec.get("proposal_id") or rec.get("action_id") or "").strip()
                    rec_act = (rec.get("action") or "").strip()
                    rec_tgt = (rec.get("target_service") or rec.get("target") or "").strip()
                    rec_cid = (rec.get("change_id") or "").strip()

                    # Reject cross-incident or cross-proposal mismatches explicitly
                    if rec_inc != inc_s or rec_prop != prop_s:
                        continue
                    if rec_act != act_s or rec_tgt != tgt_s or rec_cid != cid_s:
                        continue

                    expected_sha = bound_sha if (rec_inc or rec_prop or "incident_id" in rec) else legacy_sha
                    if rec_sha == expected_sha:
                        matching_records.append(rec)
            except Exception as e:
                return {
                    "status": "rejected",
                    "reason": f"Validation enforcement error reading validations log: {e}",
                }

        if not matching_records:
            return {
                "status": "rejected",
                "reason": (
                    f"Validation enforcement failed: No prior validation record found for "
                    f"incident_id='{inc_s}', proposal_id='{prop_s}', action='{act_s}', target='{tgt_s}', change_id='{cid_s}'. "
                    f"validate_proposal must be called before apply_fix."
                ),
            }

        last_rec = matching_records[-1]
        rec_status = last_rec.get("status")
        rec_time = last_rec.get("timestamp")
        if rec_time is None:
            utc_str = last_rec.get("utc_time", "")
            try:
                rec_time = time.mktime(time.strptime(utc_str, "%Y-%m-%dT%H:%M:%SZ"))
            except Exception:
                rec_time = 0

        age_seconds = time.time() - rec_time
        if age_seconds > 600:
            return {
                "status": "rejected",
                "reason": (
                    f"Validation enforcement failed: Prior validation record for action='{act_s}', "
                    f"target='{tgt_s}', change_id='{cid_s}' is stale ({int(age_seconds)}s > 600s limit)."
                ),
            }

        if rec_status not in ("passed", "warning"):
            return {
                "status": "rejected",
                "reason": (
                    f"Validation enforcement failed: Prior validation record for action='{act_s}', "
                    f"target='{tgt_s}', change_id='{cid_s}' has status '{rec_status}'. "
                    f"Only 'passed' or 'warning' validations permit remediation."
                ),
            }

        rec_payload_hash = str(last_rec.get("action_payload_hash") or "").strip()
        if eff_payload_hash and rec_payload_hash and not hmac.compare_digest(eff_payload_hash, rec_payload_hash):
            return {
                "status": "rejected",
                "reason": (
                    "Validation enforcement failed: action_payload_hash mismatch between "
                    "validated proposal and execution parameters."
                ),
            }

    # Server-side human approval authorization enforcement (fail-closed ON by default)
    approval_payload: dict = {}
    if enforce_appr:
        ok_appr, approval_payload, appr_err = verify_approval_token(
            token=approval_token,
            expected_incident_id=inc_s,
            expected_proposal_id=prop_s,
            expected_action=act_s,
            expected_target=tgt_s,
            expected_change_id=cid_s,
            expected_action_payload_hash=eff_payload_hash,
        )
        if not ok_appr:
            return {"status": "rejected", "reason": appr_err}

    appr_id = approval_payload.get("approval_id", "")
    op_id = str(uuid.uuid4())
    record = {
        "operation_id": op_id,
        "execution_id": op_id,
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "incident_id": inc_s,
        "proposal_id": prop_s,
        "approval_id": appr_id,
        "approver": approval_payload.get("approver", ""),
        "action": act_s,
        "service": tgt_s,
        "target": tgt_s,
        "change_id": cid_s,
        "reason": (reason or "")[:256],
        "mode": "SIMULATION",
    }

    with _APPROVAL_CONSUME_LOCK:
        target_log = get_fixes_log_path()
        if enforce_appr and appr_id and target_log.exists():
            used_rust_appr_scan = False
            if _can_use_rust_ledger_index():
                try:
                    import aegis_rust_engine  # type: ignore[import-not-found]

                    exists, match_kind = aegis_rust_engine.check_applied_fix_exists(str(target_log), prop_s, appr_id)
                    used_rust_appr_scan = True
                    if exists:
                        if match_kind == "approval_id":
                            return {
                                "status": "rejected",
                                "reason": f"Approval enforcement failed: Replayed approval_id '{appr_id}' already consumed.",
                            }
                        return {
                            "status": "rejected",
                            "reason": f"Approval enforcement failed: Duplicate proposal_id '{prop_s}' already executed.",
                        }
                except Exception:
                    used_rust_appr_scan = False
            if not used_rust_appr_scan:
                try:
                    for frec in read_jsonl_records(target_log):
                        if frec.get("approval_id") == appr_id:
                            return {
                                "status": "rejected",
                                "reason": f"Approval enforcement failed: Replayed approval_id '{appr_id}' already consumed.",
                            }
                        if prop_s and frec.get("proposal_id") == prop_s:
                            return {
                                "status": "rejected",
                                "reason": f"Approval enforcement failed: Duplicate proposal_id '{prop_s}' already executed.",
                            }
                except Exception as e:
                    return {"status": "rejected", "reason": f"Approval enforcement error reading ledger: {e}"}

        if enforce_appr and appr_id:
            appr_db_env = os.environ.get("APPROVAL_STORE_PATH", "").strip()
            if appr_db_env:
                appr_db_path = Path(appr_db_env).resolve()
            elif os.environ.get("APPLIED_FIXES_PATH", "").strip():
                appr_db_path = target_log.with_suffix(".approvals.db")
            else:
                appr_db_path = Path(__file__).resolve().parent / "consumed_approvals.db"

            ok_consume, consume_err = SQLiteApprovalStore(appr_db_path).consume_approval(
                approval_id=appr_id,
                proposal_id=prop_s,
                incident_id=inc_s,
            )
            if not ok_consume:
                return {"status": "rejected", "reason": consume_err}

        from outcome_model import (
            check_revert_config_preconditions,
            record_synthetic_state_transition,
            resolve_runtime_state_path,
            runtime_state_lock,
        )

        state_path = resolve_runtime_state_path(target_log)
        with runtime_state_lock(state_path):
            precond_meta: Dict[str, Any] = {}
            if act_s.lower() == "revert_config":
                ok_pre, pre_err, precond_meta = check_revert_config_preconditions(
                    incident_id=inc_s,
                    proposal_id=prop_s,
                    target=tgt_s,
                    service=tgt_s,
                    change_id=cid_s,
                    environment=env_s,
                    config_key=key_s,
                    expected_current_value=expected_current_value,
                    proposed_value=proposed_value,
                    rollback_params=rollback_params,
                    state_path=state_path,
                )
                if not ok_pre:
                    return {"status": "rejected", "reason": sanitize_evidence_text(pre_err)}
                record["environment"] = precond_meta.get("environment", "")
                record["config_key"] = precond_meta.get("config_key", "")
                record["before_value"] = precond_meta.get("before_value")
                record["after_value"] = precond_meta.get("after_value")
            if eff_payload_hash:
                record["action_payload_hash"] = eff_payload_hash

            try:
                append_jsonl_record(target_log, record, aad="applied_fixes")
            except Exception as e:
                return {"status": "rejected", "reason": f"Persistence failed closed (encryption/write error): {e}"}

            try:
                if inc_s and prop_s:
                    record_synthetic_state_transition(
                        incident_id=inc_s,
                        action=act_s,
                        target=tgt_s,
                        service=tgt_s,
                        change_id=cid_s,
                        proposal_id=prop_s,
                        operation_id=op_id,
                        execution_id=op_id,
                        environment=precond_meta.get("environment", env_s),
                        config_key=precond_meta.get("config_key", key_s),
                        before_value=precond_meta.get("before_value"),
                        after_value=precond_meta.get("after_value"),
                        multi_updates=precond_meta.get("multi_updates"),
                        initialized_resources=precond_meta.get("initialized_resources"),
                        state_path=state_path,
                    )
                elif enforce_val or enforce_appr:
                    raise ValueError("Complete execution identity required to record synthetic state transition.")
            except Exception as state_exc:
                safe_err = sanitize_evidence_text(str(state_exc))
                log_event(
                    _act_logger,
                    logging.ERROR,
                    "mcp.tool.failed",
                    incident_id=inc_s,
                    proposal_id=prop_s,
                    approval_id=appr_id,
                    operation_id=op_id,
                    outcome="state_transition_failed",
                    tool="apply_fix",
                    error=safe_err,
                )
                return {
                    "status": "rejected",
                    "reason": f"State transition failed after execution ledger write (operation_id={op_id}): {safe_err}",
                    "operation_id": op_id,
                    "execution_id": op_id,
                    "state_transition_failed": True,
                    "reconciliation_required": True,
                }

    # In the tool response shown to the model, rename bare 'time' to 'host_clock_recorded_at'
    resp = dict(record)
    host_time = resp.pop("time", "")
    resp["host_clock_recorded_at"] = host_time
    log_event(
        _act_logger,
        logging.INFO,
        "mcp.tool.completed",
        incident_id=inc_s,
        proposal_id=prop_s,
        approval_id=appr_id,
        operation_id=record["operation_id"],
        outcome="simulated_applied",
        tool="apply_fix",
    )
    return {"status": "simulated_applied", **resp}


def validate_actions_mcp_startup(transport: str, token: str, env: Optional[Dict[str, str]] = None) -> None:
    """Fail closed on insecure enforcement overrides or missing ACTIONS_MCP_TOKEN on network transport.

    Unauthenticated network startup is permitted ONLY outside production when
    ALLOW_INSECURE_MCP_DEV=1 is explicitly set. Production never allows disabling
    enforcement or unauthenticated network startup.
    """
    e = env if env is not None else os.environ
    _, _, policy_err = resolve_enforcement_policy(e)
    if policy_err:
        raise RuntimeError(policy_err)

    is_network = transport in ("sse", "--sse", "streamable-http", "--streamable-http")
    is_prod = _is_production_mode(e)
    if not is_network or (token or "").strip():
        return
    if is_prod:
        raise RuntimeError(
            "Security startup failure: ACTIONS_MCP_TOKEN is required for Actions MCP network transport in production."
        )
    if str(e.get("ALLOW_INSECURE_MCP_DEV", "")).strip() != "1":
        raise RuntimeError(
            "Security startup failure: ACTIONS_MCP_TOKEN is required for Actions MCP network transport "
            "(set ALLOW_INSECURE_MCP_DEV=1 only for explicit unauthenticated local development)."
        )


class BearerAuthMiddleware:
    """Lightweight ASGI middleware enforcing Authorization: Bearer <token> on all incoming HTTP requests."""
    def __init__(self, app, token: str):
        self.app = app
        self.token = token.strip()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers", []))
            auth_header = headers.get(b"authorization", b"").decode("utf-8", errors="replace").strip()
            expected = f"Bearer {self.token}" if self.token else ""
            is_valid = bool(self.token and hmac.compare_digest(auth_header, expected))
            if not is_valid:
                log_event(_act_logger, logging.WARNING, "mcp.auth.failed", outcome="unauthorized", path=scope.get("path"))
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
    token = os.environ.get("ACTIONS_MCP_TOKEN", "").strip()
    validate_actions_mcp_startup(transport, token)
    enforce_val, enforce_appr, _ = resolve_enforcement_policy()
    from storage.encrypted_records import encryption_at_rest_enabled
    log_event(
        _act_logger,
        logging.INFO,
        "mcp.security.mode",
        outcome="ready",
        transport=transport,
        production_mode=_is_production_mode(),
        enforce_validation=enforce_val,
        enforce_approval=enforce_appr,
        encryption_at_rest=encryption_at_rest_enabled(),
        rust_ledger_index=_can_use_rust_ledger_index(),
    )

    if transport in ("sse", "--sse"):
        port = int(sys.argv[2]) if len(sys.argv) > 2 else 8792
        host = "127.0.0.1"
        log_event(_act_logger, logging.INFO, "mcp.server.starting", outcome="starting", transport="sse", port=port)
        if token:
            log_event(_act_logger, logging.INFO, "mcp.auth.enabled", outcome="enabled", transport="sse", port=port)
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
        port = int(sys.argv[2]) if len(sys.argv) > 2 else 8792
        host = "127.0.0.1"
        log_event(_act_logger, logging.INFO, "mcp.server.starting", outcome="starting", transport="streamable-http", port=port)
        if token:
            log_event(_act_logger, logging.INFO, "mcp.auth.enabled", outcome="enabled", transport="streamable-http", port=port)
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
