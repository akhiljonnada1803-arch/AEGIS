# AEGIS Phase 2.4.11 — Live Persistent Approval Gate Verification Report

**Date:** 2026-12-06  
**Baseline Commit:** `451b6e1` (`feat(2.4.10): add production encryption preflight and mandatory TrueForge workflow progression`)  
**Status:** **STOPPED AT STAGE A PREFLIGHT** (per strict stop condition: *"If any preflight fails, stop."*)

---

## 1. Stage A — Preflight Results

| Check | Result | Evidence |
| :--- | :--- | :--- |
| **Baseline commit** | **PASS** | `451b6e1` (`git log -1 --oneline`) |
| **Persistent DB & preserved incident** | **PASS** | `IR-001-6dd2d34dd5504474` confirmed in `data/gateway_state.db` with status `ESCALATED` |
| **Persistent `AEGIS_DATA_ENCRYPTION_KEY`** | **FAIL** | `AEGIS_DATA_ENCRYPTION_KEY present: False` in `.env`, User env, and Machine env |
| **`validate_production_encryption_preflight`** | **FAIL (Fail-Closed)** | `KeyManagementError: AEGIS_DATA_ENCRYPTION_KEY is missing or set to a placeholder; refusing startup in production/encrypted mode.` |

Because `start_all.ps1` and `start_mcp_servers.ps1` enforce `PRODUCTION_MODE=1` and run `validate_production_encryption_preflight()` before launching services, startup is blocked fail-closed until a persistent 32-byte base64 `AEGIS_DATA_ENCRYPTION_KEY` (distinct from `APPROVAL_SIGNING_SECRET`) is configured in `.env` or the host environment.

---

## 2. Stages B & C — Not Executed (Blocked by Preflight)

- **Stage B (Fresh live `db_conn_leak` incident):** **Not executed** (stopped at Stage A).
- **Stage C (Approval verification & persistence across restart):** **Not executed** (stopped at Stage A).
- **Strict Constraints Respected:** No temporary storage used, no key generated/written into `.env` or committed, no security controls weakened, `IR-001-6dd2d34dd5504474` preserved untouched, and zero `apply_fix` calls executed.

---

## 4. Stage A Revalidation (After Key Provisioning)

- **Prior Ledger Dependency Check:** Inspected `validations.jsonl` (`3469` plaintext, `0` encrypted envelopes), `applied_fixes.jsonl` (`154` plaintext, `0` encrypted envelopes), and `mcp_audit.jsonl` (`3068` plaintext, `0` encrypted envelopes). Zero existing records depended on an earlier encryption key.
- **`.env` Gitignore & Provisioning Check:** `.env` confirmed gitignored (`.gitignore:3:*.env`) and `AEGIS_DATA_ENCRYPTION_KEY` confirmed provisioned in `.env` (key material never printed).
- **Preflight & Key Separation:** `validate_production_encryption_preflight()` passed (`PREFLIGHT_PASSED: True`), distinct from `APPROVAL_SIGNING_SECRET` (`DISTINCT_FROM_SIGNING_SECRET: True`).
- **Restart Stability:** Safe SHA-256 fingerprint prefix (`791a38d6bfcd`) matched across separate subprocesses (`FINGERPRINT_STABLE: True`), and an encrypted temp ledger write was decrypted cleanly across a subprocess restart (`ENCRYPTED_ROUNDTRIP_RESTART: 1 IR-TEST`) with zero plaintext leakage.
- **Runtime & MCP Propagation (`start_all.ps1`):**
  - `evidence_mcp_server.py` (`8791`), `apply_fix_server.py` (`8792`), `incident_intel_server.py` (`8793`), and `TrueForge v0.188.0` (`localhost:8790`) all started cleanly and passed preflight.
  - Startup logs confirmed `encryption_at_rest: true` on `actions-mcp` (`enforce_validation: true, enforce_approval: true`) and `intel-mcp`, while `start_mcp_servers.ps1` strips `AEGIS_DATA_ENCRYPTION_KEY` before launching `evidence_mcp_server.py`.
- **Persistent DB & Secret Scan:** `data/gateway_state.db` remains in use with `IR-001-6dd2d34dd5504474` preserved (`ESCALATED`); `python scripts/dev/scan_staged_secrets.py` passed (`0` secrets leaked); zero key material in console, logs, git changes, or reports.
- **Next:** Ready for Stage B/C on explicit instruction (no new incident triggered yet).

---

## 5. Stage B — Fresh Live `db_conn_leak` Execution

- **Startup & Preflight:** Started via `start_all.ps1` (`evidence_mcp_server.py` `8791`, `apply_fix_server.py` `8792`, `incident_intel_server.py` `8793`, `TrueForge v0.188.0` `localhost:8790`) with `validate_production_encryption_preflight()` passing (`GATEWAY_PREFLIGHT_OK: True`) against persistent `data/gateway_state.db`.
- **Incident & Session IDs:**
  - **Incident ID:** `IR-001-7d51f906a9c04c40`
  - **TrueForge Session ID:** `01m9605tmgdkvb04z4xkzdg8rm`
  - **Approval Pause Turn / Tool Call:** `01m9609jgxfrp6cxs17kzhjj1b` / `fc_00952b28-9647-4b49-a371-76d404dca806` (`thread_id: "main"`)
  - **Model / Provider:** `alibaba/gpt-oss-120b` (Groq `openai/gpt-oss-120b`)
  - **Settled Time:** `92s` (handled 4 Groq 429 backoffs: `8.98s`, `19.73s`, `32.02s`, `31.37s`) -> **`status: "awaiting_approval"`** (`raw_status: "AWAITING_HUMAN_APPROVAL"`).
- **Actual MCP Tool Calls Executed Live (0 mocks):**
  1. `search_logs` -> `129` `HikariPool` errors (`2026-11-20T08:59:05Z`–`09:10:05Z`)
  2. `query_metrics` -> `error_rate_pct` peak `24`, `db_connections_active` peak `10`
  3. `get_deploy_history` -> `CFG-204` (`2026-11-20T08:58:00Z`)
  4. `recall_similar_incidents` -> `success: true`
  5. `rank_root_causes` -> `H1` (`0.98`, `Config change reduced connection pool`, `revert_config`), `H2` (`0.13`, eliminated), `H3` (`0.05`, eliminated), `H4` (`0.05`, eliminated)
  6. `validate_proposal` -> `PROP-IR-001-7d51f906a9c04c40-1`, `status: "passed"` (genuinely written and decrypted from encrypted `validations.jsonl`: `sha256: fd7d071c59c0738fd48cdf1e2d4d0f544da817f552237356ba4939ade01d89a3`, `utc_time: 2026-12-06T15:41:16Z`)
  7. `apply_fix` -> paused at TrueForge approval gate (`tool.approval_required`).

---

## 6. Stage C — Persistent Approval Verification (STOPPED FOR REVIEW)

- **Approval ID:** `APR-IR-001-7d51f906a9c04c40-PROP-IR-001-7d51f906a9c04c40-1`
- **Approval State:** `PENDING` (`status: "pending"`)
- **Incident / Proposal Binding:** `incident_id="IR-001-7d51f906a9c04c40"`, `proposal_id="PROP-IR-001-7d51f906a9c04c40-1"`, `action="revert_config"`, `target="registration-api"`, `change_id="CFG-204"`, `risk="medium"`.
- **Target Configuration & Rollback:** `db.pool.max_connections` current `10` -> proposed `50`; blast radius: brief connection reset (~2–5s transient interruption); rollback: re-apply `CFG-204` (`10`).
- **HMAC & Single-Use Enforcement:** Gateway mints the HMAC approval token server-side only upon explicit operator authorization; `consumed_approvals.db` shows `0` consumed rows for this `approval_id`.
- **Zero Remediation Executed:** `applied_fixes.jsonl` remained `69989` bytes before and `69989` bytes after.
- **Gateway Restart Persistence:** Fresh `GatewayController()` reload from `data/gateway_state.db` retrieved `reloaded_status: "awaiting_approval"`, `reloaded_approval_id: "APR-IR-001-7d51f906a9c04c40-PROP-IR-001-7d51f906a9c04c40-1"`, `reloaded_approval_status: "pending"`.
- **Limitations:** `thread_id: "main"` (dynamic sub-agents did not spawn in this run); Gateway process requires `AEGIS_ENV=development` / `PRODUCTION_MODE=0` locally when connecting to loopback `http://localhost:8790` while MCP servers run in `PRODUCTION_MODE=1` with `AEGIS_ENCRYPT_AT_REST=1`.

**STOPPED AT HUMAN APPROVAL CHECKPOINT.** No approval, rejection, or `apply_fix` execution was performed.
