"""SQLite WAL-backed durable state store and schema migrations for AEGIS Gateway."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Tuple

from security.audit_integrity import AuditChain, AuditIntegrityError
from security.structured_logging import sanitize_log_text


class GatewayStoreError(RuntimeError):
    """Raised when durable Gateway persistence fails (fail-closed)."""


class GatewayStateStoreProtocol(Protocol):
    def get_schema_version(self) -> int: ...

    def incident_exists(self, incident_id: str) -> bool: ...

    def proposal_exists(self, proposal_id: str) -> bool: ...

    def reserve_incident_id(
        self,
        incident_id: str,
        scenario: str,
        alert_json: str,
        created_at: str,
        updated_at: str,
    ) -> bool: ...

    def release_reserved_incident(self, incident_id: str) -> bool: ...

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
        audit_events: Optional[List[Tuple[str, Dict[str, Any]]]] = None,
        report_text: Optional[str] = None,
        investigation_json: Optional[str] = None,
        selected_root_cause_json: Optional[str] = None,
        confidence: Optional[float] = None,
    ) -> None: ...

    def upsert_approval(self, approval: Dict[str, Any]) -> None: ...

    def save_incident_and_approval(
        self,
        incident_kwargs: Dict[str, Any],
        approval: Dict[str, Any],
        audit_events: Optional[List[Tuple[str, Dict[str, Any]]]] = None,
    ) -> None: ...

    def decide_approval_atomic(
        self,
        approval_id: str,
        decision_status: str,
        approver: str,
        reason: str,
        decided_at: str,
        audit_event: Optional[Tuple[str, Dict[str, Any]]] = None,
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
        audit_event: Optional[Tuple[str, Dict[str, Any]]] = None,
    ) -> None: ...

    def load_all_incidents(self) -> List[Dict[str, Any]]: ...

    def load_all_approvals(self) -> List[Dict[str, Any]]: ...

    def load_reconciliations(self, incident_id: Optional[str] = None) -> List[Dict[str, Any]]: ...

    def append_timeline_event(
        self,
        event_id: str,
        incident_id: str,
        event_type: str,
        timestamp: str,
        request_id: Optional[str] = None,
        approval_id: Optional[str] = None,
        proposal_id: Optional[str] = None,
        operation_id: Optional[str] = None,
        outcome: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> bool: ...

    def load_incident_timeline(self, incident_id: str) -> List[Dict[str, Any]]: ...

    def append_audit_event(self, incident_id: str, event_type: str, payload: Dict[str, Any]) -> Dict[str, Any]: ...

    def verify_audit_chain(self) -> Dict[str, Any]: ...

    def get_durable_counts(self) -> Dict[str, int]: ...


class SQLiteGatewayStore:
    """Durable SQLite WAL repository for Gateway incidents, approvals, and reconciliations."""

    LATEST_VERSION = 5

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

            if current_version < 3:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS incident_timeline (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_id TEXT NOT NULL UNIQUE,
                        incident_id TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        timestamp TEXT NOT NULL,
                        request_id TEXT,
                        approval_id TEXT,
                        proposal_id TEXT,
                        operation_id TEXT,
                        outcome TEXT,
                        details_json TEXT NOT NULL DEFAULT '{}'
                    );
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_timeline_incident_seq ON incident_timeline(incident_id, seq);"
                )
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at, description) VALUES (3, ?, 'Add durable incident_timeline table');",
                    (now,),
                )

            if current_version < 4:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS audit_chain (
                        seq INTEGER PRIMARY KEY,
                        incident_id TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        timestamp TEXT NOT NULL,
                        prev_hash TEXT NOT NULL,
                        record_hash TEXT NOT NULL,
                        body_json TEXT NOT NULL
                    );
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_chain_incident ON audit_chain(incident_id, seq);")
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at, description) VALUES (4, ?, 'Add tamper-evident audit_chain table');",
                    (now,),
                )

            if current_version < 5:
                existing_cols = {
                    r["name"]
                    for r in conn.execute("PRAGMA table_info(incidents);").fetchall()
                }
                for col_name, col_def in (
                    ("report_text", "TEXT"),
                    ("investigation_json", "TEXT"),
                    ("selected_root_cause_json", "TEXT"),
                    ("confidence", "REAL"),
                ):
                    if col_name not in existing_cols:
                        conn.execute(f"ALTER TABLE incidents ADD COLUMN {col_name} {col_def};")
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at, description) VALUES (5, ?, 'Persist incident reports and structured investigation state');",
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

    def incident_exists(self, incident_id: str) -> bool:
        conn = self._connect()
        try:
            row = conn.execute(
                """
                SELECT 1 FROM incidents WHERE incident_id = ?
                UNION ALL
                SELECT 1 FROM approvals WHERE incident_id = ?
                LIMIT 1;
                """,
                (incident_id, incident_id),
            ).fetchone()
            return row is not None
        except Exception as exc:
            raise GatewayStoreError(f"Failed checking incident existence for '{incident_id}': {exc}") from exc
        finally:
            conn.close()

    def proposal_exists(self, proposal_id: str) -> bool:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT 1 FROM approvals WHERE proposal_id = ? LIMIT 1;",
                (proposal_id,),
            ).fetchone()
            return row is not None
        except Exception as exc:
            raise GatewayStoreError(f"Failed checking proposal existence for '{proposal_id}': {exc}") from exc
        finally:
            conn.close()

    def reserve_incident_id(
        self,
        incident_id: str,
        scenario: str,
        alert_json: str,
        created_at: str,
        updated_at: str,
    ) -> bool:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            existing = conn.execute(
                """
                SELECT 1 FROM incidents WHERE incident_id = ?
                UNION ALL
                SELECT 1 FROM approvals WHERE incident_id = ?
                LIMIT 1;
                """,
                (incident_id, incident_id),
            ).fetchone()
            if existing is not None:
                conn.execute("ROLLBACK;")
                return False
            conn.execute(
                """
                INSERT INTO incidents (
                    incident_id, scenario, status, alert_json,
                    reconciliation_required, created_at, updated_at
                )
                VALUES (?, ?, 'INITIALIZE_INCIDENT', ?, 0, ?, ?);
                """,
                (incident_id, scenario, alert_json, created_at, updated_at),
            )
            conn.execute("COMMIT;")
            return True
        except sqlite3.IntegrityError:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            return False
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise GatewayStoreError(f"Failed reserving incident_id '{incident_id}': {exc}") from exc
        finally:
            conn.close()

    def release_reserved_incident(self, incident_id: str) -> bool:
        """Roll back an unstarted INITIALIZE_INCIDENT reservation without touching prior incidents."""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            row = conn.execute(
                "SELECT status FROM incidents WHERE incident_id = ?;",
                (incident_id,),
            ).fetchone()
            if not row or row["status"] != "INITIALIZE_INCIDENT":
                conn.execute("ROLLBACK;")
                return False
            has_refs = conn.execute(
                """
                SELECT 1 FROM approvals WHERE incident_id = ?
                UNION ALL
                SELECT 1 FROM audit_chain WHERE incident_id = ?
                UNION ALL
                SELECT 1 FROM reconciliations WHERE incident_id = ?
                LIMIT 1;
                """,
                (incident_id, incident_id, incident_id),
            ).fetchone()
            if has_refs is not None:
                conn.execute("ROLLBACK;")
                return False
            conn.execute("DELETE FROM incident_timeline WHERE incident_id = ?;", (incident_id,))
            cur = conn.execute(
                "DELETE FROM incidents WHERE incident_id = ? AND status = 'INITIALIZE_INCIDENT';",
                (incident_id,),
            )
            conn.execute("COMMIT;")
            return cur.rowcount == 1
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise GatewayStoreError(f"Failed releasing reserved incident_id '{incident_id}': {exc}") from exc
        finally:
            conn.close()

    @staticmethod
    def _upsert_incident_in_tx(
        conn: sqlite3.Connection,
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
        report_text: Optional[str] = None,
        investigation_json: Optional[str] = None,
        selected_root_cause_json: Optional[str] = None,
        confidence: Optional[float] = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO incidents (
                incident_id, scenario, status, alert_json, proposal_json,
                execution_json, verification_json, reconciliation_required,
                created_at, updated_at,
                report_text, investigation_json, selected_root_cause_json, confidence
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(incident_id) DO UPDATE SET
                scenario = excluded.scenario,
                status = excluded.status,
                alert_json = excluded.alert_json,
                proposal_json = excluded.proposal_json,
                execution_json = excluded.execution_json,
                verification_json = excluded.verification_json,
                reconciliation_required = excluded.reconciliation_required,
                updated_at = excluded.updated_at,
                report_text = COALESCE(excluded.report_text, incidents.report_text),
                investigation_json = COALESCE(excluded.investigation_json, incidents.investigation_json),
                selected_root_cause_json = COALESCE(excluded.selected_root_cause_json, incidents.selected_root_cause_json),
                confidence = COALESCE(excluded.confidence, incidents.confidence);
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
                report_text,
                investigation_json,
                selected_root_cause_json,
                confidence,
            ),
        )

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
        audit_events: Optional[List[Tuple[str, Dict[str, Any]]]] = None,
        report_text: Optional[str] = None,
        investigation_json: Optional[str] = None,
        selected_root_cause_json: Optional[str] = None,
        confidence: Optional[float] = None,
    ) -> None:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            self._upsert_incident_in_tx(
                conn,
                incident_id,
                scenario,
                status,
                alert_json,
                proposal_json,
                execution_json,
                verification_json,
                reconciliation_required,
                created_at,
                updated_at,
                report_text=report_text,
                investigation_json=investigation_json,
                selected_root_cause_json=selected_root_cause_json,
                confidence=confidence,
            )
            for ev_type, payload in (audit_events or []):
                self._append_audit_in_tx(conn, incident_id, ev_type, payload)
            conn.execute("COMMIT;")
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise GatewayStoreError(f"Failed saving incident '{incident_id}': {exc}") from exc
        finally:
            conn.close()

    @staticmethod
    def _upsert_approval_in_tx(conn: sqlite3.Connection, approval: Dict[str, Any]) -> None:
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
                sanitize_log_text(approval.get("decision_reason")) if approval.get("decision_reason") is not None else None,
                approval.get("decided_at"),
                approval.get("trueforge_session_id"),
                approval.get("trueforge_turn_id"),
                approval.get("trueforge_tool_call_id"),
                approval.get("trueforge_thread_id"),
                json.dumps(approval.get("executed_tools") or []),
                str(approval.get("created_at") or datetime.now(timezone.utc).isoformat()),
            ),
        )

    def upsert_approval(self, approval: Dict[str, Any]) -> None:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            self._upsert_approval_in_tx(conn, approval)
            conn.execute("COMMIT;")
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise GatewayStoreError(f"Failed persisting approval '{approval.get('approval_id')}': {exc}") from exc
        finally:
            conn.close()

    def save_incident_and_approval(
        self,
        incident_kwargs: Dict[str, Any],
        approval: Dict[str, Any],
        audit_events: Optional[List[Tuple[str, Dict[str, Any]]]] = None,
    ) -> None:
        inc_id = str(incident_kwargs["incident_id"])
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            self._upsert_approval_in_tx(conn, approval)
            self._upsert_incident_in_tx(conn, **incident_kwargs)
            for ev_type, payload in (audit_events or []):
                self._append_audit_in_tx(conn, inc_id, ev_type, payload)
            conn.execute("COMMIT;")
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise GatewayStoreError(f"Failed saving incident/approval '{inc_id}': {exc}") from exc
        finally:
            conn.close()

    def decide_approval_atomic(
        self,
        approval_id: str,
        decision_status: str,
        approver: str,
        reason: str,
        decided_at: str,
        audit_event: Optional[Tuple[str, Dict[str, Any]]] = None,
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
                (decision_status, approver, sanitize_log_text(reason), decided_at, approval_id),
            )
            if cur.rowcount != 1:
                conn.execute("ROLLBACK;")
                return False, "conflict", None
            if audit_event is not None:
                self._append_audit_in_tx(conn, str(row["incident_id"]), audit_event[0], audit_event[1])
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
        audit_event: Optional[Tuple[str, Dict[str, Any]]] = None,
    ) -> None:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            sanitized_details = {
                str(k): (sanitize_log_text(v) if isinstance(v, str) else v)
                for k, v in (details or {}).items()
            }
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
                    json.dumps(sanitized_details),
                    reconciled_at,
                ),
            )
            if audit_event is not None:
                self._append_audit_in_tx(conn, incident_id, audit_event[0], audit_event[1])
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

    def append_timeline_event(
        self,
        event_id: str,
        incident_id: str,
        event_type: str,
        timestamp: str,
        request_id: Optional[str] = None,
        approval_id: Optional[str] = None,
        proposal_id: Optional[str] = None,
        operation_id: Optional[str] = None,
        outcome: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> bool:
        sanitized_details = {
            str(k): (sanitize_log_text(v) if isinstance(v, str) else v)
            for k, v in (details or {}).items()
        }
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO incident_timeline (
                    event_id, incident_id, event_type, timestamp,
                    request_id, approval_id, proposal_id, operation_id,
                    outcome, details_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    event_id,
                    incident_id,
                    event_type,
                    timestamp,
                    request_id,
                    approval_id,
                    proposal_id,
                    operation_id,
                    outcome,
                    json.dumps(sanitized_details),
                ),
            )
            conn.execute("COMMIT;")
            return cur.rowcount == 1
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise GatewayStoreError(f"Failed appending timeline event '{event_id}': {exc}") from exc
        finally:
            conn.close()

    def load_incident_timeline(self, incident_id: str) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM incident_timeline WHERE incident_id = ? ORDER BY seq ASC;",
                (incident_id,),
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d.pop("details_json") or "{}")
                out.append(d)
            return out
        except Exception as exc:
            raise GatewayStoreError(f"Failed loading timeline for '{incident_id}': {exc}") from exc
        finally:
            conn.close()

    @staticmethod
    def _sanitize_payload(obj: Any) -> Any:
        if obj is None or isinstance(obj, (bool, int, float)):
            return obj
        if isinstance(obj, str):
            return sanitize_log_text(obj)
        if isinstance(obj, dict):
            return {str(k): SQLiteGatewayStore._sanitize_payload(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [SQLiteGatewayStore._sanitize_payload(v) for v in obj]
        return sanitize_log_text(str(obj))

    @classmethod
    def _append_audit_in_tx(
        cls,
        conn: sqlite3.Connection,
        incident_id: str,
        event_type: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        sanitized = cls._sanitize_payload(payload or {})
        body_json = json.dumps(sanitized, separators=(",", ":"), sort_keys=True)
        ts = datetime.now(timezone.utc).isoformat()
        last = conn.execute("SELECT seq, record_hash FROM audit_chain ORDER BY seq DESC LIMIT 1;").fetchone()
        seq = (int(last["seq"]) + 1) if last else 1
        prev_hash = str(last["record_hash"]) if last else AuditChain.GENESIS_HASH
        rec_hash = AuditChain._compute_hash(seq, incident_id, ts, prev_hash, body_json)
        conn.execute(
            """
            INSERT INTO audit_chain (seq, incident_id, event_type, timestamp, prev_hash, record_hash, body_json)
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (seq, incident_id, event_type, ts, prev_hash, rec_hash, body_json),
        )
        return {
            "seq": seq,
            "incident_id": incident_id,
            "event_type": event_type,
            "timestamp": ts,
            "prev_hash": prev_hash,
            "record_hash": rec_hash,
        }

    def append_audit_event(self, incident_id: str, event_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            rec = self._append_audit_in_tx(conn, incident_id, event_type, payload)
            conn.execute("COMMIT;")
            return rec
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise GatewayStoreError(f"Audit chain append failed closed for '{incident_id}': {exc}") from exc
        finally:
            conn.close()

    def verify_audit_chain(self) -> Dict[str, Any]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM audit_chain ORDER BY seq ASC;").fetchall()
        except Exception as exc:
            raise GatewayStoreError(f"Failed reading audit_chain: {exc}") from exc
        finally:
            conn.close()

        records: List[Dict[str, Any]] = []
        for r in rows:
            records.append(
                {
                    "seq": r["seq"],
                    "incident_id": r["incident_id"],
                    "event_type": r["event_type"],
                    "timestamp": r["timestamp"],
                    "prev_hash": r["prev_hash"],
                    "record_hash": r["record_hash"],
                    "body": json.loads(r["body_json"]),
                }
            )
        AuditChain.verify_chain(records)
        head_hash = records[-1]["record_hash"] if records else AuditChain.GENESIS_HASH
        return {"valid": True, "count": len(records), "head_hash": head_hash}

    def get_durable_counts(self) -> Dict[str, int]:
        conn = self._connect()
        try:
            counts: Dict[str, int] = {}
            for tbl in ("incidents", "approvals", "reconciliations", "incident_timeline", "audit_chain"):
                row = conn.execute(f"SELECT COUNT(*) AS c FROM {tbl};").fetchone()
                counts[f"{tbl}_count"] = int(row["c"]) if row else 0
            return counts
        except Exception as exc:
            raise GatewayStoreError(f"Failed reading durable counts: {exc}") from exc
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
