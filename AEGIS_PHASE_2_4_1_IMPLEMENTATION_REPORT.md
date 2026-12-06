# AEGIS Phase 2.4.1 Implementation Report — Incident Isolation & Verification Security (`AEGIS-AUD-002`)

**Finding Addressed:** `AEGIS-AUD-002` (High) — Cross-incident verification leakage in `verify_fix` and cross-incident synthetic telemetry leakage in `query_metrics(post_fix=True)` / `applied_fixes.state.json`.  
**Scope:** Strictly confined to `AEGIS-AUD-002`. Existing security controls (human approval, HMAC signing/validation, SQLite single-use token replay protection, `ENFORCE_VALIDATION=1`, simulation-only remediation) and all unrelated/untracked working tree changes were preserved untouched.

---

## 1. Root Cause Analysis

Before the fix, execution state and post-fix verification lacked strict per-incident isolation across four boundaries:

1. **Unbound execution records (`apply_fix_server.py:apply_fix`)**:
   - Applied fix records in `applied_fixes.jsonl` stored `operation_id`, `incident_id`, `proposal_id`, and `target`, without explicitly storing `execution_id` or `service`, and passed only `(incident_id, action, target, change_id, operation_id)` into `record_synthetic_state_transition`.
2. **Global shared runtime state (`outcome_model.py:record_synthetic_state_transition`, `load_runtime_state`, `evaluate_outcome`)**:
   - `applied_fixes.state.json` maintained global `"services": {target: ...}` and flat `"operations": {operation_id: ...}` maps rather than partitioning state by `incident_id`.
   - `evaluate_outcome` looked up `runtime_state.get("operations", {}).get(operation_id)` without validating `incident_id`, `proposal_id`, `service`, `target`, or `execution_id`.
3. **Cross-incident & legacy record acceptance in `verify_fix` (`incident_intel_server.py:verify_fix`)**:
   - `verify_fix(incident_id, operation_id)` matched `applied_fixes.jsonl` solely on `rec.get("operation_id") == operation_id.strip()` across both the Python scan and optional Rust ledger index (`aegis_rust_engine.find_applied_fix_by_operation`).
   - Any incident could supply another incident's `operation_id` and receive that foreign incident's applied action, target, synthetic service state, and recovery verdict, and legacy records missing identity fields were accepted instead of rejected.
4. **Cross-incident `post_fix=True` telemetry leakage (`evidence_mcp_server.py:query_metrics`)**:
   - `query_metrics(..., post_fix=True)` filtered flat `r_state["operations"]` using `op.get("incident_id") == incident_id or op.get("target") == inc_dir.name`, and fell back to `op.get("target") == svc_name` from `alert.json`.
   - When Incident A fixed `checkout-api`, an unrelated active Incident B (same scenario run `IR-003-bbbbbbbb` or separate scenario `decoy_deploy`) inherited Incident A's `recovered` telemetry.

---

## 2. Reproduction (Pre-Fix Failing Regression Tests)

Added `tests/test_incident_isolation_verification.py` prior to production edits and ran `python -m pytest tests/test_incident_isolation_verification.py -v`. All 6 isolation/reproduction cases initially failed against the vulnerable code, including:
- `verify_fix("decoy_deploy", op_a)` returning `success: True` with Incident A's `service_state`.
- `verify_fix("bad_deploy", tampered_op)` returning `success: True` despite mismatched `target="registration-api"`.
- `query_metrics("IR-003-bbbbbbbb", post_fix=True)` returning `post_fix: True` from Incident A's fix.

---

## 3. Changes Implemented

### `outcome_model.py`
- Added `validate_execution_identity(record, expected_incident_id=..., ...)`:
  - Requires complete non-empty string identity (`incident_id`, `proposal_id`, `service`, `target`, `execution_id`), consistency between `service` and `target`, consistency between `execution_id` and `operation_id` (when `operation_id` is present), and exact match against all expected identifiers (always requiring `expected_incident_id`).
  - Returns a fixed non-leaking rejection message (`_IDENTITY_REJECT_MSG`) so foreign record values (`incident_id`, `proposal_id`, `service`, `target`, `execution_id`, action, or outcome) are never reflected in error responses.
- Partitioned `applied_fixes.state.json` strictly under `{"incidents": {<incident_id>: {"services": ..., "operations": ...}}}` in `load_runtime_state` and `record_synthetic_state_transition`.
- Added `get_incident_operations(runtime_state, incident_id=..., ...)` so `query_metrics(post_fix=True)` only reads identity-validated entries scoped strictly to `incident_id` and ignores legacy global `"services"` / `"operations"` keys.
- Updated `record_synthetic_state_transition` to require `incident_id`, `proposal_id`, `service`, `target`, `operation_id`, and `execution_id` before writing state.
- Updated `evaluate_outcome` to accept identity parameters (`incident_id`, `proposal_id`, `service`, `execution_id`) and only mark `verification_source="stateful_synthetic_telemetry"` when the entry exists under `runtime_state["incidents"][incident_id]["operations"]` and passes `validate_execution_identity`.

### `apply_fix_server.py`
- Updated `apply_fix` to write `"execution_id": op_id` and `"service": tgt_s` alongside `"operation_id": op_id`, `"incident_id": inc_s`, `"proposal_id": prop_s`, and `"target": tgt_s` in `applied_fixes.jsonl`.
- Passed `proposal_id=prop_s`, `service=tgt_s`, and `execution_id=op_id` into `record_synthetic_state_transition`.

### `incident_intel_server.py`
- Updated `verify_fix(incident_id, operation_id, proposal_id="", service="", target="", execution_id="")`:
  - Validates incident directory resolution and extracts canonical `service` from `alert.json` when present (failing closed on malformed/missing service metadata or explicit service/target mismatch).
  - Enforces `validate_execution_identity(...)` identically on records loaded via either the optional Rust ledger index (`AEGIS_USE_RUST_LEDGER_INDEX=1`) or `read_jsonl_records(fixes_file)` before checking `outcomes.json` or calling `evaluate_outcome`.
  - Rejects legacy identity-less records and cross-incident / mismatched operations cleanly without leaking foreign fields in errors or structured log fields.

### `evidence_mcp_server.py`
- Updated `query_metrics(incident_id, ..., post_fix=False, proposal_id="", service="", execution_id="")`:
  - Removed `op.get("target") == inc_dir.name` and the `op.get("target") == svc_name` fallback completely.
  - Queries `get_incident_operations(...)` scoped strictly to `incident_id` and validated against `alert.json`'s `service` (and optional `proposal_id` / `service` / `execution_id`). Unremediated or legacy-only incidents fall through cleanly to their own pre-fix `metrics.csv` telemetry.

### Tests
- Added `tests/test_incident_isolation_verification.py` (8 test methods covering cross-incident same-scenario blocking, cross-scenario same-service blocking, `query_metrics(post_fix=True)` isolation, legacy identity-less fail-closed behavior, tampered/mismatched identity rejection without data leakage, mock-only Rust ledger lookup parity, real `aegis_rust_engine` integration with `AEGIS_USE_RUST_LEDGER_INDEX=1`, and same-incident recovery verification).
  - Note: `test_rust_ledger_lookup_enforces_same_identity_binding` is mock-only (`sys.modules["aegis_rust_engine"]`), while `test_real_rust_ledger_verify_fix_same_incident_and_cross_incident` validates `verify_fix` directly against the real installed `aegis_rust_engine` binary (confirming it preserves all identity fields and enforces same-incident success + cross-incident rejection).
- Updated seeded fixture rows in `tests/test_intel_mcp.py` (`setUpClass` and `test_verify_fix_missing_outcomes`) so valid positive unit fixtures include full bound execution identity (`incident_id`, `proposal_id`, `service`, `target`, `execution_id`) while leaving `op-missing-outcomes` bound to `empty_scenario`.

---

## 4. Verification Results & Follow-Up (A–D)

- **Commit A (`eb84352`):** Committed only Phase 2.4.1 files (`outcome_model.py`, `apply_fix_server.py`, `incident_intel_server.py`, `evidence_mcp_server.py`, `tests/test_incident_isolation_verification.py`, identity-fixture hunks of `tests/test_intel_mcp.py`, and this report), leaving unrelated uncommitted work unstaged.
- **Commit B (`90cb552` — Gateway `inject_metrics_timeout` fix):**
  - `git blame` showed `gateway/app.py:1153` passed `inject_timeout=bool(metrics_timeout)` (uncommitted edit onto `059ed6bb` `IncidentOrchestrator(...)`), whereas `agents/orchestrator.py:73` expects `inject_metrics_timeout`.
  - Changed `skipTest` in `tests/test_gateway_api.py:172` (`test_approval_requires_authenticated_csrf_and_conflicts_on_second_decision`) to `self.fail(...)` and added stdio approval & metrics-timeout fallback tests (`tests/test_gateway_api.py:203-264`), verified failing pre-fix (`8 failed, 10 passed`) and passing after the 1-line fix (`12 passed, 6 subtests passed` in `tests/test_gateway_api.py`).
  - Full backend suite after Commit B (`python -m pytest tests -v --tb=short`): **285 passed, 2 skipped, 63 subtests passed** (`229.40s`). Only 2 pre-existing skips remain:
    1. `tests/test_backup_recovery.py::TestBackupAndRecovery::test_09_posix_permissions_enforced` (Windows POSIX permission check skip)
    2. `tests/test_trueforge_readonly_spike.py::TestTrueForgeReadonlySpikeLive::test_live_readonly_trueforge_investigation_bad_deploy` (live TrueForge run skipped in offline test mode)
- **Commit C (`tests/test_incident_isolation_verification.py`):**
  - `python -m pytest tests/test_incident_isolation_verification.py -v`: **8 passed** (`6.01s`), confirming real `aegis_rust_engine.find_applied_fix_by_operation` (`AEGIS_USE_RUST_LEDGER_INDEX=1`) retains full identity fields and passes same-incident recovery while rejecting cross-incident access without leakage.
- Verified same-incident `verify_fix` (`stateful_synthetic_telemetry` + `"recovered"`) and `query_metrics(post_fix=True)`, `ENFORCE_VALIDATION=1` enforcement, HMAC approval validation, and single-use replay protection suites all passed.

---

## 5. Out-of-Scope Observations (Not Modified)

Consistent with Phase 2.4.1 single-finding scope constraints, the following items remain untouched for their respective remediation phases:
- `outcome_model.py:record_synthetic_state_transition` reads/writes `applied_fixes.state.json` without an inter-process file lock (`AEGIS-AUD-006` class concurrency/locking hardening).
- Cross-incident resolution memory sharing in `incident_intel_server.py` (`recall_similar_incidents` / `record_incident_resolution`, `AEGIS-AUD-003`).
- Legacy `web/server.py` / `web/dashboard.html` surface (`AEGIS-AUD-001`).
- **Residual risk — TrueForge `incident_id` validation timing & scope (`gateway/services/trueforge_adapter.py:553-736`):** `_validate_readonly_events` runs **after-the-fact** (after `_poll_turn_until_settled` and `list_turn_events`), not preventively before MCP tool execution, so a model or sub-agent inside TrueForge can still call Evidence/Intel MCP tools with a foreign `incident_id` during a turn and read that response into context before the turn is rejected post-hoc. Furthermore, `_validate_readonly_events` applies only to `run_readonly_investigation_turn` and does not cover the apply/verify phases (`start_incident_turn` / `resume_after_approval` / `run_verification_followup_turn`), which rely on server-side `validate_execution_identity` and per-incident state partitioning (`AEGIS-AUD-002`).
- Uncommitted changes already present in the working tree across unrelated modules (`frontend/`, `gateway/`, `scripts/`, `docs/`, `agents/`, etc.) were preserved untouched.

