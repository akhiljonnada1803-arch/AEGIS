# AEGIS — Slice 4 Security & Cost Adversarial Review

**Review Date:** 2026-11-26  
**Scope:** Independent adversarial verification of Slice 4 (`security/transport_policy.py`, `cost_intelligence/budget_controller.py`, encrypted persistence paths, and FastAPI/React Cost & Security dashboard integration).

---

## 1. Confirmed Protections

| Control | Verified Behavior | Evidence |
| :--- | :--- | :--- |
| **Transport Policy Validator** | `validate_transport_config()` rejects `http://` and missing TLS certs when `env_mode="production"`, and restricts `http://` to loopback hosts in `development`. | `security/transport_policy.py`, `tests/security_tests/test_transport_security.py` |
| **In-Process Budget Locking** | `BudgetController.reserve()` and `reconcile()` serialize concurrent threads inside a single process via `threading.Lock()`. | `cost_intelligence/budget_controller.py`, `tests/cost_tests/test_budget_concurrency.py` |
| **Opt-In Encrypted JSONL Ledgers** | When `AEGIS_ENCRYPT_AT_REST=1`, `applied_fixes.jsonl`, `validations.jsonl`, and `mcp_audit.jsonl` write AES-256-GCM envelopes and fail closed when `AEGIS_DATA_ENCRYPTION_KEY` is missing. | `storage/encrypted_records.py`, `tests/security_tests/test_encrypted_storage.py` |
| **Read-Only Dashboard Cost & Security Endpoints** | `GET /api/cost/summary`, `GET /api/cost/incidents/{id}`, and `GET /api/security/status` are read-only, leak zero keys/tokens, and never trigger `IncidentOrchestrator` or LLM calls. | `gateway/app.py`, `gateway/services/health_service.py` |

---

## 2. Unverified / Incomplete Protections & Actual Vulnerabilities

### Vulnerability 1 — Transport Policy Not Enforced in Runtime Execution Paths (**Severity: HIGH**)
- **Affected Files:** `gateway/app.py` (`create_app`, `uvicorn.run`, `_check_trueforge_status`), `agents/approval_bridge.py` (`fetch_and_bridge_trueforge_approval`), `mcp_client/connection.py`, `gateway/services/health_service.py` (`get_security_status`).
- **Finding:** `validate_transport_config()` is defined in `security/transport_policy.py` and tested in isolation, **but is never called by FastAPI startup, `mcp_client`, or `approval_bridge.py`**. Furthermore, `get_security_status()` reports `transport_mode` from `AEGIS_ENV` without verifying TLS enforcement.
- **Impact:** Starting AEGIS with `AEGIS_ENV=production` does **not** block plaintext `http://` server startup or outbound HTTP requests.
- **Recommended Fix:** Invoke `validate_transport_config()` at FastAPI startup (`create_app` / `__main__`), in `MCPConnection.connect_sync()`, and in `fetch_and_bridge_trueforge_approval()` when `AEGIS_ENV=production`.

### Vulnerability 2 — BudgetController Is Process-Local Only & Lacks Reservation TTL (**Severity: HIGH**)
- **Affected Files:** `cost_intelligence/budget_controller.py`, `cost_intelligence/cost_tracker.py`.
- **Finding:**
  1. `BudgetController._reservations` and `CostTracker._records` are in-memory Python dicts/lists. **Two separate OS processes** each start with empty state and can both reserve/spend up to `per_incident_usd` / `monthly_usd`, exceeding shared budgets.
  2. `BudgetController.reserve()` / `reconcile()` is not yet wired into `IncidentOrchestrator` or `GatewayController`.
  3. If a caller raises an unhandled exception or crashes before calling `reconcile(res_id)`, the reservation remains stuck in `_reservations` until process restart.
- **Impact:** Multi-worker deployments can overspend budgets; failed requests without `try/finally: reconcile()` leak budget capacity.
- **Recommended Fix:** Back `BudgetController` with a SQLite WAL `BEGIN IMMEDIATE` `BudgetStore` (mirroring `storage/approval_store.py`) with `expires_at` reservation TTL, or PostgreSQL in multi-host production, and wrap caller dispatch in `try ... finally: reconcile()`.

### Vulnerability 3 — Encryption-at-Rest Defaults to Off & Excludes MemoryStore / Cost Records / Backups (**Severity: MEDIUM-HIGH**)
- **Affected Files:** `storage/encrypted_records.py` (`encryption_at_rest_enabled`), `memory/memory_store.py`, `cost_intelligence/cost_tracker.py`, `scripts/reset_demo_state.ps1`.
- **Finding:**
  1. `AEGIS_ENCRYPT_AT_REST` defaults to `"0"`, so out-of-the-box runs persist **plaintext** JSONL to `applied_fixes.jsonl`, `validations.jsonl`, and `mcp_audit.jsonl`.
  2. `MemoryStore` (`memory/memory.json`) writes plaintext JSON.
  3. `CostTracker` stores records in memory only (no `EncryptedRecordStore` persistence).
  4. `migrate_plaintext_jsonl()` and `scripts/reset_demo_state.ps1` leave plaintext `.bak` / archive files on disk.
- **Recommended Fix:** Default `AEGIS_ENCRYPT_AT_REST=1` in production profiles (`AEGIS_ENV=production`), integrate `EncryptedRecordStore` into `MemoryStore` and `CostTracker` persistence, and document/automate secure deletion of plaintext `.bak` files after migration verification.

---

## 3. Adversarial Tests Executed & Actual Results

Added `tests/test_slice4_adversarial.py` to independently demonstrate and verify:
1. **Production transport bypass detection:** `validate_transport_config("http://...", env_mode="production")` raises `TransportSecurityError`, while `create_app()` with `AEGIS_ENV=production` still constructs without enforcing TLS (confirming Vulnerability 1).
2. **Multi-process budget overspending:** Two separate OS processes (`multiprocessing.Process`) running `BudgetController.reserve()` against `$0.05` budget with `$0.03` reservation **both succeed** (`total reserved = $0.06 > $0.05`), confirming Vulnerability 2.
3. **Reservation leak on failure:** A raised exception before `reconcile()` leaves the reservation active and blocks subsequent legitimate reservations.
4. **Plaintext vs. encrypted persistence bytes:** With `AEGIS_ENCRYPT_AT_REST=0`, persisted bytes contain plaintext action names; with `AEGIS_ENCRYPT_AT_REST=1`, persisted bytes contain only `AES-256-GCM` envelopes and wrong-key decryption raises `EncryptionError`.
5. **Dashboard safety:** `GET /api/cost/summary` and `GET /api/security/status` return `200`, leak zero secrets/tokens, and leave `GatewayController.sessions` empty (zero agent/LLM invocations triggered on refresh).

