# AEGIS Phase 2.4.5 Implementation Report — Cost Controls & Resource Limits (`AEGIS-AUD-005`)

**Scope:** `AEGIS-AUD-005` (Medium) only.  
**Status:** Implemented and verified.

---

## 1. Root Cause

1. **`BudgetController` and `ModelRouter` were disconnected from real requests:** `cost_intelligence/budget_controller.py` (`BudgetController`) and `cost_intelligence/model_router.py` (`ModelRouter`) were only exercised in unit tests (`tests/test_v2_architecture.py`, `tests/cost_tests/test_budget_concurrency.py`) and were never called in `gateway/app.py`, `gateway/services/trueforge_adapter.py`, or `agents/orchestrator.py`.
2. **`CostTracker.record_usage` ignored explicit turn cost:** When `input_tokens == 0` and `output_tokens == 0`, `CostTracker.record_usage()` always computed `0.0` via `PricingRegistry.calculate_cost()` even if an estimated/actual `cost_usd` was supplied.
3. **Unbounded concurrent incidents and SSE subscribers:** `GatewayController._reserve_incident_run()` had no cap on active non-terminal incidents, and `EventBus.subscribe()` in `gateway/event_bus.py` had no cap on `_subscribers`.

---

## 2. Real Call Path (Before vs After)

### Incident Trigger & Execution (`POST /api/incidents/trigger` & `run_readonly_trueforge_investigation`)
- **Before:** `_reserve_incident_run()` allocated a session unconditionally; `worker_trueforge()` called `TrueForgeAdapter.start_incident_turn()` without consulting `ModelRouter` or `BudgetController`; follow-up turns (`run_verification_followup_turn`, `_trigger_trueforge_replan`) also ran without budget checks or cost recording.
- **After:**
  1. `_reserve_incident_run()` atomically checks `_active_incident_count_locked() < self.max_concurrent_incidents` inside `self._lock`, rejecting excess requests with `HTTP 429` before creating any session or DB reservation (no half-started incidents or leaked slots). Incidents in `AWAITING_HUMAN_APPROVAL` retain their slot until reaching a terminal status (`CLOSED`, `ESCALATED`, `NOT_RECOVERED`).
  2. Before launching a TrueForge turn (`start_incident_turn`, `run_readonly_investigation_turn`, `run_verification_followup_turn`, `run_replan_turn`), `_reserve_trueforge_turn_budget()` invokes `ModelRouter.route()` and `BudgetController.reserve()` (backed by `SQLiteBudgetStore` WAL atomic reservations). If budget is exhausted or `ModelRouter` returns `TIER_3_HUMAN_ESCALATION`, the unstarted reservation is rolled back and `HTTP 429` is returned cleanly (or `VerificationOutcome.VERIFICATION_ERROR` on post-approval verification, never auto-approving).
  3. In `finally:`, `_reconcile_trueforge_turn_budget()` calls `BudgetController.reconcile()` and `CostTracker.record_usage()` with `provider="trueforge"` and the turn cost.

### SSE Stream (`GET /api/events` -> `EventBus.subscribe`)
- **Before:** `EventBus.subscribe()` appended to `_subscribers` without bound.
- **After:** `EventBus.subscribe()` enforces `len(self._subscribers) < self.max_subscribers` under `self._lock`, raising `SubscriberLimitError`; `GET /api/events` returns `HTTP 429` when full, and `finally: ctrl.bus.unsubscribe(sub_id)` releases the slot on disconnect.

---

## 3. Configured Limits & Defaults

| Setting | Env Var | Default |
| --- | --- | --- |
| Max concurrent active incidents | `AEGIS_MAX_CONCURRENT_INCIDENTS` | `10` |
| Max concurrent SSE subscribers | `AEGIS_MAX_SSE_SUBSCRIBERS` | `64` |
| Per-incident budget cap (USD) | `AEGIS_PER_INCIDENT_BUDGET_USD` | `0.25` |
| Monthly budget cap (USD) | `AEGIS_MONTHLY_BUDGET_USD` | `25.00` |
| Max LLM calls per incident | `AEGIS_MAX_LLM_CALLS_PER_INCIDENT` | `8` |
| Max reasoning rounds | `AEGIS_MAX_REASONING_ROUNDS` | `4` |
| Estimated TrueForge turn cost (USD) | `AEGIS_ESTIMATED_TURN_COST_USD` | `0.02` |
| SQLite budget store path | `AEGIS_BUDGET_DB_PATH` | `data/budget.sqlite3` |

---

## 4. Verification Results

- **Phase 2.4.5 Tests (`python -m pytest tests/test_cost_and_resource_limits.py -v`):** **4 passed** (`26.92s`).
  - `test_a_concurrent_triggers_enforce_incident_limit`: 5 concurrent threads against `POST /api/incidents/trigger` with `AEGIS_MAX_CONCURRENT_INCIDENTS=2` → exactly 2 `200` and 3 `429`.
  - `test_b_real_gateway_trueforge_path_charges_and_enforces_budget_controller`: TrueForge trigger charges `/api/cost/summary` (`total_cost_usd > 0`) and rejects the second trigger (`429`) when monthly/per-incident budget is exhausted.
  - `test_c_sse_subscriber_limit_enforced_and_released_on_disconnect`: `EventBus(max_subscribers=2)` rejects the 3rd subscriber with `SubscriberLimitError` and allows a new subscriber after `unsubscribe()`.
  - `test_d_limit_hit_fails_cleanly_without_leaking_or_dropping_pending_approval`: Hitting `429` leaves `ctrl.sessions` clean (no half-started incident), preserves the pending approval for the active incident, allows approval & completion, and releases the slot for the next trigger.
- **Full Backend Pytest Suite (`python -m pytest tests -v --tb=short`):** **310 passed, 2 skipped, 63 subtests passed** (`282.16s`).
  - Skipped: `tests/test_backup_recovery.py::TestBackupAndRecovery::test_09_posix_permissions_enforced` (Windows host) and `tests/test_trueforge_readonly_spike.py::TestTrueForgeReadonlySpikeLive::test_live_readonly_trueforge_investigation_bad_deploy` (live TrueForge offline skip).
  - Regression-verified unchanged: `tests/test_gateway_api.py` (normal single-incident flow, approval, `409 Conflict`, CSRF, and all 6 approval-reaching demo scenarios in stdio mode).
- **Frontend Tests & Build:**
  - `npm --prefix frontend run test` → **3 test files passed, 21 tests passed**.
  - `npm --prefix frontend run build` (`tsc && vite build`) → succeeded cleanly.

---

## 5. Test-Proven vs Not-Live-Verified & Limitations

- **Test-proven:** Concurrent-incident caps (`429` with threads), atomic SQLite WAL budget reservation/reconciliation on the `GatewayController` -> `TrueForgeAdapter` path (using a mocked `TrueForgeAdapter.start_incident_turn`), SSE subscriber limit + disconnect release, slot preservation for pending-approval incidents, and normal 6-scenario stdio flow.
- **Not live-verified:** Live TrueForge / paid-model token billing and multi-turn TrueForge cost reconciliation were not run against a live TrueForge runtime or paid LLM provider (per offline constraint).
- **Router limitation:** `ModelRouter.route()` is connected to `GatewayController._reserve_trueforge_turn_budget()` for budget-gated routing and `TIER_3_HUMAN_ESCALATION` enforcement, but TrueForge's agent model in `config/trueforge/agent_manifest.json` is static for standard turns (rather than dynamically swapped per turn), and `TrueForgeAdapter` does not yet extract per-turn token counts from TrueForge responses so turns are charged using `AEGIS_ESTIMATED_TURN_COST_USD`.

---

## 6. Out-of-Scope Observations

- Pre-existing uncommitted edits in `frontend/src/`, `frontend/dist/`, `docs/`, `README.md`, `agents/`, `cost_intelligence/budget_controller.py`, `cost_intelligence/model_router.py`, `storage/budget_store.py`, and other files in the working tree were preserved unstaged.
