from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Iterator

import pytest

_RESTORE_ENV_KEYS = (
    "AEGIS_DATA_ENCRYPTION_KEY",
    "APPROVAL_SIGNING_SECRET",
    "PRODUCTION_MODE",
    "AEGIS_ENV",
    "AEGIS_ENCRYPT_AT_REST",
    "AEGIS_STRICT_ENCRYPTED_READ",
    "ALLOW_UNENFORCED_DEV",
    "ENFORCE_VALIDATION",
    "ENFORCE_APPROVAL",
    "AEGIS_ALLOW_DEV_EPHEMERAL_KEY",
    "AEGIS_PUBLIC_URL",
    "AEGIS_TLS_CERT_PATH",
    "AEGIS_TLS_KEY_PATH",
)


@pytest.fixture(autouse=True)
def _isolate_project_ledgers_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Isolate every test from developer root ledgers/DBs and restore modified security env vars."""
    saved = {k: os.environ.get(k) for k in _RESTORE_ENV_KEYS}
    iso_dir = tmp_path / "aegis_isolated_state"
    iso_dir.mkdir(parents=True, exist_ok=True)

    defaults = {
        "VALIDATIONS_PATH": str(iso_dir / "validations.jsonl"),
        "APPLIED_FIXES_PATH": str(iso_dir / "applied_fixes.jsonl"),
        "APPROVAL_STORE_PATH": str(iso_dir / "consumed_approvals.db"),
        "GATEWAY_DB_PATH": str(iso_dir / "gateway_state.db"),
        "AEGIS_AUTH_DB_PATH": str(iso_dir / "operator_auth.sqlite3"),
        "AEGIS_BUDGET_DB_PATH": str(iso_dir / "budget.sqlite3"),
    }
    temp_root = str(Path(tempfile.gettempdir()).resolve()).lower()
    for k, v in defaults.items():
        cur = os.environ.get(k, "").strip()
        if cur:
            try:
                if str(Path(cur).resolve()).lower().startswith(temp_root):
                    continue
            except Exception:
                pass
        monkeypatch.setenv(k, v)

    if not os.environ.get("APPROVAL_SIGNING_SECRET", "").strip():
        monkeypatch.setenv("APPROVAL_SIGNING_SECRET", "aegis-pytest-default-signing-secret")

    try:
        yield
    finally:
        for k, prev in saved.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
