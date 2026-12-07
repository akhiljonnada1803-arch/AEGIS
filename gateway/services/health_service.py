"""Dependency health provider for the AEGIS FastAPI gateway."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from memory.memory_store import MemoryStore


def _check_sqlite_db(db_path: Optional[Path], require_wal: bool = True) -> str:
    """Lightweight read-only SQLite connectivity & WAL check without mutating business data."""
    if db_path is None or not db_path.exists():
        return "unavailable"
    conn: Optional[sqlite3.Connection] = None
    try:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=1.0)
        row = conn.execute("SELECT 1;").fetchone()
        if not row or row[0] != 1:
            return "unavailable"
        if require_wal:
            mode_row = conn.execute("PRAGMA journal_mode;").fetchone()
            mode = str(mode_row[0]).lower() if mode_row else ""
            if mode != "wal":
                return "degraded"
        return "live"
    except Exception:
        return "unavailable"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


class DependencyHealthService:
    """Reports real-time availability of MCP servers, TrueForge, MemoryStore, SQLite DBs, and security subsystems."""

    def __init__(
        self,
        tcp_checker: Callable[[int], bool],
        trueforge_checker: Callable[[], str],
        db_paths_provider: Optional[Callable[[], Dict[str, Optional[Path]]]] = None,
        metrics: Optional[Any] = None,
    ) -> None:
        self.tcp_checker = tcp_checker
        self.trueforge_checker = trueforge_checker
        self.db_paths_provider = db_paths_provider
        self.metrics = metrics

    def get_health(self) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        mem_ok = "live" if Path(MemoryStore().path).parent.exists() else "unavailable"
        ev_ok = "live" if self.tcp_checker(8791) else "unavailable"
        act_ok = "live" if self.tcp_checker(8792) else "unavailable"
        intel_ok = "live" if self.tcp_checker(8793) else "unavailable"
        tf_ok = self.trueforge_checker()

        db_paths = self.db_paths_provider() if self.db_paths_provider else {}
        gateway_db_status = _check_sqlite_db(db_paths.get("gateway_db"), require_wal=True)
        approvals_db_status = _check_sqlite_db(db_paths.get("approvals_db"), require_wal=True)
        auth_db_status = _check_sqlite_db(db_paths.get("auth_db"), require_wal=False)
        if self.metrics is not None:
            for db_name, st in (("gateway_db", gateway_db_status), ("approvals_db", approvals_db_status), ("auth_db", auth_db_status)):
                if st != "live":
                    self.metrics.record_db_degradation(db_name)

        gateway_status = (
            "live"
            if (gateway_db_status == "live" and approvals_db_status == "live" and auth_db_status == "live")
            else "degraded"
        )
        orchestrator_mode = (
            "trueforge"
            if os.environ.get("AEGIS_EXECUTION_MODE", "stdio").strip().lower() == "trueforge"
            else "stdio"
        )
        return {
            "gateway": gateway_status,
            "execution_mode": "simulated",
            "orchestrator_mode": orchestrator_mode,
            "dependencies": {
                "orchestrator": "live",
                "evidence_mcp": ev_ok,
                "metrics_mcp": ev_ok,
                "actions_mcp": act_ok,
                "intel_mcp": intel_ok,
                "trueforge": tf_ok,
                "memorystore": mem_ok,
                "gateway_db": gateway_db_status,
                "approvals_db": approvals_db_status,
                "auth_db": auth_db_status,
            },
            "databases": {
                "gateway_db": gateway_db_status,
                "approvals_db": approvals_db_status,
                "auth_db": auth_db_status,
            },
            "timestamp": now,
        }

    def get_security_status(self) -> Dict[str, Any]:
        enc_key_set = bool(os.environ.get("AEGIS_DATA_ENCRYPTION_KEY", "").strip())
        app_secret_set = bool(os.environ.get("APPROVAL_SIGNING_SECRET", "").strip())
        key_separated = not (
            enc_key_set
            and app_secret_set
            and os.environ.get("AEGIS_DATA_ENCRYPTION_KEY", "").strip()
            == os.environ.get("APPROVAL_SIGNING_SECRET", "").strip()
        )
        from apply_fix_server import resolve_enforcement_policy

        enforce_val, _, _ = resolve_enforcement_policy()
        mode = os.environ.get("AEGIS_ENV", "development").strip().lower()
        return {
            "encryption_algorithm": "AES-256-GCM",
            "encryption_key_configured": enc_key_set,
            "approval_signing_configured": app_secret_set,
            "key_separation_valid": key_separated,
            "privacy_gateway": "active",
            "transport_mode": mode,
            "tls_enforced": mode == "production",
            "enforce_validation": enforce_val,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

