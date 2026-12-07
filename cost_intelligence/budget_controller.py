"""Deterministic budget enforcement with thread-safe and optional SQLite WAL reservation/TTL."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

from cost_intelligence.cost_tracker import CostTracker
from storage.budget_store import SQLiteBudgetStore


class BudgetExhaustedError(RuntimeError):
    """Raised when an incident or monthly budget cap is reached."""


@dataclass(frozen=True)
class BudgetConfig:
    per_incident_usd: float = 0.25
    monthly_usd: float = 25.00
    max_llm_calls: int = 8
    max_reasoning_rounds: int = 4
    max_retries: int = 1


class BudgetController:
    """Enforces per-incident, monthly, and call-count limits with atomic reservations and TTL."""

    def __init__(
        self,
        config: BudgetConfig | None = None,
        db_path: Optional[Path | str] = None,
    ) -> None:
        self.config = config or BudgetConfig()
        self._lock = threading.Lock()
        self._reservations: Dict[str, Dict[str, float | str]] = {}
        self._store: Optional[SQLiteBudgetStore] = SQLiteBudgetStore(db_path) if db_path else None

    def _prune_expired_locked(self, now: float) -> None:
        expired = [k for k, v in self._reservations.items() if float(v["expires_at"]) <= now]
        for k in expired:
            self._reservations.pop(k, None)

    def _reserved_totals(self, incident_id: str) -> tuple[float, float, int]:
        self._prune_expired_locked(time.time())
        inc_usd = 0.0
        total_usd = 0.0
        inc_calls = 0
        for res in self._reservations.values():
            amt = float(res["estimated_usd"])
            total_usd += amt
            if res["incident_id"] == incident_id:
                inc_usd += amt
                inc_calls += 1
        return inc_usd, total_usd, inc_calls

    def check_budget(self, incident_id: str, tracker: CostTracker, reasoning_round: int = 1) -> None:
        with self._lock:
            inc = tracker.get_incident_summary(incident_id)
            overall = tracker.get_summary()
            res_inc_usd, res_total_usd, res_inc_calls = self._reserved_totals(incident_id)
            inc_usd = inc["total_cost_usd"] + res_inc_usd
            tot_usd = overall["total_cost_usd"] + res_total_usd
            inc_calls = inc["llm_calls"] + res_inc_calls
            if self._store is not None:
                s_inc_usd, s_tot_usd, s_inc_calls = self._store.get_totals(incident_id)
                inc_usd = max(inc_usd, s_inc_usd)
                tot_usd = max(tot_usd, s_tot_usd)
                inc_calls = max(inc_calls, s_inc_calls)

            if inc_usd >= self.config.per_incident_usd:
                raise BudgetExhaustedError(
                    f"Per-incident budget exhausted for {incident_id} (${inc_usd:.4f} >= ${self.config.per_incident_usd:.4f})."
                )
            if tot_usd >= self.config.monthly_usd:
                raise BudgetExhaustedError(
                    f"Monthly budget exhausted (${tot_usd:.4f} >= ${self.config.monthly_usd:.4f})."
                )
            if inc_calls >= self.config.max_llm_calls:
                raise BudgetExhaustedError(
                    f"Max LLM calls reached for {incident_id} ({inc_calls} >= {self.config.max_llm_calls})."
                )
            if reasoning_round > self.config.max_reasoning_rounds:
                raise BudgetExhaustedError(
                    f"Max reasoning rounds exceeded for {incident_id} ({reasoning_round} > {self.config.max_reasoning_rounds})."
                )

    def reserve(
        self,
        incident_id: str,
        estimated_cost_usd: float,
        tracker: CostTracker,
        reasoning_round: int = 1,
        ttl_seconds: float = 300.0,
    ) -> str:
        """Atomically checks budget and reserves estimated cost before LLM dispatch."""
        if reasoning_round > self.config.max_reasoning_rounds:
            raise BudgetExhaustedError(f"Max reasoning rounds exceeded for {incident_id}.")

        if self._store is not None:
            return self._store.reserve(
                incident_id=incident_id,
                estimated_cost_usd=estimated_cost_usd,
                per_incident_usd=self.config.per_incident_usd,
                monthly_usd=self.config.monthly_usd,
                max_llm_calls=self.config.max_llm_calls,
                ttl_seconds=ttl_seconds,
            )

        est = max(0.0, float(estimated_cost_usd))
        now = time.time()
        with self._lock:
            inc = tracker.get_incident_summary(incident_id)
            overall = tracker.get_summary()
            res_inc_usd, res_total_usd, res_inc_calls = self._reserved_totals(incident_id)

            if inc["total_cost_usd"] + res_inc_usd + est > self.config.per_incident_usd:
                raise BudgetExhaustedError(f"Per-incident budget reservation rejected for {incident_id}.")
            if overall["total_cost_usd"] + res_total_usd + est > self.config.monthly_usd:
                raise BudgetExhaustedError("Monthly budget reservation rejected.")
            if inc["llm_calls"] + res_inc_calls + 1 > self.config.max_llm_calls:
                raise BudgetExhaustedError(f"Max LLM call reservation rejected for {incident_id}.")

            res_id = str(uuid.uuid4())
            self._reservations[res_id] = {
                "incident_id": incident_id,
                "estimated_usd": est,
                "expires_at": now + max(0.01, float(ttl_seconds)),
            }
            return res_id

    def reconcile(
        self,
        reservation_id: str,
        actual_cost_usd: Optional[float] = None,
        incident_id: Optional[str] = None,
        is_llm: bool = True,
    ) -> None:
        """Releases a budget reservation after completion or failure."""
        if self._store is not None:
            self._store.reconcile(
                reservation_id=reservation_id,
                actual_cost_usd=actual_cost_usd,
                incident_id=incident_id,
                is_llm=is_llm,
            )
            return
        with self._lock:
            self._reservations.pop(reservation_id, None)
