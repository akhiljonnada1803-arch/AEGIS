import unittest
from concurrent.futures import ThreadPoolExecutor

from cost_intelligence import (
    BudgetConfig,
    BudgetController,
    BudgetExhaustedError,
    CostTracker,
)


class TestBudgetConcurrency(unittest.TestCase):
    def test_concurrent_reservations_cannot_overspend_incident_budget(self):
        tracker = CostTracker()
        budget = BudgetController(
            BudgetConfig(per_incident_usd=0.05, monthly_usd=10.0, max_llm_calls=3)
        )

        def _try_reserve(_idx: int) -> bool:
            try:
                budget.reserve("IR-CONC", estimated_cost_usd=0.02, tracker=tracker)
                return True
            except BudgetExhaustedError:
                return False

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(_try_reserve, range(8)))

        # $0.05 budget / $0.02 per reservation -> at most 2 reservations succeed
        self.assertEqual(sum(1 for ok in outcomes if ok), 2)

    def test_reconcile_releases_reservation_after_usage_recorded(self):
        tracker = CostTracker()
        budget = BudgetController(
            BudgetConfig(per_incident_usd=0.05, monthly_usd=10.0, max_llm_calls=2)
        )

        res_id = budget.reserve("IR-REC", estimated_cost_usd=0.03, tracker=tracker)
        tracker.record_usage({
            "incident_id": "IR-REC",
            "provider": "google-gemini",
            "model": "google-gemini/gemini-3-1-flash-lite",
            "input_tokens": 1000,
            "output_tokens": 200,
            "tool_calls": 1,
            "duration_ms": 50.0,
        })
        budget.reconcile(res_id)

        # Second reservation now succeeds since actual cost was tiny and reservation was reconciled
        res_id2 = budget.reserve("IR-REC", estimated_cost_usd=0.03, tracker=tracker)
        self.assertTrue(res_id2)


if __name__ == "__main__":
    unittest.main()

