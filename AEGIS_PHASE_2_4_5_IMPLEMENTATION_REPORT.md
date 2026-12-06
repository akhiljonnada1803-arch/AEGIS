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
| Pending approval TTL timeout (seconds) | `AEGIS_PENDING_APPROVAL_TTL_SECONDS` | `1800` (dev/demo) / `600` (production) |
| SQLite budget store path | `AEGIS_BUDGET_DB_PATH` | `data/budget.sqlite3` |

- **Budget DB lifecycle:** `scripts/reset_demo_state.ps1` removes `data/budget.sqlite3` (plus `-wal` and `-shm` sidecars) on reset.
- **Slot lifecycle across restarts & race protection:** `_reconcile_on_startup()` restores `AWAITING_HUMAN_APPROVAL` sessions into `self.sessions`, so `_active_incident_count_locked()` rebuilds the active slot count accurately. Stuck pending approvals can be rejected via `POST /api/approvals/{approval_id}/decision` (`decision="reject"`) or automatically expire past `AEGIS_PENDING_APPROVAL_TTL_SECONDS` (`1800s` in dev/demo, `600s` in production) to `ESCALATED` (never auto-approved), releasing their slot. `decide_approval()` also runs `_expire_stale_pending_approvals_locked()` inside `self._lock`, so an approval racing with expiry returns `409 Conflict` and never applies a fix (`test_closing_checks_245_247_248.py::test_d`).
- **429 error clarity:** Every `429` response `detail` names the specific limit hit (`Maximum concurrent incidents reached`, `Maximum concurrent SSE subscribers reached`, `Per-incident budget`, `Monthly budget`, `Max LLM call`, or `Max reasoning rounds`).

---

## 4. Verification Results

- **Phase 2.4.5 Tests (`python -m pytest tests/test_cost_and_resource_limits.py -v`):** **8 passed** (`30.15s`).
  - `test_a_concurrent_triggers_enforce_incident_limit`: 5 concurrent threads against `POST /api/incidents/trigger` with `AEGIS_MAX_CONCURRENT_INCIDENTS=2` → exactly 2 `200` and 3 `429`.
  - `test_b_real_gateway_trueforge_path_charges_and_enforces_budget_controller`: TrueForge trigger charges `/api/cost/summary` (`total_cost_usd > 0`) and rejects the second trigger (`429`) when monthly/per-incident budget is exhausted.
  - `test_c_sse_subscriber_limit_enforced_and_released_on_disconnect`: `EventBus(max_subscribers=2)` rejects the 3rd subscriber with `SubscriberLimitError` and allows a new subscriber after `unsubscribe()`.
  - `test_d_limit_hit_fails_cleanly_without_leaking_or_dropping_pending_approval`: Hitting `429` leaves `ctrl.sessions` clean (no half-started incident), preserves the pending approval for the active incident, allows approval & completion, and releases the slot for the next trigger.
  - `test_e_cost_tracker_does_not_double_count_tokens_and_cost_usd`: Confirms `CostTracker.record_usage` computes cost from tokens when `input_tokens`/`output_tokens > 0` and does not double-count `cost_usd`.
  - `test_f_reset_demo_state_clears_budget_db_and_429_identifies_limit`: Confirms `scripts/reset_demo_state.ps1` removes `data/budget.sqlite3`.
  - `test_g_restart_rebuilds_active_slots_and_expires_stale_pending_approval`: Confirms Gateway restart rebuilds active slot count (`429` while active) and stale pending approvals past `AEGIS_PENDING_APPROVAL_TTL_SECONDS` expire to `ESCALATED` (never auto-approved) and free their slot.
  - `test_h_budget_exhausted_between_approval_and_verification_ends_applied_unverified`: Confirms budget exhaustion after approval and before verification skips the verification turn and ends applied-but-unverified (`ESCALATED`, `reconciliation_required=True`, non-empty report, slot released).
- **Full Backend Pytest Suite (prior to closing-check test/TTL additions):** `python -m pytest tests -v --tb=short` → **310 passed, 2 skipped, 63 subtests passed** (`282.16s`).
  - Skipped: `tests/test_backup_recovery.py::TestBackupAndRecovery::test_09_posix_permissions_enforced` (Windows host) and `tests/test_trueforge_readonly_spike.py::TestTrueForgeReadonlySpikeLive::test_live_readonly_trueforge_investigation_bad_deploy` (live TrueForge offline skip).
  - Regression-verified unchanged: `tests/test_gateway_api.py` (normal single-incident flow, approval, `409 Conflict`, CSRF, and all 6 approval-reaching demo scenarios in stdio mode).
- **Frontend Tests & Build:**
  - `npm --prefix frontend run test` → **3 test files passed, 21 tests passed**.
  - `npm --prefix frontend run build` (`tsc && vite build`) → succeeded cleanly.

---

## 5. Test-Proven vs Not-Live-Verified & Router Finding

- **Closing Checks (`tests/test_closing_checks_245_247_248.py`):** `test_d` (approval racing with TTL expiry -> `409 Conflict`) and `test_e` (failure drills under default budgets: `metrics_timeout` stdio = 0 LLM calls/`CLOSED`; `rejected` approval stdio = 0 LLM calls/`ESCALATED`; wrong top hypothesis + re-plan TrueForge mock = `4` LLM calls across rounds `1, 2, 2, 2`, estimated `$0.08 <= $0.25`, `CLOSED`) passed.
- **Test-proven (real gateway + stdio):** Concurrent-incident caps (`429` with threads), `CostTracker` non-double-counting, SSE subscriber limit + disconnect release, `reset_demo_state.ps1` budget DB cleanup, restart slot rebuild + TTL expiry + `409` race protection, failure drills (`metrics_timeout`, `rejected`), and normal 6-scenario stdio flow.
- **Test-proven via mock:** TrueForge budget reservation/reconciliation, post-approval verification budget exhaustion (`ESCALATED`), and wrong-hypothesis re-plan (`4` LLM calls, `$0.08` estimated) using mocked `TrueForgeAdapter` methods.
- **Not live-verified:** Live TrueForge / paid-model token billing and multi-turn TrueForge cost reconciliation were not run against a live TrueForge runtime or paid LLM provider (per offline constraint).
- **Router & cost estimation:** `ModelRouter` is **budget-gate-plus-record only**: on the TrueForge path (`deterministic_confidence=0.0`), it checks `BudgetController` and records `google-gemini/gemini-2.5-pro` (`TIER_2_ADVANCED`) in `CostTracker`, without dynamically changing what model TrueForge executes (`config/trueforge/agent_manifest.json`). All TrueForge turn costs are **estimates** (`AEGIS_ESTIMATED_TURN_COST_USD = 0.02`), not live provider token bills.

---

## 6. Out-of-Scope Observations

- Pre-existing uncommitted edits in `frontend/src/`, `frontend/dist/`, `docs/`, `README.md`, `agents/`, `cost_intelligence/budget_controller.py`, `cost_intelligence/model_router.py`, `storage/budget_store.py`, and other files in the working tree were preserved unstaged.
