# AEGIS Phase 2.4.8 Implementation Report — Remediation Validation & Data Protection (`AEGIS-AUD-008`)

**Scope:** `AEGIS-AUD-008` (Remediation Validation & Data Protection) only.  
**Status:** Implemented and verified.

---

## 1. Root Cause

1. **Allowlist & service-to-target gaps in `validate_proposal()`:** `apply_fix_server.py` checked `ALLOWED_ACTIONS` and `ALLOWED_TARGETS` at execution time, but `incident_intel_server.py:validate_proposal()` did not enforce `ALLOWED_ACTIONS`, `ALLOWED_TARGETS`, `SERVICE_ALLOWED_ACTIONS`, or `alert.json["service"] == target` before issuing a validation record (`validations.jsonl`).
2. **Missing per-service action policy in `apply_fix()`:** `apply_fix_server.py:apply_fix()` validated `action in ALLOWED_ACTIONS` and `target in ALLOWED_TARGETS`, but did not enforce `SERVICE_ALLOWED_ACTIONS` at apply time.
3. **Implicit encryption-at-rest default in production:** `storage/encrypted_records.py:encryption_at_rest_enabled()` only checked `AEGIS_ENCRYPT_AT_REST == "1"`, so a production deployment with `PRODUCTION_MODE=1` / `AEGIS_ENV=production` and `AEGIS_DATA_ENCRYPTION_KEY` set would still write plaintext JSONL unless `AEGIS_ENCRYPT_AT_REST=1` was also set.

---

## 2. Implemented Controls

### A. Single-Source Allowlist & Service-to-Target Enforcement (`state.py`, `incident_intel_server.py`, `apply_fix_server.py`)
- Centralized `ALLOWED_REMEDIATION_ACTIONS`, `ALLOWED_REMEDIATION_TARGETS`, and `SERVICE_ALLOWED_ACTIONS` in `state.py` (re-exported by `apply_fix_server.py` as `ALLOWED_ACTIONS` and `ALLOWED_TARGETS`):
  - `apache-service`: `{"revert_config", "restart_service"}`
  - `checkout-api`: `{"rollback_deploy", "revert_config", "restart_service"}`
  - `registration-api`: `{"revert_config", "restart_service"}`
  - `notification-service`: `{"restart_service", "scale_down"}`
  - `ssh-service`: `{"revert_config", "restart_service"}`
- `incident_intel_server.py:validate_proposal()` now checks `action in ALLOWED_REMEDIATION_ACTIONS`, `target in ALLOWED_REMEDIATION_TARGETS`, `action in SERVICE_ALLOWED_ACTIONS[target]`, `alert.json["service"] == target`, and `change_id` existence in `deploys.json` before recording `status="passed"`. Failures record `status="failed"` and block approval/execution.
- `apply_fix_server.py:apply_fix()` retains `ALLOWED_ACTIONS` and `ALLOWED_TARGETS` checks and now also enforces `SERVICE_ALLOWED_ACTIONS` at apply time (defense in depth even if `ALLOW_UNENFORCED_DEV=1` disables `ENFORCE_VALIDATION`).

### B. Explicit Encryption-at-Rest Policy (`storage/encrypted_records.py`)
- **`encryption_at_rest_enabled()`:**
  - Returns `True` unconditionally in production (`PRODUCTION_MODE=1` or `AEGIS_ENV=production`) — **fail closed** when `AEGIS_DATA_ENCRYPTION_KEY` is missing (`KeyManagementError`, zero plaintext fallback).
  - In development, returns `True` when `AEGIS_ENCRYPT_AT_REST=1` (default `"0"`).
- **What IS encrypted (AES-256-GCM via `EncryptedRecordStore` / `append_jsonl_record`):**
  - `applied_fixes.jsonl`, `validations.jsonl`, and `mcp_audit.jsonl` when `encryption_at_rest_enabled()` is `True`.
- **What is NOT encrypted at rest:**
  - `memory/memory.json` (JSON incident memory), `data/gateway_state.db`, `data/budget.sqlite3`, `data/auth/operator_auth.sqlite3`, `consumed_approvals.db`, and static scenario data under `data/incidents/`.
- **Key supply & missing-key behavior:**
  - Keys are supplied via `AEGIS_DATA_ENCRYPTION_KEY` (or a configured `KMSProviderProtocol`), with key separation enforced against `APPROVAL_SIGNING_SECRET`.
  - When `AEGIS_ENCRYPT_AT_REST=1` is set without `AEGIS_DATA_ENCRYPTION_KEY` (and without `AEGIS_ALLOW_DEV_EPHEMERAL_KEY=1`), `KeyManager` **fails closed** with `KeyManagementError` and writes zero plaintext records.

### C. Honest Windows Sandbox Limitations
- `agents/sandbox_runner.py` executes `sandbox/onset_check.py` and `sandbox/pattern_check.py` as separate Python subprocesses with a minimal OS/Python env allowlist (`PATH`, `SYSTEMROOT`, `TEMP`/`TMP`, etc.) and a 10-second timeout, **not** OS-level namespace/seccomp/AppContainer sandboxing. On Windows, filesystem/network/CPU/memory OS isolation is not enforced by `subprocess.run`; security relies on deterministic script inputs, `timeout=10`, and env minimization.

---

## 3. Verification Results

- **Phase 2.4.8 Tests (`python -m pytest tests/test_remediation_validation_and_encryption.py -v`):** **3 passed** (`3.61s`).
  - `test_a_validate_proposal_rejects_out_of_allowlist_target_and_service_mismatch`
  - `test_b_disallowed_action_for_service_and_unknown_change_id_rejected_at_validate_and_apply`
  - `test_c_production_encryption_at_rest_default_on_and_fail_closed_without_key`
- **Full Backend Pytest Suite (`python -m pytest tests -v --tb=short`):** **321 passed, 2 skipped, 63 subtests passed** (`315.87s`).
  - Skipped: `tests/test_backup_recovery.py::TestBackupAndRecovery::test_09_posix_permissions_enforced` (Windows host) and `tests/test_trueforge_readonly_spike.py::TestTrueForgeReadonlySpikeLive::test_live_readonly_trueforge_investigation_bad_deploy` (live TrueForge offline skip).
  - All 6 demo scenarios in stdio mode (`tests/test_gateway_api.py`), `tests/test_approval_bridge.py` (6/6), and `tests/security_tests/test_encrypted_storage.py` (5/5) passed.
- **Closing Checks (`tests/test_closing_checks_245_247_248.py::test_c`):**
  - Production mode (`PRODUCTION_MODE=1`) with no `AEGIS_DATA_ENCRYPTION_KEY` fails closed (`KeyManagementError`, zero plaintext files written).
  - With `AEGIS_ENCRYPT_AT_REST=1` and `AEGIS_DATA_ENCRYPTION_KEY`, `validate_proposal`, `apply_fix`, `verify_fix`, `query_metrics(post_fix=True)`, and `record_incident_resolution` all succeed under both `AEGIS_USE_RUST_LEDGER_INDEX=0` and `AEGIS_USE_RUST_LEDGER_INDEX=1` (noting `_can_use_rust_ledger_index()` disables the Rust plaintext index when `AEGIS_ENCRYPT_AT_REST=1` and falls back to `read_jsonl_records()`).
- **Test-proven vs Mock vs Not live-verified:** Allowlist/service-target validation, apply-time defense in depth, production fail-closed encryption, and encrypted `verify_fix`/`query_metrics`/`record_incident_resolution` are test-proven against local MCP tools and simulated telemetry; live KMS provider outages and live TrueForge execution were not live-verified offline.

---

## 4. Final Verification (Phases 2.4.1–2.4.8)

- **Full Backend & Frontend Suites (`tests/test_final_verification_241_248.py` + full `tests/` + `frontend/`):**
  - Backend: **330 passed, 2 skipped, 1 warning, 63 subtests passed** (`python -m pytest tests -v --tb=short`, `311.64s`). Skipped: `tests/test_backup_recovery.py::TestBackupAndRecovery::test_09_posix_permissions_enforced` (Windows) and `tests/test_trueforge_readonly_spike.py::TestTrueForgeReadonlySpikeLive::test_live_readonly_trueforge_investigation_bad_deploy` (live TrueForge offline).
  - Frontend: `npm --prefix frontend run test` -> **3 test files passed, 21 passed**; `npm --prefix frontend run build` (`tsc && vite build`) -> succeeded.
- **Clean-Shell Demo Path:**
  - `GatewayController()` started with zero `APPROVAL_SIGNING_SECRET`, `AEGIS_*`, `PRODUCTION_MODE`, `ALLOW_UNENFORCED_DEV`, or `ENFORCE_*` environment variables succeeds end-to-end on `db_conn_leak` -> approve -> apply -> verify -> report and `db_conn_leak_repeat`.
  - Note: `start_all.ps1` (HTTP MCP + TrueForge mode) reads `.env` and fails closed with `[SECURITY ERROR]` if `EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`, or `APPROVAL_SIGNING_SECRET` is unset or placeholder.
- **Production Ephemeral Key Fix (`security/key_manager.py`):**
  - `KeyManager.__init__` now ignores `AEGIS_ALLOW_DEV_EPHEMERAL_KEY=1` whenever `PRODUCTION_MODE=1` or `AEGIS_ENV=production` and raises `KeyManagementError` (matching `apply_fix_server.resolve_enforcement_policy`, which ignores `ALLOW_UNENFORCED_DEV=1` in production).
- **Demo Modes (`DEV` vs `PRODUCTION-LIKE`):**
  - The local demo uses **`DEV` mode** (`AEGIS_ENV=development`, `PRODUCTION_MODE=0`), allowing loopback `http://127.0.0.1` / `http://localhost` URLs, no `AEGIS_DATA_ENCRYPTION_KEY` required (`AEGIS_ENCRYPT_AT_REST=0` by default), `1800s` budget reservation TTL, default `8` LLM calls / `4` reasoning rounds per incident, `$0.50` per-incident / `$25.00` monthly budget, and `5` max concurrent incidents.
    - Start command (PowerShell, DEV): `$env:AEGIS_ENV="development"; $env:PRODUCTION_MODE="0"; uvicorn gateway.app:app --host 127.0.0.1 --port 8088` (or `.\run_demo.ps1`).
  - **`PRODUCTION-LIKE` mode** (`AEGIS_ENV=production`, `PRODUCTION_MODE=1`) enforces `https://` for TrueForge/Actions MCP URLs, requires `AEGIS_DATA_ENCRYPTION_KEY` (encryption at rest default-on, ignoring `AEGIS_ALLOW_DEV_EPHEMERAL_KEY=1`), enforces `ENFORCE_VALIDATION=1` and `ENFORCE_APPROVAL=1` (ignoring `ALLOW_UNENFORCED_DEV=1`), requires `APPROVAL_SIGNING_SECRET`, and uses `600s` budget reservation TTL.
    - Start command (PowerShell, PRODUCTION-LIKE): `$env:AEGIS_ENV="production"; $env:PRODUCTION_MODE="1"; $env:AEGIS_DATA_ENCRYPTION_KEY=[Convert]::ToBase64String((1..32|%{Get-Random -Maximum 256})); $env:APPROVAL_SIGNING_SECRET="<32+-char-secret>"; uvicorn gateway.app:app --host 127.0.0.1 --port 8088 --ssl-keyfile key.pem --ssl-certfile cert.pem`
- **TrueForge-Mode Mock Drills (`tests/test_final_verification_241_248.py::test_f`):**
  - `metrics-timeout` drill (`bad_deploy` with `metrics_timeout=True`): **2 LLM calls** across **2 rounds** (start round 1 + verification round 2), leaving **6 calls** and **2 rounds** headroom for an extra re-plan under the default `8`-call / `4`-round limits.
  - `rejected-approval` drill (`bad_deploy` rejected): **1 LLM call** in **1 round** (start round 1 only), leaving **7 calls** and **3 rounds** headroom under the default `8`-call / `4`-round limits.

---

## 5. TrueForge MCP Tool Discovery & Execution Reliability (Phase 2.4.8 Live Recovery)

### A. Deferred MCP Protocol Investigation (`TrueForge v0.188.0`)
- Inspected `@truefoundry/trueforge-core/dist/core/runtime/DeferredTool.mjs`: TrueForge v0.188.0 supports `"preload": false` via `DeferredTool` (`list_tools`, `get_tool_info`, `get_tool_output_schema`, `call_tool`), where `list_tools`/`get_tool_info` are top-level tools and `serverMap` holds only registered MCP servers (`incident-evidence`, `incident-intel`, `incident-actions`).
- Under Groq's 8,000 TPM limit, `alibaba/gpt-oss-120b` mis-invoked `call_tool(mcp_server="deferred-tools", tool_name="get_tool_info")` and `recall_similar_incidents({})` without `incident_id`, stalling before `rank_root_causes`/`validate_proposal`.
- **Compatibility Fix (`config/trueforge/agent_manifest.json`):** Enabled `"preload": true` with all 6 essential `incident-intel` tools (`recall_similar_incidents`, `rank_root_causes`, `validate_proposal`, `get_runbook`, `verify_fix`, `record_incident_resolution`) in `preload_tools`, trimmed `instructions` (reducing instruction tokens from `613` to `398–410` per call), removed the invalid `reason` arg from `validate_proposal` instructions, and kept `require_approval_for_tools: ["apply_fix"]`.

### B. Rate-Limit & Deadline Hardening (`gateway/services/trueforge_adapter.py`)
- Updated `TrueForgeAdapter._poll_with_rate_limit_resume()` to parse provider `Retry-After` / `"try again in Xs"` hints and apply bounded exponential backoff with jitter (`2.0s`–`64.0s`) instead of a fixed `52.0s` wait.
- Preserved `max_rl_retries` cap, incident `timeout_s` deadline, no-duplicate-execution guard (`apply_fix` already in `accumulated_tools`), and no silent model switching.

### C. Regression Tests (`tests/test_trueforge_reliability_248.py`)
- Added **6** tests covering required MCP tool schemas/arguments, `incident-intel` manifest preloading + `apply_fix` approval gate, `call_tool` envelope unwrapping + error handling, `Retry-After` + bounded backoff + retry budget + no model switch, no retry past `apply_fix`, and `BudgetController` exhaustion + unapproved `apply_fix` refusal.

### D. Live TrueForge `db_conn_leak` Execution Transcript (Non-Mocked)
- **Runtime / Model:** `TrueForge v0.188.0 · standalone` (`http://localhost:8790`), `incident-orchestrator`, `alibaba/gpt-oss-120b` (Groq `openai/gpt-oss-120b`), `AEGIS_ENCRYPT_AT_REST=1`.
- **Gateway Incident:** `IR-001-770bd7ce1f664f71` -> **`status: "awaiting_approval"`** (`raw_status: "AWAITING_HUMAN_APPROVAL"`).
- **TrueForge Session / Approval Turn:** Session `01m95kc20ha9907f83f8kvf13g`, approval pause turn `01m95kg2n4pmkjvpv96vcft3a0`, `tool_call_id: fc_4730b82a-4052-425e-8b34-4b581131a113` (`thread_id: "main"`).
- **Executed MCP Tool Sequence:**
  1. `search_logs(incident_id="IR-001-770bd7ce1f664f71", limit=10, raw_window=false)` -> `129` `HikariPool` errors (`Turn 01m95kc21bk8wxb31m51jdt9qh`, `input_tokens: 2640, output_tokens: 414`)
  2. `get_deploy_history(incident_id="IR-001-770bd7ce1f664f71", service="registration-api")` -> `CFG-204` (`Turn 01m95kc21bk8wxb31m51jdt9qh`, `input_tokens: 2775, output_tokens: 62`; hit Groq 429 `3.885s` -> resumed)
  3. `query_metrics(incident_id="IR-001-770bd7ce1f664f71", inject_timeout=false)` -> `error_rate_pct` peak `24`, `db_connections_active` peak `10` (`Turn 01m95kcgks6mtf36wjv69xg1yf`, `input_tokens: 3096, output_tokens: 126`; hit Groq 429 `12.5175s` -> resumed)
  4. `recall_similar_incidents(incident_id="IR-001-770bd7ce1f664f71", service="registration-api", symptoms=...)` -> `success: true, match_found: false` (`Turn 01m95kd6sp3x83zgtvg88x2vjf`, `input_tokens: 3331, output_tokens: 320`; hit Groq 429 `17.16s` -> resumed)
  5. `rank_root_causes` -> `H1` (`0.98`, `Config change reduced connection pool`, `revert_config`), `H2` (`0.13`, eliminated), `H3` (`0.05`, eliminated), `H4` (`0.05`, eliminated)
  6. `validate_proposal(incident_id="IR-001-770bd7ce1f664f71", proposal_id="PROP-IR-001-770bd7ce1f664f71-1", action="revert_config", target="registration-api", change_id="CFG-204")` -> `status: "passed"`
  7. `apply_fix(...)` -> paused at `APR-IR-001-770bd7ce1f664f71-PROP-IR-001-770bd7ce1f664f71-1` (`PENDING`, zero unapproved execution).

### E. Updated Capability Verification Matrix
| Capability | Live-Verified in TrueForge Run? | Evidence / Note |
| :--- | :--- | :--- |
| **Tool Approval (Compulsory)** | **YES** | Paused at `apply_fix` (`APR-IR-001-770bd7ce1f664f71-...` `PENDING`) |
| **MCP Tools** | **YES** | All 3 SSE servers (`incident-evidence`, `incident-intel`, `incident-actions`) called live |
| **Memory (via `incident-intel` MCP)** | **YES (read)** / **Configured (write)** | `recall_similar_incidents` executed live (`match_found: false`); `memory.enabled: false` in manifest |
| **Dynamic Sub-Agents** | **NO (ran on `main`)** | `dynamic_sub_agents.enabled: true` in manifest, `0` sub-agents spawned (`thread_id: "main"`) |
| **Context Engineering** | **Partial (aggregation)** | `search_logs` aggregation ran live; `compaction` / `large_tool_response` not triggered |
| **Sandboxed Code Execution** | **NO (Windows)** | `sandbox.enabled: false` in manifest; host Python subprocesses ran inside `validate_proposal` |
