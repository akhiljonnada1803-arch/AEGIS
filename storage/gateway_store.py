"""SQLite WAL-backed durable state store and schema migrations for AEGIS Gateway."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Tuple


class GatewayStoreError(RuntimeError):
    """Raised when durable Gateway persistence fails (fail-closed)."""


class GatewayStateStoreProtocol(Protocol):
    def get_schema_version(self) -> int: ...

    def save_incident(
        self,
        incident_id: str,
        scenario: str,
        status: str,
        alert_json: str,
        proposal_json: Optional[str],
        execution_json: Optional[str],
        verification_json: Optional[str],
        reconciliation_required: bool,
        created_at: str,
        updated_at: str,
    ) -> None: ...

    def upsert_approval(self, approval: Dict[str, Any]) -> None: ...

    def decide_approval_atomic(
        self,
        approval_id: str,
        decision_status: str,
        approver: str,
        reason: str,
        decided_at: str,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]: ...

    def record_reconciliation(
        self,
        incident_id: str,
        approval_id: Optional[str],
        proposal_id: Optional[str],
        operation_id: Optional[str],
        operator: str,
        outcome: str,
        details: Dict[str, Any],
        reconciled_at: str,
    ) -> None: ...

    def load_all_incidents(self) -> List[Dict[str, Any]]: ...

    def load_all_approvals(self) -> List[Dict[str, Any]]: ...

    def load_reconciliations(self, incident_id: Optional[str] = None) -> List[Dict[str, Any]]: ...


class SQLiteGatewayStore:
    """Durable SQLite WAL repository for Gateway incidents, approvals, and reconciliations."""

    LATEST_VERSION = 2

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_and_migrate()
            if os.name != "nt" and self.db_path.exists():
                os.chmod(self.db_path, 0o600)
        except GatewayStoreError:
            raise
        except Exception as exc:
            raise GatewayStoreError(f"Failed to initialize Gateway SQLite store at {self.db_path}: {exc}") from exc

    def _connect(self) -> sqlite3.Connection:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=15000;")
            conn.execute("PRAGMA foreign_keys=ON;")
            return conn
        except Exception as exc:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            raise GatewayStoreError(f"Cannot open Gateway SQLite store {self.db_path}: {exc}") from exc

    def _init_and_migrate(self) -> None:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL,
                    description TEXT NOT NULL
                );
                """
            )
            row = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations;").fetchone()
            current_version = int(row["v"]) if row else 0
            now = datetime.now(timezone.utc).isoformat()

            if current_version < 1:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS incidents (
                        incident_id TEXT PRIMARY KEY,
                        scenario TEXT NOT NULL,
                        status TEXT NOT NULL,
                        alert_json TEXT NOT NULL,
                        proposal_json TEXT,
                        execution_json TEXT,
                        verification_json TEXT,
                        reconciliation_required INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS approvals (
                        approval_id TEXT PRIMARY KEY,
                        incident_id TEXT NOT NULL,
                        proposal_id TEXT NOT NULL,
                        action TEXT NOT NULL,
                        target TEXT NOT NULL,
                        change_id TEXT,
                        risk TEXT NOT NULL,
                        blast_radius_json TEXT NOT NULL,
                        status TEXT NOT NULL,
                        execution_mode TEXT NOT NULL,
                        decided_by TEXT,
                        decision_reason TEXT,
                        decided_at TEXT,
                        trueforge_session_id TEXT,
                        trueforge_turn_id TEXT,
                        trueforge_tool_call_id TEXT,
                        trueforge_thread_id TEXT,
                        executed_tools_json TEXT NOT NULL DEFAULT '[]',
                        created_at TEXT NOT NULL,
                        UNIQUE(incident_id, proposal_id)
                    );
                    """
                )
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at, description) VALUES (1, ?, 'Initial incidents and approvals schema');",
                    (now,),
                )

            if current_version < 2:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS reconciliations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        incident_id TEXT NOT NULL,
                        approval_id TEXT,
                        proposal_id TEXT,
                        operation_id TEXT,
                        operator TEXT NOT NULL,
                        outcome TEXT NOT NULL,
                        details_json TEXT NOT NULL,
                        reconciled_at TEXT NOT NULL
                    );
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_approvals_incident ON approvals(incident_id);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_reconciliations_incident ON reconciliations(incident_id);")
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at, description) VALUES (2, ?, 'Add reconciliations audit table and indexes');",
                    (now,),
                )

            conn.execute("COMMIT;")
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise GatewayStoreError(f"Gateway schema migration failed: {exc}") from exc
        finally:
            conn.close()

    def get_schema_version(self) -> int:
        conn = self._connect()
        try:
            row = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations;").fetchone()
            return int(row["v"]) if row else 0
        except Exception as exc:
            raise GatewayStoreError(f"Failed reading schema version: {exc}") from exc
        finally:
            conn.close()

    def save_incident(
        self,
        incident_id: str,
        scenario: str,
        status: str,
        alert_json: str,
        proposal_json: Optional[str],
        execution_json: Optional[str],
        verification_json: Optional[str],
        reconciliation_required: bool,
        created_at: str,
        updated_at: str,
    ) -> None:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                """
                INSERT INTO incidents (
                    incident_id, scenario, status, alert_json, proposal_json,
                    execution_json, verification_json, reconciliation_required,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(incident_id) DO UPDATE SET
                    scenario = excluded.scenario,
                    status = excluded.status,
                    alert_json = excluded.alert_json,
                    proposal_json = excluded.proposal_json,
                    execution_json = excluded.execution_json,
                    verification_json = excluded.verification_json,
                    reconciliation_required = excluded.reconciliation_required,
                    updated_at = excluded.updated_at;
                """,
                (
                    incident_id,
                    scenario,
                    status,
                    alert_json,
                    proposal_json,
                    execution_json,
                    verification_json,
                    1 if reconciliation_required else 0,
                    created_at,
                    updated_at,
                ),
            )
            conn.execute("COMMIT;")
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise GatewayStoreError(f"Failed saving incident '{incident_id}': {exc}") from exc
        finally:
            conn.close()

    def upsert_approval(self, approval: Dict[str, Any]) -> None:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                """
                INSERT INTO approvals (
                    approval_id, incident_id, proposal_id, action, target, change_id,
                    risk, blast_radius_json, status, execution_mode,
                    decided_by, decision_reason, decided_at,
                    trueforge_session_id, trueforge_turn_id, trueforge_tool_call_id,
                    trueforge_thread_id, executed_tools_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(approval_id) DO UPDATE SET
                    action = excluded.action,
                    target = excluded.target,
                    change_id = excluded.change_id,
                    risk = excluded.risk,
                    blast_radius_json = excluded.blast_radius_json,
                    status = excluded.status,
                    execution_mode = excluded.execution_mode,
                    decided_by = excluded.decided_by,
                    decision_reason = excluded.decision_reason,
                    decided_at = excluded.decided_at,
                    trueforge_session_id = excluded.trueforge_session_id,
                    trueforge_turn_id = excluded.trueforge_turn_id,
                    trueforge_tool_call_id = excluded.trueforge_tool_call_id,
                    trueforge_thread_id = excluded.trueforge_thread_id,
                    executed_tools_json = excluded.executed_tools_json;
                """,
                (
                    str(approval["approval_id"]),
                    str(approval["incident_id"]),
                    str(approval["proposal_id"]),
                    str(approval.get("action", "")),
                    str(approval.get("target", "")),
                    approval.get("change_id"),
                    str(approval.get("risk", "medium")),
                    json.dumps(approval.get("blast_radius") or []),
                    str(approval.get("status", "pending")),
                    str(approval.get("execution_mode", "stdio")),
                    approval.get("decided_by"),
                    approval.get("decision_reason"),
                    approval.get("decided_at"),
                    approval.get("trueforge_session_id"),
                    approval.get("trueforge_turn_id"),
                    approval.get("trueforge_tool_call_id"),
                    approval.get("trueforge_thread_id"),
                    json.dumps(approval.get("executed_tools") or []),
                    str(approval.get("created_at") or datetime.now(timezone.utc).isoformat()),
                ),
            )
            conn.execute("COMMIT;")
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise GatewayStoreError(f"Failed persisting approval '{approval.get('approval_id')}': {exc}") from exc
        finally:
            conn.close()

    def decide_approval_atomic(
        self,
        approval_id: str,
        decision_status: str,
        approver: str,
        reason: str,
        decided_at: str,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            row = conn.execute("SELECT * FROM approvals WHERE approval_id = ?;", (approval_id,)).fetchone()
            if not row:
                conn.execute("ROLLBACK;")
                return False, "not_found", None
            if row["status"] != "pending":
                existing = self._row_to_approval(row)
                conn.execute("ROLLBACK;")
                return False, f"already_{row['status']}", existing

            cur = conn.execute(
                """
                UPDATE approvals
                SET status = ?, decided_by = ?, decision_reason = ?, decided_at = ?
                WHERE approval_id = ? AND status = 'pending';
                """,
                (decision_status, approver, reason, decided_at, approval_id),
            )
            if cur.rowcount != 1:
                conn.execute("ROLLBACK;")
                return False, "conflict", None
            updated = conn.execute("SELECT * FROM approvals WHERE approval_id = ?;", (approval_id,)).fetchone()
            conn.execute("COMMIT;")
            return True, "ok", self._row_to_approval(updated) if updated else None
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise GatewayStoreError(f"Failed atomic approval decision for '{approval_id}': {exc}") from exc
        finally:
            conn.close()

    def record_reconciliation(
        self,
        incident_id: str,
        approval_id: Optional[str],
        proposal_id: Optional[str],
        operation_id: Optional[str],
        operator: str,
        outcome: str,
        details: Dict[str, Any],
        reconciled_at: str,
    ) -> None:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                """
                INSERT INTO reconciliations (
                    incident_id, approval_id, proposal_id, operation_id,
                    operator, outcome, details_json, reconciled_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    incident_id,
                    approval_id,
                    proposal_id,
                    operation_id,
                    operator,
                    outcome,
                    json.dumps(details),
                    reconciled_at,
                ),
            )
            conn.execute("COMMIT;")
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise GatewayStoreError(f"Failed recording reconciliation for '{incident_id}': {exc}") from exc
        finally:
            conn.close()

    def load_all_incidents(self) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM incidents ORDER BY created_at ASC;").fetchall()
            return [dict(r) for r in rows]
        except Exception as exc:
            raise GatewayStoreError(f"Failed loading persisted incidents: {exc}") from exc
        finally:
            conn.close()

    def load_all_approvals(self) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM approvals ORDER BY created_at ASC;").fetchall()
            return [self._row_to_approval(r) for r in rows]
        except Exception as exc:
            raise GatewayStoreError(f"Failed loading persisted approvals: {exc}") from exc
        finally:
            conn.close()

    def load_reconciliations(self, incident_id: Optional[str] = None) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            if incident_id:
                rows = conn.execute(
                    "SELECT * FROM reconciliations WHERE incident_id = ? ORDER BY id ASC;",
                    (incident_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM reconciliations ORDER BY id ASC;").fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d.pop("details_json") or "{}")
                out.append(d)
            return out
        except Exception as exc:
            raise GatewayStoreError(f"Failed loading reconciliations: {exc}") from exc
        finally:
            conn.close()

    @staticmethod
    def _row_to_approval(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "approval_id": row["approval_id"],
            "incident_id": row["incident_id"],
            "proposal_id": row["proposal_id"],
            "action": row["action"],
            "target": row["target"],
            "change_id": row["change_id"],
            "risk": row["risk"],
            "blast_radius": json.loads(row["blast_radius_json"] or "[]"),
            "status": row["status"],
            "execution_mode": row["execution_mode"],
            "decided_by": row["decided_by"],
            "decision_reason": row["decision_reason"],
            "decided_at": row["decided_at"],
            "trueforge_session_id": row["trueforge_session_id"],
            "trueforge_turn_id": row["trueforge_turn_id"],
            "trueforge_tool_call_id": row["trueforge_tool_call_id"],
            "trueforge_thread_id": row["trueforge_thread_id"],
            "executed_tools": json.loads(row["executed_tools_json"] or "[]"),
            "created_at": row["created_at"],
        }
