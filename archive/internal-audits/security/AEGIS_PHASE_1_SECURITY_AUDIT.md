# AEGIS — Phase 1: Security Validation & Adversarial Hardening Audit (B3.1)

**Branch:** `feat/trueforge-approval-bridge`  
**Base Commit (`HEAD`):** `0976cf5` (`feat: harden AEGIS approval, persistence, and recovery`)  
**Audit Scope:** Gateway, TrueForge Adapter, MCP Servers (`apply_fix_server.py`, `evidence_mcp_server.py`, `incident_intel_server.py`), Security & Privacy Modules (`security/`), Persistence & Budget Stores (`storage/`, `cost_intelligence/`), and Adversarial/Regression Tests (`tests/`).

---

## 1. Executive Summary

Phase 1 security validation confirmed that core fail-closed defenses—operator authentication/CSRF (`security/operator_auth.py`), HMAC approval token binding and single-use SQLite consumption (`state.py`, `apply_fix_server.py`, `storage/approval_store.py`), MCP Bearer token authentication, path/symlink traversal containment (`evidence_mcp_server.py`), envelope AES-256-GCM encryption at rest (`security/encryption_manager.py`, `security/key_manager.py`, `storage/encrypted_records.py`), outbound privacy/PII redaction (`security/privacy_gateway.py`, `security/detectors.py`), and TLS production transport enforcement (`security/transport_policy.py`)—hold under offline adversarial verification.

Two genuine defects were identified and fixed with minimal patches and regression tests:

1. **HIGH — TrueForge `submit_tool_approval` wire contract mismatch (`gateway/services/trueforge_adapter.py`):** Sent camelCase `"toolCallId"` / `"threadId"` keys instead of snake_case `"tool_call_id"` / `"thread_id"` required by `@truefoundry/trueforge-sdk`'s `UserToolApprovalInputEvent.js`.
2. **MEDIUM-HIGH — Budget non-finite/`NaN`/negative bypass & duplicate SQLite reconciliation (`cost_intelligence/budget_controller.py`, `storage/budget_store.py`):** Coerced negative and `NaN` costs to `0.0` via `max(0.0, float(...))`, accepted non-finite/non-positive `ttl_seconds` and non-positive `reasoning_round`, and allowed repeated `SQLiteBudgetStore.reconcile()` calls with `actual_cost_usd` on the same `reservation_id` to append duplicate `budget_ledger` entries.

Pre-existing uncommitted Stage B3.1 backend changes (`gateway/app.py`, `gateway/services/trueforge_adapter.py`, `tests/test_trueforge_readonly_spike.py`), `frontend/` modifications, and `.jsonl.lock` files were preserved untouched outside the targeted fixes. Live TrueForge/Gemini runtime execution was not re-run in this Phase 1 audit (`AEGIS_RUN_LIVE_TRUEFORGE_B3` skipped).

---

## 2. Initial Repository State & Modified Scope

Before Phase 1 edits:
- **Tracked modified backend:** `gateway/app.py`, `gateway/services/trueforge_adapter.py`, `tests/test_adversarial_security.py`
- **Tracked modified frontend:** `frontend/dist/*`, `frontend/src/components/{EventStream,HealthScreen,InvestigationPanel}.tsx`, `frontend/src/store/useAegisStore.ts`, `frontend/src/types/aegis.ts`
- **Untracked:** `applied_fixes.jsonl.lock`, `mcp_audit.jsonl.lock`, `validations.jsonl.lock`, `frontend/dist/assets/*`, `frontend/src/test/stage32_integration.test.tsx`, `tests/test_trueforge_readonly_spike.py`

Files modified by Phase 1 fixes:
- `gateway/services/trueforge_adapter.py`
- `storage/budget_store.py`
- `cost_intelligence/budget_controller.py`
- `tests/test_adversarial_security.py`
- `tests/cost_tests/test_budget_concurrency.py`
- `docs/security/AEGIS_PHASE_1_SECURITY_AUDIT.md` (new report)

---

## 3. Category Audit Findings (A–G & Test Integrity)

### A. Authentication, Session, CSRF, and Transport Security
- **`security/operator_auth.py`**: Enforces >= 14-character `AEGIS_OPERATOR_PASSWORD`, removes plaintext secret from `os.environ` post-init, hashes passwords with PBKDF2-SHA256 (`600_000` iterations), rate-limits login failures (`5` failures / `15` min window), stores SHA-256 digests of session/CSRF tokens in SQLite, sets `HttpOnly` session cookies + `SameSite=Strict`, validates request `Origin`/`Referer`, and verifies CSRF via `hmac.compare_digest`.
- **`security/transport_policy.py` & `gateway/app.py`**: Production mode enforces `https`, verifies TLS cert/key paths exist, fails closed if `OperatorAuth` is unconfigured, and binds CORS origins cleanly. `api_legacy_action` (`/api/action`) is protected by `require_operator_csrf`; its `200 {"status": "ok"}` fallback intentionally accommodates legacy `web/dashboard.html` step controls (`reset`, `next_step`, `prev_step`) while blocking unapproved execution.
- **MCP Network Auth (`apply_fix_server.py`, `evidence_mcp_server.py`, `incident_intel_server.py`)**: All three enforce `BearerAuthMiddleware` with `hmac.compare_digest` and fail closed on empty/missing tokens unless explicitly non-production `ALLOW_INSECURE_MCP_DEV=1`.

### B. Approval, Token Binding, Replay Protection, and Execution Guardrails
- **`state.py` (`verify_approval_token`)**: Verifies HMAC-SHA256 signature, expiration, `decision == "APPROVED"`, and exact binding across `incident_id`, `proposal_id`, `action`, `target_service`, and `change_id`.
- **`apply_fix_server.py` & `storage/approval_store.py`**: Production forbids disabling enforcement (`ALLOW_UNENFORCED_DEV=1` rejected). `apply_fix` validates proposal records, SHA-256 action/target/change binding, 600s staleness window, ledger duplicates, and atomic SQLite `BEGIN IMMEDIATE` consumption (`approval_id` PK + `proposal_id` UNIQUE).
- **`gateway/app.py` (`reconcile_incident`)**: Never calls `apply_fix`; verifies cross-incident/cross-approval ledger consistency and fails closed into `ESCALATED` when `operation_id` is absent or inconsistent.

### C. TrueForge Integration & Wire Contracts
- **Finding #1 Fixed (HIGH):** `TrueForgeAdapter.submit_tool_approval` (`gateway/services/trueforge_adapter.py`) emitted `"toolCallId"` and `"threadId"` instead of `"tool_call_id"` and `"thread_id"` defined by `node_modules/@truefoundry/trueforge-sdk/dist/cjs/serialization/types/UserToolApprovalInputEvent.js`. Fixed to emit snake_case `"tool_call_id"` and `"thread_id"`, preserving `ApprovalAllow` (`{"status": "allow"}`) and `ApprovalDeny` (`{"status": "deny", "reason"?: ...}`).
- **`_validate_readonly_events`**: Enforces allowlisted read-only tools (`READONLY_EVIDENCE_TOOLS` + `READONLY_INTEL_TOOLS`), forbids `tool.approval_required` and `required_actions`, and validates `incident_id` binding in both tool arguments and outputs.

### D. Path Traversal & Input Validation
- **`evidence_mcp_server.py` (`_resolve_incident_path`)**: Rejects URL-encoded `%`, `..`, path separators, drive letters, absolute paths, null bytes, trailing dots, non-matching identifiers, and symlink escapes outside `DATA_DIR`.

### E. Encryption at Rest, Key Management, and Audit Integrity
- **`security/key_manager.py`, `security/encryption_manager.py`, `storage/encrypted_records.py`, `security/audit_integrity.py`**: Uses per-record AES-256-GCM DEKs wrapped by versioned KEKs, random 12-byte nonces, AAD authentication, cross-process JSONL `.lock` synchronization with `fsync`, fail-closed missing-key handling, key separation between `AEGIS_DATA_ENCRYPTION_KEY` and `APPROVAL_SIGNING_SECRET`, and SHA-256 hash-chained `AuditChain` verification.

### F. Privacy Gateway & Detector Hygiene
- **`security/privacy_gateway.py` & `security/detectors.py`**: Applies Unicode `NFKC` normalization, secret/PII regex redaction (API keys, private keys, Bearer tokens, DB URIs with credentials, credential assignments, emails, SSNs, phones), prompt-injection neutralization, and fail-closed `OutboundDataPolicy` checks.

### G. Cost Intelligence & Budget Enforcement
- **Finding #2 Fixed (MEDIUM-HIGH):**
  - `BudgetController.reserve` (`cost_intelligence/budget_controller.py`) and `SQLiteBudgetStore.reserve`/`reconcile` (`storage/budget_store.py`) previously coerced `estimated_cost_usd` / `actual_cost_usd` via `max(0.0, float(...))`, silently turning negative values and `float("nan")` into `0.0` instead of failing closed, and accepted `NaN`/`<= 0` `ttl_seconds` (`NULL` expiry in SQLite) and invalid `reasoning_round <= 0`. Added shared `validate_non_negative_finite` and `validate_positive_finite` helpers in `storage/budget_store.py` (reused in `BudgetController`) plus integer `reasoning_round >= 1` validation.
  - `SQLiteBudgetStore.reconcile` previously inserted into `budget_ledger` without deduplicating `reservation_id`, permitting double-billing on repeated calls. Added `budget_reconciliations (reservation_id PRIMARY KEY)` idempotent guard using `INSERT OR IGNORE` inside the `BEGIN IMMEDIATE` transaction.

### Test Integrity Review
- `tests/test_adversarial_security.py` retains all security assertions (`test_01`–`test_14`); the deterministic port-isolation adjustment in `test_09` and paired `test_10_dashboard_and_gateway_reflect_independent_mcp_states` genuinely exercise mocked and ephemeral TCP health/MCP states without weakening enforcement. Added `test_15_submit_tool_approval_wire_contract_snake_case`.
- `tests/cost_tests/test_budget_concurrency.py` extended with non-finite/negative/invalid input rejection tests and SQLite idempotent reconciliation anti-double-billing tests.

---

## 4. Verification Summary (Run After Final Edit)

| Check | Outcome | Details |
| :--- | :--- | :--- |
| `python -m pytest tests/test_adversarial_security.py -v` | **PASS (exit 0)** | 16 passed (15.39s) |
| Focused security & hardening suites (`security_tests`, `cost_tests`, `test_stage_b2_hardening.py`, `test_validation_enforcement.py`, `test_mcp_security.py`, `test_trueforge_bridge.py`, `test_trueforge_readonly_spike.py`, `test_resilience_hardening.py`, `test_slice4_adversarial.py`, `test_gateway_crash_recovery.py`) | **PASS (exit 0)** | 83 passed, 1 skipped (`AEGIS_RUN_LIVE_TRUEFORGE_B3`), 43 subtests passed (44.26s) |
| `$env:ENFORCE_VALIDATION="1"; python -m pytest tests -q` | **PASS (exit 0)** | 268 passed, 2 skipped (POSIX permission test on Windows + gated live TrueForge test), 57 subtests passed (145.43s) |
| Python static compile (`python -m py_compile` across modified & core security modules) | **PASS (exit 0)** | Clean bytecode compilation across all 15 files |
| `ruff` / `flake8` / `mypy` / `bandit` | **Not installed** | `shutil.which` returned `None` in environment |
| Frontend checks (`tsc` / `vitest` / `vite build`) | **Not triggered** | Zero frontend or Gateway API response schema changes made in Phase 1 |
| Live TrueForge / Gemini runtime check | **Skipped** | Offline Phase 1 validation only (`AEGIS_RUN_LIVE_TRUEFORGE_B3` unset) |

---

## 5. Verdict & Remaining Risks

- **Phase 1 Verdict:** **PASS (Offline & Adversarial Controls Verified)** — All offline security boundaries, HMAC/SQLite approval atomicity, TrueForge wire event schema (`tool_call_id`/`thread_id`), and finite/idempotent budget enforcement pass full regression testing under `ENFORCE_VALIDATION=1`.
- **Remaining Risks / Non-Verified Items:**
  - Live TrueForge + Gemini tool-approval resumption/denial wire exchange (`POST /api/v1/sessions/{id}/turns/{tid}/events`) was verified against `@truefoundry/trueforge-sdk` serialization types and unit-mocked HTTP payloads, not against a live running TrueForge server in this pass.
  - Pre-existing frontend/B3.1 uncommitted edits remain in the working tree awaiting Phase 2 / selective review.
