"""Explicit environment allowlists for isolated MCP and sandbox subprocesses."""

from __future__ import annotations

import os
from typing import Dict, Mapping, Optional, Tuple

BASE_OS_ENV_ALLOWLIST: Tuple[str, ...] = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "COMSPEC",
    "WINDIR",
    "OS",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "PYTHONIOENCODING",
    "PYTHONUTF8",
    "PYTHONPATH",
    "PYTHONHOME",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
)

MCP_COMMON_ENV_ALLOWLIST: Tuple[str, ...] = (
    "PRODUCTION_MODE",
    "AEGIS_ENV",
    "ENFORCE_VALIDATION",
    "ENFORCE_APPROVAL",
    "AEGIS_LOG_LEVEL",
    "INCIDENT_DATA_DIR",
    "AEGIS_ENCRYPT_AT_REST",
    "AEGIS_STRICT_ENCRYPTED_READ",
    "AEGIS_ENCRYPTION_REQUIRED",
    "AEGIS_ALLOW_DEV_EPHEMERAL_KEY",
    "AEGIS_USE_RUST_LEDGER_INDEX",
    "AEGIS_KEY_RING_JSON",
    "AEGIS_ACTIVE_KEY_ID",
    "AEGIS_KMS_KEY_ID",
    "AEGIS_ENCRYPTION_KEY",
    "AEGIS_DATA_ENCRYPTION_KEY",
    "AEGIS_MASTER_KEY",
    "AEGIS_KEYS_JSON",
)

MCP_SERVER_ENV_ALLOWLIST: Dict[str, Tuple[str, ...]] = {
    "actions": (
        "APPROVAL_SIGNING_SECRET",
        "ACTIONS_MCP_TOKEN",
        "ALLOW_UNENFORCED_DEV",
        "APPLIED_FIXES_PATH",
        "VALIDATIONS_PATH",
        "APPROVAL_STORE_PATH",
        "AEGIS_CONSUMED_APPROVALS_DB",
    ),
    "apply_fix": (
        "APPROVAL_SIGNING_SECRET",
        "ACTIONS_MCP_TOKEN",
        "ALLOW_UNENFORCED_DEV",
        "APPLIED_FIXES_PATH",
        "VALIDATIONS_PATH",
        "APPROVAL_STORE_PATH",
        "AEGIS_CONSUMED_APPROVALS_DB",
    ),
    "intel": (
        "VALIDATIONS_PATH",
        "APPLIED_FIXES_PATH",
        "MEMORY_STORE_PATH",
        "INTEL_MCP_TOKEN",
    ),
    "incident_intel": (
        "VALIDATIONS_PATH",
        "APPLIED_FIXES_PATH",
        "MEMORY_STORE_PATH",
        "INTEL_MCP_TOKEN",
    ),
    "evidence": (
        "AEGIS_INJECT_METRICS_TIMEOUT",
        "EVIDENCE_MCP_TOKEN",
    ),
    "evidence_mcp": (
        "AEGIS_INJECT_METRICS_TIMEOUT",
        "EVIDENCE_MCP_TOKEN",
    ),
}


def build_subprocess_env(
    purpose: str = "sandbox",
    server_name: Optional[str] = None,
    extra_env: Optional[Mapping[str, str]] = None,
    source_env: Optional[Mapping[str, str]] = None,
) -> Dict[str, str]:
    """Return a minimal allowlisted environment dictionary for child processes."""
    src = os.environ if source_env is None else source_env
    allowed_keys = list(BASE_OS_ENV_ALLOWLIST)
    if purpose == "mcp":
        allowed_keys.extend(MCP_COMMON_ENV_ALLOWLIST)
        key_name = (server_name or "").strip().lower()
        for prefix, srv_keys in MCP_SERVER_ENV_ALLOWLIST.items():
            if key_name == prefix or prefix in key_name:
                allowed_keys.extend(srv_keys)
                break

    env_out: Dict[str, str] = {}
    for key in allowed_keys:
        if key in src:
            env_out[key] = src[key]
    if extra_env:
        env_out.update(extra_env)
    return env_out
