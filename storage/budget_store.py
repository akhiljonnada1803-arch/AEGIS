"""SQLite WAL-backed atomic budget store for cross-process reservation and TTL cleanup."""

from __future__ import annotations

import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Tuple


def _month_start_epoch() -> float:
    now_dt = datetime.now(timezone.utc)
    return datetime(now_dt.year, now_dt.month, 1, tzinfo=timezone.utc).timestamp()


class SQLiteBudgetStore:
    """Atomic cross-process budget reservation and spend ledger."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=15000;")
        return conn

    def _init_schema(self) -> None:
        for attempt in range(5):
            conn = self._connect()
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS budget_reservations (
                        reservation_id TEXT PRIMARY KEY,
                        incident_id TEXT NOT NULL,
                        estimated_usd REAL NOT NULL,
                        expires_at REAL NOT NULL
                    );
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS budget_ledger (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        incident_id TEXT NOT NULL,
                        cost_usd REAL NOT NULL,
                        is_llm INTEGER NOT NULL,
                        recorded_at REAL NOT NULL
                    );
                    """
                )
                return
            except sqlite3.OperationalError as exc:
                if "locked" in str(exc).lower() and attempt < 4:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                raise
            finally:
                conn.close()

    def get_totals(self, incident_id: str) -> Tuple[float, float, int]:
        """Return (incident_usd_with_reserved, monthly_usd_with_reserved, incident_llm_calls_with_reserved)."""
        now = time.time()
        month_start = _month_start_epoch()
        conn = self._connect()
        try:
            row_res_inc = conn.execute(
                "SELECT COALESCE(SUM(estimated_usd), 0.0), COUNT(*) FROM budget_reservations WHERE incident_id = ? AND expires_at > ?;",
                (incident_id, now),
            ).fetchone()
            row_res_tot = conn.execute(
                "SELECT COALESCE(SUM(estimated_usd), 0.0) FROM budget_reservations WHERE expires_at > ?;",
                (now,),
            ).fetchone()
            row_led_inc = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0.0), COALESCE(SUM(is_llm), 0) FROM budget_ledger WHERE incident_id = ?;",
                (incident_id,),
            ).fetchone()
            row_led_tot = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0.0) FROM budget_ledger WHERE recorded_at >= ?;",
                (month_start,),
            ).fetchone()
            inc_usd = float(row_led_inc[0]) + float(row_res_inc[0])
            tot_usd = float(row_led_tot[0]) + float(row_res_tot[0])
            inc_calls = int(row_led_inc[1]) + int(row_res_inc[1])
            return inc_usd, tot_usd, inc_calls
        finally:
            conn.close()

    def reserve(
        self,
        incident_id: str,
        estimated_cost_usd: float,
        per_incident_usd: float,
        monthly_usd: float,
        max_llm_calls: int,
        ttl_seconds: float = 300.0,
    ) -> str:
        from cost_intelligence.budget_controller import BudgetExhaustedError

        now = time.time()
        est = max(0.0, float(estimated_cost_usd))
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("DELETE FROM budget_reservations WHERE expires_at <= ?;", (now,))

            row_res_inc = conn.execute(
                "SELECT COALESCE(SUM(estimated_usd), 0.0), COUNT(*) FROM budget_reservations WHERE incident_id = ?;",
                (incident_id,),
            ).fetchone()
            res_inc_usd, res_inc_calls = float(row_res_inc[0]), int(row_res_inc[1])

            row_res_tot = conn.execute(
                "SELECT COALESCE(SUM(estimated_usd), 0.0) FROM budget_reservations;"
            ).fetchone()
            res_tot_usd = float(row_res_tot[0])

            row_led_inc = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0.0), COALESCE(SUM(is_llm), 0) FROM budget_ledger WHERE incident_id = ?;",
                (incident_id,),
            ).fetchone()
            led_inc_usd, led_inc_calls = float(row_led_inc[0]), int(row_led_inc[1])

            month_start = _month_start_epoch()
            row_led_tot = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0.0) FROM budget_ledger WHERE recorded_at >= ?;",
                (month_start,),
            ).fetchone()
            led_tot_usd = float(row_led_tot[0])

            if led_inc_usd + res_inc_usd + est > per_incident_usd:
                raise BudgetExhaustedError(f"Per-incident budget reservation rejected for {incident_id}.")
            if led_tot_usd + res_tot_usd + est > monthly_usd:
                raise BudgetExhaustedError("Monthly budget reservation rejected.")
            if led_inc_calls + res_inc_calls + 1 > max_llm_calls:
                raise BudgetExhaustedError(f"Max LLM call reservation rejected for {incident_id}.")

            res_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO budget_reservations (reservation_id, incident_id, estimated_usd, expires_at) VALUES (?, ?, ?, ?);",
                (res_id, incident_id, est, now + max(0.01, float(ttl_seconds))),
            )
            conn.execute("COMMIT;")
            return res_id
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def get_totals(self, incident_id: str) -> Tuple[float, float, int]:
        """Return (incident_usd_with_reserved, monthly_usd_with_reserved, incident_llm_calls_with_reserved)."""
        now = time.time()
        month_start = _month_start_epoch()
        conn = self._connect()
        try:
            row_res_inc = conn.execute(
                "SELECT COALESCE(SUM(estimated_usd), 0.0), COUNT(*) FROM budget_reservations WHERE incident_id = ? AND expires_at > ?;",
                (incident_id, now),
            ).fetchone()
            row_res_tot = conn.execute(
                "SELECT COALESCE(SUM(estimated_usd), 0.0) FROM budget_reservations WHERE expires_at > ?;",
                (now,),
            ).fetchone()
            row_led_inc = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0.0), COALESCE(SUM(is_llm), 0) FROM budget_ledger WHERE incident_id = ?;",
                (incident_id,),
            ).fetchone()
            row_led_tot = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0.0) FROM budget_ledger WHERE recorded_at >= ?;",
                (month_start,),
            ).fetchone()
            inc_usd = float(row_led_inc[0]) + float(row_res_inc[0])
            tot_usd = float(row_led_tot[0]) + float(row_res_tot[0])
            inc_calls = int(row_led_inc[1]) + int(row_res_inc[1])
            return inc_usd, tot_usd, inc_calls
        finally:
            conn.close()

    def reconcile(
        self,
        reservation_id: str,
        actual_cost_usd: Optional[float] = None,
        incident_id: Optional[str] = None,
        is_llm: bool = True,
    ) -> None:
        now = time.time()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            if actual_cost_usd is not None and incident_id:
                conn.execute(
                    "INSERT INTO budget_ledger (incident_id, cost_usd, is_llm, recorded_at) VALUES (?, ?, ?, ?);",
                    (incident_id, max(0.0, float(actual_cost_usd)), 1 if is_llm else 0, now),
                )
            conn.execute("DELETE FROM budget_reservations WHERE reservation_id = ?;", (reservation_id,))
            conn.execute("COMMIT;")
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def get_totals(self, incident_id: str) -> Tuple[float, float, int]:
        """Return (incident_usd_with_reserved, monthly_usd_with_reserved, incident_llm_calls_with_reserved)."""
        now = time.time()
        month_start = _month_start_epoch()
        conn = self._connect()
        try:
            row_res_inc = conn.execute(
                "SELECT COALESCE(SUM(estimated_usd), 0.0), COUNT(*) FROM budget_reservations WHERE incident_id = ? AND expires_at > ?;",
                (incident_id, now),
            ).fetchone()
            row_res_tot = conn.execute(
                "SELECT COALESCE(SUM(estimated_usd), 0.0) FROM budget_reservations WHERE expires_at > ?;",
                (now,),
            ).fetchone()
            row_led_inc = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0.0), COALESCE(SUM(is_llm), 0) FROM budget_ledger WHERE incident_id = ?;",
                (incident_id,),
            ).fetchone()
            row_led_tot = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0.0) FROM budget_ledger WHERE recorded_at >= ?;",
                (month_start,),
            ).fetchone()
            inc_usd = float(row_led_inc[0]) + float(row_res_inc[0])
            tot_usd = float(row_led_tot[0]) + float(row_res_tot[0])
            inc_calls = int(row_led_inc[1]) + int(row_res_inc[1])
            return inc_usd, tot_usd, inc_calls
        finally:
            conn.close()
