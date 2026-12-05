# AEGIS Phase 2.4.3 Implementation Report — Legacy API & Dashboard Security (`AEGIS-AUD-001`)

**Scope:** `AEGIS-AUD-001` (High) only.  
**Status:** Implemented and verified.

---

## 1. Entrypoint Classification: OBSOLETE (with shared helper imports preserved)

`web/server.py` (`IncidentDashboardHandler` on port `8088`) is **OBSOLETE** as an HTTP server entrypoint:
- `README.md` (`:19`, `:277`, `:292`, `:367`) documents `gateway/app.py` on port `8088` serving the React Command Center (`frontend/dist/index.html`) at `/command-center`.
- `start_all.ps1` launches the FastMCP servers and TrueForge runtime only; it does not start `web/server.py`.
- `scripts/demo/run_demo.ps1` and `tests/test_frontend_gateway_integration.py` exercise `main.py` / `gateway/app.py` rather than `web/server.py:run_server()`.
- However, `gateway/app.py`, `tests/test_adversarial_security.py`, and `tests/test_backend_hardening.py` still import Python helper symbols from `web/server.py` (`BackendSessionManager`, `get_scenario_telemetry`, `get_scenario_logs`, `get_applied_fixes`, `get_memory_data`, `_check_port_open`). Therefore, `web/server.py` was retained as a helper module while its HTTP server/mutation surface was gated off by default.

---

## 2. Endpoint & DOM Sink Audit (Before vs After)

### Legacy HTTP Endpoints (`web/server.py:IncidentDashboardHandler`)

| Endpoint | Before | After |
| --- | --- | --- |
| `POST /api/action` (`select_scenario`, `trigger_incident`, `approve`, `reject`, `set_step`, `reset`) | Unauthenticated, no CSRF check, no `Origin`/`Referer` check, unconditional `Access-Control-Allow-Origin: http://127.0.0.1:8088` | **Disabled by default** (`HTTP 410 Gone` unless `AEGIS_ENABLE_LEGACY_WEB=1`). When opted in, enforces loopback-only `Origin`/`Referer` (`403`), authenticated `aegis_session` cookie against SQLite `operator_sessions` (`401`), and `aegis_csrf` cookie + `X-CSRF-Token` header match (`403`). |
| `run_server(port=8088)` | Always started HTTP listener on `127.0.0.1:8088` | Refuses to start (`RuntimeError`) unless `AEGIS_ENABLE_LEGACY_WEB=1`; binds `127.0.0.1` only. |
| `BackendSessionManager.reset()` | Copied raw legacy `memory/baseline_memory.json` (provenance-less) over `memory/memory.json` | Calls `scripts.dev.seed_verified_memory.seed_verified_demo_memory(...)` (falls back to `[]` if unavailable). |
| Response headers (`end_headers()`) | Static CORS header, no CSP or `X-Content-Type-Options` | Adds `Content-Security-Policy` (`default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https:; object-src 'none'; base-uri 'self'`) and `X-Content-Type-Options: nosniff`; emits CORS only for loopback `Origin`. |
| `GET /api/status`, `/api/scenarios`, `/api/scenario`, `/api/ledger`, `/api/memory` | Unauthenticated read-only handlers | **Disabled by default** (`HTTP 410 Gone` unless `AEGIS_ENABLE_LEGACY_WEB=1`). When opted in, require valid `aegis_session` cookie (`HTTP 401` when missing/invalid/expired). |
| `GET /*` (static files in `web/`) | Unauthenticated static file serving (no SSE endpoint existed) | Preserved for static legacy assets; `dashboard.html` served with CSP & `nosniff`. |

### DOM XSS Audit (`frontend/src/` & `web/dashboard.html`)

- **`frontend/src/**/*.{ts,tsx}`:** `0` occurrences of `innerHTML`, `dangerouslySetInnerHTML`, `document.write`, `outerHTML`, or `insertAdjacentHTML`. React JSX text interpolation escapes `<script>`, `<img onerror>`, and attribute-breaking payloads automatically.
- **`web/dashboard.html`:** Contained 33 unescaped dynamic `${sc.*}` / `${h.*}` template interpolations inside `.innerHTML = ...` blocks (`680-1060`), while `logs`, `ledger`, and `memory` already used `escapeHtml(...)`. All dynamic `${sc.*}` and `${h.*}` interpolations inside `.innerHTML` blocks were wrapped with `escapeHtml(...)`.

---

## 3. Files Changed

- `tests/test_legacy_web_security.py` — Regression tests verifying:
  - `(a)` `POST /api/action` mutations fail closed (`410`) by default without `AEGIS_ENABLE_LEGACY_WEB=1`;
  - `(b)` Even with `AEGIS_ENABLE_LEGACY_WEB=1`, unauthenticated, missing-CSRF, and cross-origin `POST /api/action` requests are rejected (`401`/`403`) and `Content-Security-Policy` is present;
  - `(c)` `web/dashboard.html` contains zero unescaped dynamic `.innerHTML` interpolations.
- `frontend/src/test/xss_safety.test.tsx` — Vitest regression test verifying `<script>`, `<img src=x onerror=...>`, and `" onmouseover="` payloads in incident metadata, evidence, and hypotheses render as literal text in `InvestigationPanel` with 0 injected `<script>`, `<img>`, or `[onmouseover]` elements.
- `web/server.py` — Default-disabled legacy HTTP POST mutations (`410`) and `run_server()` opt-in gate (`AEGIS_ENABLE_LEGACY_WEB=1`), opt-in session/CSRF/loopback-origin enforcement, CSP + `nosniff` headers, and `seed_verified_demo_memory` in `BackendSessionManager.reset()`.
- `web/dashboard.html` — Escaped all dynamic `${sc.*}` and `${h.*}` interpolations inside `.innerHTML` templates with `escapeHtml(...)`.

---

## 4. Verification Results

- **Legacy Web Security Tests:** `python -m pytest tests/test_legacy_web_security.py -v` → **6 passed** (covers default `410` on POST/GET `/api/*`, opt-in session/CSRF/origin checks, `escapeHtml` `& < > " '` + attribute breakout + `javascript:` URL checks, and CSP compatibility with `dashboard.html`).
- **Full Backend Pytest Suite (prior to closing-check additions):** `python -m pytest tests -v --tb=short` → **303 passed, 2 skipped, 63 subtests passed** (231.67s).
  - Skipped: `tests/test_backup_recovery.py::TestBackupAndRecovery::test_09_posix_permissions_enforced` (Windows host; POSIX permissions test), `tests/test_trueforge_readonly_spike.py::TestTrueForgeReadonlySpikeLive::test_live_readonly_trueforge_investigation_bad_deploy` (live TrueForge runtime test skipped offline).
  - Includes `tests/test_gateway_api.py` (Gateway approval, CSRF, and `409 Conflict` second-decision tests unchanged and passing) and `tests/test_backend_hardening.py` (all passing).
- **Frontend Vitest & Production Build:**
  - `npm --prefix frontend run test` → **3 test files passed, 21 tests passed** (`src/test/xss_safety.test.tsx` covers `IncidentPanel`, `InvestigationPanel`, `ApprovalQueue`, `EventStream`, and `HistoryScreen`).
  - `npm --prefix frontend run build` (`tsc && vite build`) → succeeded cleanly.

---

## 5. Limits, Tech Debt & Out-of-Scope Notes

- **Tech Debt (`web/server.py` helper imports):** `gateway/app.py`, `tests/test_adversarial_security.py`, and `tests/test_backend_hardening.py` still import `BackendSessionManager`, `get_scenario_telemetry`, `get_scenario_logs`, `get_applied_fixes`, `get_memory_data`, and `_check_port_open` from `web/server.py`. Extracting those shared helpers into a dedicated backend module (e.g. `gateway/services/` or `storage/`) would allow removing `web/server.py` and `web/dashboard.html` completely.
- `web/dashboard.html` retains inline `onclick="..."` handlers and `<script src="https://cdn.tailwindcss.com"></script>`, so the legacy opt-in CSP permits `'self' 'unsafe-inline' https://cdn.tailwindcss.com` for `script-src` while keeping `object-src 'none'` and `base-uri 'self'`.
- Running `npm --prefix frontend run build` regenerated `frontend/dist/` from the pre-existing uncommitted `frontend/src/` changes in the working tree; those unrelated `frontend/dist/` and `frontend/src/` changes were left unstaged.
