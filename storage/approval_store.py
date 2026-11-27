"""Atomic cross-process approval consumption store for replay prevention."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol, Tuple


class ApprovalReplayStoreProtocol(Protocol):
    def consume_approval(
        self,
        approval_id: str,
        proposal_id: str,
        incident_id: str,
    ) -> Tuple[bool, str]:
        ...


class SQLiteApprovalStore:
    """SQLite WAL-backed atomic single-use approval consumption store."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=15000;")
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS consumed_approvals (
                    approval_id TEXT PRIMARY KEY,
                    proposal_id TEXT UNIQUE,
                    incident_id TEXT NOT NULL,
                    consumed_at TEXT NOT NULL
                );
                """
            )
        finally:
            conn.close()

    def consume_approval(
        self,
        approval_id: str,
        proposal_id: str,
        incident_id: str,
    ) -> Tuple[bool, str]:
        appr = (approval_id or "").strip()
        prop = (proposal_id or "").strip() or None
        inc = (incident_id or "").strip() or "unknown"
        if not appr:
            return False, "Approval enforcement failed: missing approval_id."

        now = datetime.now(timezone.utc).isoformat()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                """
                INSERT INTO consumed_approvals (approval_id, proposal_id, incident_id, consumed_at)
                VALUES (?, ?, ?, ?);
                """,
                (appr, prop, inc, now),
            )
            conn.execute("COMMIT;")
            return True, "consumed"
        except sqlite3.IntegrityError:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            return (
                False,
                f"Approval enforcement failed: Replayed approval_id '{appr}' or proposal_id '{prop}' already consumed.",
            )
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            return False, f"Approval enforcement atomic store error: {exc}"
        finally:
            conn.close()

