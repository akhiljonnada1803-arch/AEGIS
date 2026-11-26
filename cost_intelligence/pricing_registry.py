"""Provider/model pricing registry for deterministic cost calculation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict


@dataclass(frozen=True)
class ModelPricing:
    input_per_1m_usd: float
    output_per_1m_usd: float


DEFAULT_PRICING: Dict[str, ModelPricing] = {
    "deterministic/python": ModelPricing(0.0, 0.0),
    "google-gemini/gemini-3-1-flash-lite": ModelPricing(0.075, 0.30),
    "google-gemini/gemini-2.5-flash": ModelPricing(0.15, 0.60),
    "google-gemini/gemini-2.5-pro": ModelPricing(1.25, 5.00),
}


class PricingRegistry:
    """Lookup and registration of token pricing per provider/model."""

    def __init__(self, overrides: Dict[str, ModelPricing] | None = None) -> None:
        self._rates: Dict[str, ModelPricing] = dict(DEFAULT_PRICING)
        if overrides:
            self._rates.update(overrides)

    def register(self, model_id: str, pricing: ModelPricing) -> None:
        self._rates[model_id] = pricing

    def get(self, model_id: str) -> ModelPricing:
        return self._rates.get(model_id, ModelPricing(0.50, 1.50))

    def calculate_cost(self, model_id: str, input_tokens: int, output_tokens: int) -> float:
        rate = self.get(model_id)
        in_cost = (max(0, input_tokens) / 1_000_000.0) * rate.input_per_1m_usd
        out_cost = (max(0, output_tokens) / 1_000_000.0) * rate.output_per_1m_usd
        return round(in_cost + out_cost, 8)

