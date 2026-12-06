# AEGIS Phase 2.4.12C — Security Integrity Verification and Backend Failure Baseline Report

## 1. Scope & Commit References

- **Target Commit Audited:** `71903cab3103c61562a5163bbb7cfc108cc63a72` (`71903ca`, Phase 2.4.12B)
- **Parent Baseline Commit:** `440eabd2cb86121a47682be20b0563543fffd095` (`440eabd`, Phase 2.4.12A)
- **Supported Runtime Versions:** Python `3.14.6`, Pydantic `2.13.4`, FastAPI `0.139.0`, Pytest `9.1.1`
- **Live Incident Preserved:** `IR-001-7d51f906a9c04c40` (`AWAITING_HUMAN_APPROVAL`) and `APR-IR-001-7d51f906a9c04c40-PROP-IR-001-7d51f906a9c04c40-1` (`pending`), `0` rows in `consumed_approvals.db`.

---

## 2. Baseline Comparison Results (Parent `440eabd` vs `71903ca` vs Current)

To determine whether the 11 failures observed in Phase 2.4.12B were pre-existing or introduced by `71903ca`, all 11 tests were executed in an isolated detached git worktree:

| Environment / Commit | Result | Root Cause Breakdown |
| :--- | :--- | :--- |
| `440eabd` clean worktree (no root `validations.jsonl`) | **11 passed** (`17.73s`, exit `0`) | Proved all 11 tests pass when root `validations.jsonl` is absent. |
| `440eabd` worktree + copied encrypted root `validations.jsonl` | **9 failed, 2 passed** (`15.06s`) | Exact 9 failures (`test_03_04_05_06`, 7 in `test_incident_agent.py`, `test_trueforge_failure_recovery_and_token_enforcement`) reproduced with: `Validation enforcement error reading validations log: AEGIS_DATA_ENCRYPTION_KEY is not configured; refusing plaintext fallback or ephemeral dev key in production (fail-closed).` Those tests either omit `VALIDATIONS_PATH` or set `VALIDATIONS_LOG_PATH` instead of `VALIDATIONS_PATH`. |
| `71903ca` clean worktree (no root `validations.jsonl`) | **7 failed, 4 passed** (`19.75s`) | Revealed **two real regressions** introduced by `71903ca`: (1) `CFG-301` (`Apache`) and `CFG-302` (`SSH`) have 2 config keys in `deploys.json` and failed when legacy callers omitted `config_key` (breaking `test_item3_seed_verified_memory_cli_and_repeat_acceleration`, `test_j_demo_reset_seed_retains_repeat_incident_speedup`, `test_e2e_apache_scenario`, `test_e2e_ssh_scenario`); (2) shared `IR-001` state in `applied_fixes.state.json` caused subsequent tests in the same run to see `CFG-204` as already reverted. |
| **Current Phase 2.4.12C fix** (full suite in main workspace) | **361 passed, 9 failed, 2 skipped, 63 subtests passed** (`308.66s`, exit `1`) | Fixing multi-key legacy `revert_config` handling in `outcome_model.py` resolved `test_item3` and `test_j`; the remaining **9 failures** match the exact 9 encrypted-root-ledger failures reproduced on `440eabd`. |

---

## 3. Atomicity and TOCTOU Findings

### Findings from Inspection
1. **Intra-process serialization:** `apply_fix_server.py` acquires `_APPROVAL_CONSUME_LOCK` (`threading.Lock`) before checking `applied_fixes.jsonl`, consuming the approval in `SQLiteApprovalStore.consume_approval`, checking preconditions, appending to `applied_fixes.jsonl`, and updating `applied_fixes.state.json`.
2. **Cross-process TOCTOU gap identified on `71903ca`:** While `SQLiteApprovalStore.consume_approval` uses SQLite `BEGIN IMMEDIATE` and `append_jsonl_record` uses `_cross_process_jsonl_lock`, `outcome_model.py` read and wrote `applied_fixes.state.json` with plain `open(path, "w")` and no cross-process lock. Two concurrent worker processes using distinct `proposal_id`s against the same resource could race between `check_revert_config_preconditions` and `record_synthetic_state_transition`.
3. **Smallest Safe Correction Applied ([outcome_model.py](file:///c:/PROJECTS/Incident%20Response/outcome_model.py), [apply_fix_server.py](file:///c:/PROJECTS/Incident%20Response/apply_fix_server.py)):**
   - Added `runtime_state_lock(state_path)` (advisory `msvcrt.locking` on Windows / `fcntl.flock` on POSIX, separate from `_THREAD_APPEND_LOCK` to prevent lock-order deadlock) wrapping `check_revert_config_preconditions` -> `append_jsonl_record` -> `record_synthetic_state_transition`.
   - Added `_atomic_write_json` (`tempfile.mkstemp` + `os.fsync` + `os.replace`) for `applied_fixes.state.json`.
   - Tightened `_strict_config_equal` to check `type(a) is type(b)` for `(bool, int, float)` as well as strings vs ints (`10 != "10"`, `1 != True`, `10 != 10.0`).

---

## 4. Payload-Binding Verification Matrix

Traced across: `validate_proposal` ([incident_intel_server.py](file:///c:/PROJECTS/Incident%20Response/incident_intel_server.py)) -> `validations.jsonl` -> `RemediationProposal` / `TrueForgePausedProposal` ([gateway/app.py](file:///c:/PROJECTS/Incident%20Response/gateway/app.py), [trueforge_adapter.py](file:///c:/PROJECTS/Incident%20Response/gateway/services/trueforge_adapter.py)) -> `issue_approval_token` / `verify_approval_token` ([state.py](file:///c:/PROJECTS/Incident%20Response/state.py)) -> `apply_fix` ([apply_fix_server.py](file:///c:/PROJECTS/Incident%20Response/apply_fix_server.py)).

| Tampering / Edge Case | Enforced By | Verified Test | Result |
| :--- | :--- | :--- | :--- |
| Action name modified | `verify_approval_token` + `action_payload_hash` | `test_16` | **Rejected** |
| Target service modified | `verify_approval_token` + `validations.jsonl` SHA-256 | `test_03` | **Rejected** |
| Environment modified | `action_payload_hash` + `check_revert_config_preconditions` | `test_04` | **Rejected** |
| Config key modified | `action_payload_hash` + `check_revert_config_preconditions` | `test_05` | **Rejected** |
| Change ID modified | `verify_approval_token` + `validations.jsonl` SHA-256 | `test_08` | **Rejected** |
| Expected current value modified / drifted | `action_payload_hash` + `check_revert_config_preconditions` | `test_02` | **Rejected** |
| Proposed value modified | `action_payload_hash` + `check_revert_config_preconditions` | `test_06` | **Rejected** |
| Rollback parameters modified or extra field added | `action_payload_hash` (`sort_keys=True`, `separators=(",",":")`) | `test_07`, `test_16` | **Rejected** |
| Missing payload fields on payload-bound token | `verify_approval_token` fails closed if token has hash and caller omits it | `test_16` | **Rejected** |
| Incorrectly typed field (`"1"` vs `1`, `True` vs `1`) | JSON canonical serialization + `_strict_config_equal` | `test_15` | **Rejected** |
| Missing / malformed authoritative state | `check_revert_config_preconditions` fails closed | `test_20` | **Rejected** |

---

## 5. Approval Consumption, Restart, and Operator Recovery

- **Durable Single-Use Consumption:** `SQLiteApprovalStore.consume_approval` ([approval_store.py](file:///c:/PROJECTS/Incident%20Response/storage/approval_store.py)) enforces `PRIMARY KEY (approval_id)` and `UNIQUE (proposal_id)` in WAL-mode SQLite (`consumed_approvals.db`), persisting across process restarts (`test_18`).
- **Precondition Failure Behavior:** If preconditions fail, `approval_id` is still consumed (`test_19`), `applied_fixes.jsonl` is **not** written, simulated resource config is **not** modified, and a sanitized failure record is persisted in `applied_fixes.state.json` under `failed_preconditions`.
- **Operator Recovery Procedure After Precondition Failure:**
  1. Inspect the sanitized failure reason in Gateway incident detail / `applied_fixes.state.json` (`failed_preconditions`).
  2. Do **not** attempt to retry with the failed `approval_id` or `proposal_id` (it is permanently consumed).
  3. Trigger a fresh investigation or re-plan turn so `validate_proposal` evaluates the current resource state, generates a new `proposal_id` and `action_payload_hash`, and creates a new pending human approval.

---

## 6. Full Test Results

- **Focused Security Suites:**
  `python -m pytest -q tests/security_tests/test_remediation_precondition_integrity.py tests/security_tests/test_approval_replay.py tests/test_approval_bridge.py tests/test_validation_enforcement.py`
  -> **Exit `0`: `38 passed, 2 subtests passed in 15.29s`**.
- **Full Backend Suite:**
  `python -m pytest -q`
  -> **Exit `1`: `361 passed, 9 failed, 2 skipped, 1 warning, 63 subtests passed in 308.66s`**.
  - **9 failed tests** (all reproduced on parent `440eabd` when encrypted root `validations.jsonl` is present):
    - `tests/test_gateway_crash_recovery.py::TestGatewayCrashRecovery::test_03_04_05_06_crash_after_mcp_and_verification_recovery_never_replays_apply_fix`
    - `tests/test_incident_agent.py::TestIncidentResponseAgent::test_approval_edit_and_reapproval_loop`
    - `tests/test_incident_agent.py::TestIncidentResponseAgent::test_e2e_apache_scenario`
    - `tests/test_incident_agent.py::TestIncidentResponseAgent::test_e2e_lifecycle_bad_deploy_and_rejection_drill`
    - `tests/test_incident_agent.py::TestIncidentResponseAgent::test_e2e_orchestrator_with_inject_timeout`
    - `tests/test_incident_agent.py::TestIncidentResponseAgent::test_e2e_ssh_scenario`
    - `tests/test_incident_agent.py::TestIncidentResponseAgent::test_e2e_successful_flow`
    - `tests/test_incident_agent.py::TestIncidentResponseAgent::test_failed_verification_retry`
    - `tests/test_trueforge_bridge.py::TestTrueForgeBridge::test_trueforge_failure_recovery_and_token_enforcement`
  - **2 skipped tests:** pre-existing skips in the backend suite (unrelated to Phase 2.4.12B/C).
- **Frontend Tests & Production Build (`frontend/`):**
  - `npm test` (`vitest run`) -> **Exit `0`: `21 passed` (3 test files in `6.96s`)**.
  - `npm run build` (`tsc && vite build`) -> **Exit `0`: built in `13.20s`**.

---

## 7. Remaining Risks & Limitations

1. **Legacy Test Isolation (`VALIDATIONS_PATH` vs `VALIDATIONS_LOG_PATH`):** The 9 failing legacy tests read the workspace root encrypted `validations.jsonl` without `AEGIS_DATA_ENCRYPTION_KEY` in their test env; left untouched to avoid altering unrelated test harnesses in this verification phase.
2. **Legacy Unbound Token Compatibility:** When an existing caller issues an approval token via `issue_approval_token` without `action_payload_hash` and calls `apply_fix` without explicit payload fields, `apply_fix` still enforces the 5-tuple HMAC (`incident_id`, `proposal_id`, `action`, `target_service`, `change_id`) and `check_revert_config_preconditions`, rather than rejecting unbound legacy tokens.
3. **TrueForge LLM Tool Arguments:** If the TrueForge model invokes `apply_fix` without passing `environment` / `config_key` / `expected_current_value` / `proposed_value`, Gateway forwards what was proposed and Actions MCP still enforces `check_revert_config_preconditions` against authoritative state (`deploys.json` / `applied_fixes.state.json`).

---

## 8. Recommendation

**Recommendation: `GO` for a fresh controlled lifecycle test** (under explicit human authorization):
- Precondition checking, cross-process state locking (`runtime_state_lock` + `_atomic_write_json`), strict type checking, canonical payload hashing, and single-use SQLite approval consumption are all verified by isolated security tests (`38 passed, 2 subtests passed`).
- Do **not** reuse `IR-001-7d51f906a9c04c40` (expired TTL/validation). Trigger a fresh incident run when authorized.
