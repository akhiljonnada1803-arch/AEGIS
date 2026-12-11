# AEGIS — Security & Cost Optimization Audit (Phase Zero)

**Audit Date:** 2026-11-26  
**Baseline Verified:**
- Python suite (`$env:ENFORCE_VALIDATION="1"; python -m unittest discover -s tests -p "test_*.py"`): **120/120 passed** (`52.226s`)
- Frontend Vitest (`npx vitest run`): **5/5 passed** (`475ms`)

---

## 1. Existing Components & Confirmed Working Protections

| Subsystem | Location | Verified Status |
| :--- | :--- | :--- |
| **Orchestrator & State Machine** | `agents/orchestrator.py`, `state.py` | Enforces `AWAITING_HUMAN_APPROVAL`, deterministic analysts, bounded retries, Protocol DI (`memory_store`, `cost_tracker`, `privacy_gateway`). |
| **Approval & Validation Security** | `apply_fix_server.py`, `incident_intel_server.py`, `agents/sandbox_runner.py`, `agents/approval_bridge.py` | HMAC-SHA256 `approval_token` bound to `incident_id`, `proposal_id`, `action`, `target_service`, `change_id`; `ENFORCE_VALIDATION=1` SHA-256 validation check; Bearer auth on SSE MCP ports `8792`/`8793`. |
| **Privacy & Encryption Modules** | `security/` (`data_classifier.py`, `detectors.py`, `privacy_gateway.py`, `key_manager.py`, `encryption_manager.py`, `audit_integrity.py`), `storage/encrypted_records.py` | `AES-256-GCM` envelope encryption (`KEK`/`DEK`), key separation (`AEGIS_DATA_ENCRYPTION_KEY != APPROVAL_SIGNING_SECRET`), fail-closed `PrivacyGateway`, SHA-256 `AuditChain`, `EncryptedRecordStore` — **unit-tested, not yet wired into legacy JSONL writers**. |
| **Cost Intelligence** | `cost_intelligence/` (`pricing_registry.py`, `cost_tracker.py`, `budget_controller.py`, `model_router.py`) | Token/tool/USD accounting, deterministic-first `ModelRouter`, `BudgetController` escalation (`TIER_3_HUMAN_ESCALATION`) — **unit-tested & wired into `GatewayController`/`IncidentOrchestrator`**. |
| **Dashboard Gateway & UI** | `gateway/app.py`, `gateway/event_bus.py`, `gateway/services/`, `frontend/` | Exposes `/api/health`, `/api/topology`, `/api/incidents*`, `/api/approvals*`, `/api/events` (SSE + `Last-Event-ID`), `/api/cost/summary`, `/api/cost/incidents/{id}`, `/api/security/status`; zero `approval_token` leakage; `401`/`409` approval enforcement. |

---

## 2. Sensitive Persistence Inventory (Plaintext Gaps)

| Path | Writers / Readers | Sensitivity | Current Format | Risk |
| :--- | :--- | :--- | :--- | :--- |
| `applied_fixes.jsonl` | `apply_fix_server.py` (append/read), `incident_intel_server.py` (read) | **CONFIDENTIAL** (execution audit, targets, change IDs) | Plaintext JSONL | **HIGH** |
| `validations.jsonl` | `agents/sandbox_runner.py` (append), `incident_intel_server.py` (append), `apply_fix_server.py` (read) | **CONFIDENTIAL** (SHA-256 validation proofs, targets) | Plaintext JSONL | **HIGH** |
| `mcp_audit.jsonl` | `mcp_client/client.py` (append) | **CONFIDENTIAL** (tool calls, args, results) | Plaintext JSONL | **HIGH** |
| `memory/memory.json` | `memory/memory_store.py` (atomic JSON read/write) | **CONFIDENTIAL** (sanitized summaries, fixes) | Plaintext JSON | **MEDIUM** |
| `data/incidents/<scenario>/report.md` & `escalation_summary.md` | `agents/orchestrator.py` | **CONFIDENTIAL** | Plaintext Markdown | **LOW-MEDIUM** |

---

## 3. Data Flow & Network Boundary Findings

1. **LLM Call Sites:**
   - **TrueForge Runtime (`config/trueforge/agent_manifest.json`):** `google-gemini/gemini-3-1-flash-lite` communicates with MCP SSE servers (`8791`, `8792`, `8793`). Local `IncidentOrchestrator` runs deterministically without direct external LLM SDK calls.
   - **Gap:** `PrivacyGateway` is implemented and unit-tested (`tests/test_v2_architecture.py`) but not yet wired as a mandatory outbound wrapper on `evidence_mcp_server.py` / `incident_intel_server.py` responses or `mcp_client` tool results.
2. **Approval Replay Protection:**
   - **Current:** `apply_fix_server.py` uses a process-local `threading.Lock` + `applied_fixes.jsonl` scan.
   - **Gap (CRITICAL for multi-worker):** Not atomic across multiple OS processes; needs shared transactional store (SQLite/PostgreSQL/Redis adapter).
3. **Transport Security:**
   - **Current:** Loopback HTTP/SSE (`127.0.0.1:8088`, `8790`–`8793`).
   - **Gap (HIGH for production):** No startup guard rejecting insecure non-loopback HTTP when `AEGIS_ENV=production` / TLS config is absent.
4. **Dashboard Visibility:**
   - **Current:** Backend exposes `/api/cost/summary`, `/api/cost/incidents/{id}`, and `/api/security/status`, but `frontend/src/` does not yet render dedicated Cost & Security status panels.

---

## 4. Recommended Implementation Order (Bounded Slices)

1. **Slice 1 (Phase 1 — CRITICAL):** Integrate `EncryptedRecordStore` + `EncryptionManager` into `applied_fixes.jsonl`, `validations.jsonl`, and `mcp_audit.jsonl` (gated cleanly with fail-closed behavior when encryption is enabled, plus a non-destructive legacy plaintext-to-encrypted migration CLI/helper).
2. **Slice 2 (Phase 2 & 3 — CRITICAL):** Wire `PrivacyGateway` outbound sanitization into `evidence_mcp_server.py` / `mcp_client` + add prompt-injection neutralization and `KeyManager` rotation/KMS adapter tests.
3. **Slice 3 (Phase 5 — CRITICAL):** Add atomic cross-process approval consumption store (`storage/approval_store.py` backed by SQLite `BEGIN IMMEDIATE` / PostgreSQL-compatible interface) integrated into `apply_fix_server.py`.
4. **Slice 4 (Phase 4 & 6–10 — HIGH):** Production TLS/loopback enforcement guard, `BudgetController` reservation/reconciliation concurrency tests, and `EvidenceOptimizer` caching/dedup.
5. **Slice 5 (Part 6 — Dashboard):** Surface `/api/cost/summary`, `/api/cost/incidents/{id}`, and `/api/security/status` in the React Command Center UI.



## 6. Operator Authentication (Implemented on `feat/operator-authentication`)

- `security/operator_auth.py`: PBKDF2-HMAC-SHA256 password verification (600,000 iterations), random per-account salt, opaque random session IDs stored as SHA-256 digests in SQLite, eight-hour expiry, server-side revocation, CSRF double-submit validation, origin checks, and login throttling.
- `gateway/app.py`: operational REST routes and SSE require an authenticated operator; mutating routes additionally require CSRF validation. Approval decisions use the authenticated session username and require an explicit approval ID. Caller-provided operator labels are no longer trusted.
- `frontend/src/components/LoginPage.tsx`, `frontend/src/store/useAegisStore.ts`: sign-in, sign-out, session bootstrap, CSRF header handling, and SSE session-expiry handling. The editable operator identity field has been removed.
- `tests/test_gateway_api.py`: covers unauthenticated access denial, login/logout, login throttling, CSRF enforcement, and approval identity binding.

**Deployment requirement:** set `AEGIS_OPERATOR_USERNAME`, `AEGIS_OPERATOR_PASSWORD` (minimum 14 characters), and a persistent `AEGIS_AUTH_DB_PATH` before operators can sign in. Production must use HTTPS so session cookies receive the `Secure` attribute. See `docs/OPERATOR_AUTHENTICATION.md`.

**Verification status:** code and test changes are committed on the feature branch; the test suite has not yet been executed in this environment. Do not treat this implementation as runtime-verified until CI and local integration tests pass.
