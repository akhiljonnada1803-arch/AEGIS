# AEGIS – Slice 4: Frontend and Backend API Integration (`SLICE_4_FRONTEND_API_INTEGRATION_REPORT.md`)

**Date:** 2026-11-27  
**Scope:** Integrate Rohit's light-theme landing page experience into the active `frontend/` Vite + React + Zustand build backed by the canonical FastAPI gateway (`gateway/app.py`).

---

## 1. Existing Architecture

- **Canonical Production Backend (`gateway/app.py`):** FastAPI server on port `8088` exposing `/api/health`, `/api/topology`, `/api/incidents`, `/api/incidents/{id}`, `/api/incidents/trigger`, `/api/approvals`, `/api/approvals/{id}/decision`, `/api/events` (SSE), `/api/memory`, `/api/ledger`, `/api/cost/summary`, `/api/cost/incidents/{id}`, and `/api/security/status`, and serving `frontend/dist/index.html`.
- **Legacy Server (`web/server.py`):** Python `http.server` exposing `/api/action`, `/api/scenario`, `/api/status`, `/api/ledger`, `/api/memory`.
- **Rohit's Unintegrated UI (`Hero.tsx`, `Hero.css`, `web/dashboard.html`, `web/index.html`):** Light-theme (`#f8f7f3`, `#ff7a2f`) landing/dashboard pages targeting legacy `web/server.py` endpoints and containing client-side mock state (`Verified Recovered` button toggle, hardcoded `RegistrationController`/`CheckoutController` logs).

---

## 2. Problems Identified

1. `web/dashboard.html` and `web/index.html` called `/api/action`, `/api/scenario`, and `/api/status`, which do not exist in `gateway/app.py`.
2. `Hero.tsx` and `Hero.css` sat at the repository root unused by `frontend/src/` and used a client-side `setResolved(true)` toggle instead of real backend approval endpoints.
3. `useAegisStore` lacked explicit `isLoadingSnapshot` and `snapshotError` fields for clean loading/error state rendering in the landing view.
4. `tests/test_gateway_api.py` contained two stale assertions (`events == []` instead of `len(events) == MAX_EVENT_HISTORY`, and `"rejected"`/`"approved"` instead of `"reject"`/`"approve"` with `approver: ""` for `401`).

---

## 3. Canonical Architecture Decision

- **Single Canonical Backend:** `gateway/app.py` (FastAPI) is the sole production backend. No second backend was introduced.
- **Single Canonical Frontend Build:** `frontend/` (React + Vite + TypeScript + Zustand + React Three Fiber) built into `frontend/dist/` and served directly by `gateway/app.py` at `/`.
- **Unified Light-Theme Landing + Command Center:** Added `LandingPage.tsx` (`"Mission Brief"` in the sidebar) inside `frontend/src/`, preserving Rohit's warm light-theme palette (`#f8f7f3`, `#ffffff`, `#e7e5e4`, `#ff7a2f`) while connecting 100% to live `useAegisStore` gateway data.

---

## 4. Frontend Changes

- `frontend/src/types/aegis.ts`: Added `"landing"` to `NavSection`.
- `frontend/src/store/useAegisStore.ts`: Added `isLoadingSnapshot` and `snapshotError` state tracking in `fetchSnapshot()`.
- `frontend/src/components/Sidebar.tsx`: Added `"Mission Brief"` (`landing`) navigation item with `Shield` icon.
- `frontend/src/components/LandingPage.tsx`: Created light-theme Mission Brief landing component with live gateway status badge, live KPI cards, 5-stage pipeline walkthrough, live `/api/incidents` scenario cards (including `IR-007` Apache and `IR-008` SSH), loading/error/empty states, and real `triggerIncident()` / `selectIncident()` actions.
- `frontend/src/App.tsx`: Routed `activeNav === 'landing'` to `<LandingPage />`.
- `frontend/src/test/dashboard.test.tsx`: Added Vitest test verifying `LandingPage` renders live `IR-007`/`IR-008` incidents, removes hardcoded `RegistrationController` logs, and renders `BACKEND UNREACHABLE — NO DATA AVAILABLE` when disconnected.

---

## 5. Backend API Changes

- No new backend endpoints were needed; all required data is already served by `gateway/app.py`.
- Added `tests/test_frontend_gateway_integration.py` (3 tests) and updated `tests/test_gateway_api.py` (`test_dedupe_and_history_cap_and_replay_gap` and `test_approval_auth_and_conflict` assertions).

---

## 6. Endpoint Mapping Table

| UI Requirement | Legacy Endpoint (`web/server.py`) | Canonical Gateway Endpoint (`gateway/app.py`) |
| :--- | :--- | :--- |
| System / Dependency Health | `GET /api/status` | `GET /api/health`, `GET /api/security/status` |
| Scenario List | `GET /api/scenario` | `GET /api/incidents` |
| Incident Details, Evidence, Logs | `GET /api/scenario?id=...` | `GET /api/incidents/{id}` |
| Trigger Incident | `POST /api/action` | `POST /api/incidents/trigger` |
| Human Approval Decision | `POST /api/action` | `POST /api/approvals/{approval_id}/decision` |
| Infrastructure Topology | *(none)* | `GET /api/topology` |
| Historical Memory & Ledger | `GET /api/memory`, `GET /api/ledger` | `GET /api/memory`, `GET /api/ledger` |
| Live Updates | *(polling)* | `GET /api/events` (SSE + `Last-Event-ID`) |

---

## 7. Mock Data Removal

- `LandingPage.tsx` does **not** include the hardcoded `RegistrationController` / `CheckoutController` logs from `web/dashboard.html` or the client-side `Approve Fix` -> `Verified Recovered` mock toggle from root `Hero.tsx`.
- All incident cards, counts, topology node counts, and approval counts come directly from `useAegisStore` hydrated by `gateway/app.py`.

---

## 8. Security Verification

- **Server-Side Approval Preserved:** `LandingPage.tsx` can only trigger scenarios (`POST /api/incidents/trigger`) or navigate to `Investigation` / `Approvals`; remediation still requires `POST /api/approvals/{id}/decision` with `X-Operator-Id` (`401` when missing, `409` on replay) and HMAC-SHA256 `apply_fix` verification.
- **No Secrets Exposed:** Zero tokens, encryption keys, or `approval_token`s are sent to the browser.

---

## 9. Frontend Test Results

```powershell
Set-Location frontend
npx vitest run
```
- **Result:** **6/6 tests passed** in `frontend/src/test/dashboard.test.tsx` (`247ms`).

---

## 10. Backend Test Results (`ENFORCE_VALIDATION=1`)

```powershell
$env:ENFORCE_VALIDATION="1"
python -m unittest discover -s tests -p "test_*.py"
```
- **Result:** **157/157 tests passed** (`41.948s`, `OK`), including `test_frontend_gateway_integration.py` (3/3) and `test_gateway_api.py` (5/5).

---

## 11. Production Build Verification

```powershell
Set-Location frontend
npx tsc --noEmit
npm run build
```
- **Result:** `tsc` exited `0`; Vite built `frontend/dist/index.html`, `frontend/dist/assets/index-BDUSFGmV.css`, and `frontend/dist/assets/index-DfetLulP.js` (`5.34s`).
- `TestFrontendGatewayIntegration.test_gateway_serves_production_frontend_dist` verified `GET /` on `gateway/app.py` returns `200` with `frontend/dist/index.html` and `/assets/`.

---

## 12. Remaining Issues

- Legacy static files (`Hero.tsx`, `Hero.css`, `web/dashboard.html`, `web/hero.html`, `web/syntra.html`, `web/anime.umd.js`) remain on disk for reference and are not served by `gateway/app.py`; they can be archived/removed in a cleanup pass if desired.
