# AEGIS Phase 2.4.10 — TrueForge Workflow Reliability & Production Configuration Hardening

**Date:** 2026-12-06  
**Baseline:** Phase 2.4.9 Stage 1 (`IR-001-6dd2d34dd5504474`, preserved untouched in `data/gateway_state.db`)

---

## 1. Root Causes of Both Blockers

1. **Blocker 1 — Missing Production Encryption Key & Preflight (`Workstream A`):**
   - `start_all.ps1` and `start_mcp_servers.ps1` set `PRODUCTION_MODE="1"` for the MCP servers, which enables `AEGIS_ENCRYPT_AT_REST=1` in `apply_fix_server.py` and `incident_intel_server.py`.
   - Neither startup script nor `gateway/app.py:create_app()` checked `AEGIS_DATA_ENCRYPTION_KEY` at startup; `.env` did not configure `AEGIS_DATA_ENCRYPTION_KEY`, so services booted and only failed later when `validate_proposal` attempted to write to `validations.jsonl` (`KeyManagementError`).
   - Additionally, `start_mcp_servers.ps1` did not explicitly scope `AEGIS_DATA_ENCRYPTION_KEY` away from `evidence_mcp_server.py`.
2. **Blocker 2 — Early Text-Only Turn Termination (`Workstream B`):**
   - `TrueForgeAdapter._poll_with_rate_limit_resume()` (`gateway/services/trueforge_adapter.py`) previously resumed only on `status == "error"` (HTTP 429 rate limits).
   - When `alibaba/gpt-oss-120b` ended a turn with `status == "done"` (text-only summary) after `rank_root_causes` or after `validate_proposal`, `start_incident_turn()` immediately failed without advancing the mandatory `rank_root_causes -> validate_proposal -> apply_fix -> awaiting_approval` sequence.

---

## 2. Files Changed

- `security/key_manager.py`: Added `validate_production_encryption_preflight()` enforcing non-empty, non-placeholder, 32-byte base64 `AEGIS_DATA_ENCRYPTION_KEY` and key separation (`!= APPROVAL_SIGNING_SECRET`) in `PRODUCTION_MODE=1` / `AEGIS_ENV=production` / `AEGIS_ENCRYPT_AT_REST=1`, without logging key material.
- `gateway/app.py`: Invoked `validate_production_encryption_preflight()` at the start of `create_app()` when `PRODUCTION_MODE=1` or `AEGIS_ENCRYPT_AT_REST=1`.
- `start_all.ps1` & `start_mcp_servers.ps1`: Added production encryption preflight before starting MCP servers or TrueForge; scoped `AEGIS_DATA_ENCRYPTION_KEY` to `apply_fix_server.py` and `incident_intel_server.py` (stripped from `evidence_mcp_server.py`).
- `gateway/services/trueforge_adapter.py`: Added `_latest_validate_proposal_status()` and bounded orchestrator-controlled progression (`require_approval_pause=True`, `max_progression_resumes=2`) in `_poll_with_rate_limit_resume()`.
- `tests/test_phase_2410_reliability.py`: Added 11 regression tests for Workstreams A and B.

---

## 3. Configuration-Loading Behavior

- `start_all.ps1` and `start_mcp_servers.ps1` load `.env` into the process environment (excluding gateway-only operator credentials) and run `validate_production_encryption_preflight()` before launching services under `PRODUCTION_MODE=1`.
- `KeyManager` and `validate_production_encryption_preflight()` reject missing, placeholder, malformed, or non-32-byte keys with `KeyManagementError` (no plaintext fallback, no ephemeral key generation in production), while preserving decryption compatibility with existing 32-byte base64 keys across restarts.
- `evidence_mcp_server.py` receives only `EVIDENCE_MCP_TOKEN` (no `AEGIS_DATA_ENCRYPTION_KEY` or `APPROVAL_SIGNING_SECRET`); `apply_fix_server.py` receives `ACTIONS_MCP_TOKEN`, `APPROVAL_SIGNING_SECRET`, and `AEGIS_DATA_ENCRYPTION_KEY`; `incident_intel_server.py` receives `INTEL_MCP_TOKEN` and `AEGIS_DATA_ENCRYPTION_KEY`.

---

## 4. Workflow Progression Design

- `start_incident_turn()` passes `require_approval_pause=True` to `_poll_with_rate_limit_resume()`.
- On every settled turn before `apply_fix`:
  1. If `apply_fix` is already in `accumulated_tools`, stop immediately (prevents duplicate `apply_fix`).
  2. If `_latest_validate_proposal_status()` is `"failed"`, fail closed immediately (`TrueForgeAdapterError`) without calling `apply_fix`.
  3. If `status == "error"` and rate-limited (429), apply existing bounded `Retry-After` + exponential backoff with jitter and retry within `max_rl_retries` / `timeout_s`.
  4. If `status == "done"` (text-only), consume 1 of `max_progression_resumes=2`:
     - If `validate_proposal` already `"passed"`, instruct TrueForge to call `apply_fix` directly without re-running `validate_proposal`.
     - Otherwise, instruct TrueForge to call `validate_proposal` and then `apply_fix` without repeating evidence/ranking tools.
  5. Exhausting `max_progression_resumes` or `timeout_s` fails closed with `TrueForgeAdapterError`. No silent model switching or automatic approval occurs.

---

## 5. Tests & Results (Run After Final Edits)

- **Phase 2.4.10 Tests (`tests/test_phase_2410_reliability.py`):** **11 passed** (`1.78s`) — covering missing/valid/invalid/reused encryption keys, dev-mode behavior, MCP env propagation, restart decryption compatibility, progression after `rank_root_causes`, progression after `validate_proposal` without duplicate validation, text-only fail-closed escalation, 429 during progression, and validation failure abort.
- **Full Backend Pytest Suite (`python -m pytest tests -v --tb=short`):** **350 passed, 2 skipped, 1 warning, 63 subtests passed** (`303.77s`).
  - Skipped: `tests/test_backup_recovery.py::TestBackupAndRecovery::test_09_posix_permissions_enforced` (Windows host) and `tests/test_trueforge_readonly_spike.py::TestTrueForgeReadonlySpikeLive::test_live_readonly_trueforge_investigation_bad_deploy` (live TrueForge offline).
- **Frontend Tests (`npm --prefix frontend run test`):** **3 test files passed, 21 passed**.
- **Frontend Build (`npm --prefix frontend run build`):** `tsc && vite build` succeeded.
- **Secret Scan (`python scripts/dev/scan_staged_secrets.py`):** Passed (`0` secrets).

---

## 6. Security Implications & Remaining Limitations

- **Security:** No plaintext fallback, no key material logged, no approval bypass, HMAC + single-use approval controls preserved, and `IR-001-6dd2d34dd5504474` left untouched in `data/gateway_state.db`.
- **Remaining Limitations:**
  - Live TrueForge end-to-end execution of the new progression mechanism was not triggered in this phase (per instruction: stop after implementation and tests).
  - Running `start_all.ps1` / `start_mcp_servers.ps1` (`PRODUCTION_MODE=1`) requires setting a valid 32-byte base64 `AEGIS_DATA_ENCRYPTION_KEY` in `.env` or environment before startup.
