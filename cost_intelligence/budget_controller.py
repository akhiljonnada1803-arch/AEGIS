"""Deterministic budget enforcement for AEGIS investigations."""

from __future__ import annotations

from dataclasses import dataclass

from cost_intelligence.cost_tracker import CostTracker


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
    """Enforces per-incident, monthly, and call-count limits."""

    def __init__(self, config: BudgetConfig | None = None) -> None:
        self.config = config or BudgetConfig()

    def check_budget(self, incident_id: str, tracker: CostTracker, reasoning_round: int = 1) -> None:
        inc = tracker.get_incident_summary(incident_id)
        overall = tracker.get_summary()

        if inc["total_cost_usd"] >= self.config.per_incident_usd:
            raise BudgetExhaustedError(
                f"Per-incident budget exhausted for {incident_id} (${inc['total_cost_usd']:.4f} >= ${self.config.per_incident_usd:.4f})."
            )
        if overall["total_cost_usd"] >= self.config.monthly_usd:
            raise BudgetExhaustedError(
                f"Monthly budget exhausted (${overall['total_cost_usd']:.4f} >= ${self.config.monthly_usd:.4f})."
            )
        if inc["llm_calls"] >= self.config.max_llm_calls:
            raise BudgetExhaustedError(
                f"Max LLM calls reached for {incident_id} ({inc['llm_calls']} >= {self.config.max_llm_calls})."
            )
        if reasoning_round > self.config.max_reasoning_rounds:
            raise BudgetExhaustedError(
                f"Max reasoning rounds exceeded for {incident_id} ({reasoning_round} > {self.config.max_reasoning_rounds})."
            )

