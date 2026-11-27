"""Provider-independent tiered model routing for deterministic-first AEGIS execution."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from cost_intelligence.budget_controller import BudgetController, BudgetExhaustedError
from cost_intelligence.cost_tracker import CostTracker


class ReasoningTier(str, Enum):
    DETERMINISTIC = "deterministic"
    TIER_1_LIGHTWEIGHT = "tier_1_lightweight"
    TIER_2_ADVANCED = "tier_2_advanced"
    TIER_3_HUMAN_ESCALATION = "tier_3_human_escalation"


@dataclass(frozen=True)
class RoutingDecision:
    tier: ReasoningTier
    model: str
    reason: str


class ModelRouter:
    """Selects deterministic Python, lightweight LLM, advanced LLM, or human escalation."""

    def __init__(
        self,
        lightweight_model: str = "google-gemini/gemini-3-1-flash-lite",
        advanced_model: str = "google-gemini/gemini-2.5-pro",
        confidence_threshold: float = 0.80,
    ) -> None:
        self.lightweight_model = lightweight_model
        self.advanced_model = advanced_model
        self.confidence_threshold = confidence_threshold

    def route(
        self,
        incident_id: str,
        deterministic_confidence: float,
        conflicting_evidence: bool,
        tracker: CostTracker,
        budget_controller: BudgetController,
        reasoning_round: int = 1,
    ) -> RoutingDecision:
        if deterministic_confidence >= self.confidence_threshold and not conflicting_evidence:
            return RoutingDecision(
                tier=ReasoningTier.DETERMINISTIC,
                model="deterministic/python",
                reason="High deterministic confidence; no paid LLM call needed.",
            )

        try:
            budget_controller.check_budget(incident_id, tracker, reasoning_round=reasoning_round)
        except BudgetExhaustedError as exc:
            return RoutingDecision(
                tier=ReasoningTier.TIER_3_HUMAN_ESCALATION,
                model="human/escalation",
                reason=str(exc),
            )

        if conflicting_evidence or deterministic_confidence < 0.45:
            return RoutingDecision(
                tier=ReasoningTier.TIER_2_ADVANCED,
                model=self.advanced_model,
                reason="Conflicting or low-confidence evidence requires advanced reasoning.",
            )

        return RoutingDecision(
            tier=ReasoningTier.TIER_1_LIGHTWEIGHT,
            model=self.lightweight_model,
            reason="Standard ambiguous evidence routed to Tier 1 lightweight model.",
        )

