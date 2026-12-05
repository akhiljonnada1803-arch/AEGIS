"""Token, tool-call, and USD cost accounting for AEGIS investigations."""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from cost_intelligence.pricing_registry import PricingRegistry


@dataclass(frozen=True)
class UsageRecord:
    incident_id: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    tool_calls: int
    duration_ms: float
    timestamp: str


class CostTracker:
    """Thread-safe per-incident and monthly cost accounting."""

    def __init__(self, pricing_registry: Optional[PricingRegistry] = None) -> None:
        self.pricing = pricing_registry or PricingRegistry()
        self._lock = threading.Lock()
        self._records: List[UsageRecord] = []

    def record_usage(self, usage: Dict[str, Any]) -> UsageRecord:
        incident_id = str(usage.get("incident_id", "unknown"))
        provider = str(usage.get("provider", "deterministic"))
        model = str(usage.get("model", "deterministic/python"))
        in_tok = int(usage.get("input_tokens", 0))
        out_tok = int(usage.get("output_tokens", 0))
        tool_calls = int(usage.get("tool_calls", 0))
        duration_ms = float(usage.get("duration_ms", 0.0))
        if in_tok == 0 and out_tok == 0 and usage.get("cost_usd") is not None:
            cost_usd = float(usage["cost_usd"])
        else:
            cost_usd = self.pricing.calculate_cost(model, in_tok, out_tok)
        rec = UsageRecord(
            incident_id=incident_id,
            provider=provider,
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost_usd,
            tool_calls=tool_calls,
            duration_ms=duration_ms,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
        with self._lock:
            self._records.append(rec)
        return rec

    def get_incident_summary(self, incident_id: str) -> Dict[str, Any]:
        with self._lock:
            items = [r for r in self._records if r.incident_id == incident_id]
        llm_calls = sum(1 for r in items if r.provider != "deterministic")
        return {
            "incident_id": incident_id,
            "total_cost_usd": round(sum(r.cost_usd for r in items), 8),
            "input_tokens": sum(r.input_tokens for r in items),
            "output_tokens": sum(r.output_tokens for r in items),
            "llm_calls": llm_calls,
            "tool_calls": sum(r.tool_calls for r in items),
            "records": [asdict(r) for r in items],
        }

    def get_summary(self) -> Dict[str, Any]:
        with self._lock:
            items = list(self._records)
        by_model: Dict[str, float] = {}
        for r in items:
            by_model[r.model] = round(by_model.get(r.model, 0.0) + r.cost_usd, 8)
        return {
            "total_cost_usd": round(sum(r.cost_usd for r in items), 8),
            "total_input_tokens": sum(r.input_tokens for r in items),
            "total_output_tokens": sum(r.output_tokens for r in items),
            "total_llm_calls": sum(1 for r in items if r.provider != "deterministic"),
            "total_tool_calls": sum(r.tool_calls for r in items),
            "by_model": by_model,
        }

