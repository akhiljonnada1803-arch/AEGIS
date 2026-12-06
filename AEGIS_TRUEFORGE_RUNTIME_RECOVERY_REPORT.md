# AEGIS — TrueForge Runtime Recovery Report

**Date:** 2026-12-06  
**Scope:** Diagnose, restore, and prove live HTTP/SSE connectivity for the local TrueForge runtime, three MCP servers, and `TrueForgeAdapter` without modifying unrelated functionality or exposing credentials.

---

## 1. Root Cause of Previous Connection Failure

1. **Services were not running:** Initial port inspection showed ports `8790`, `8791`, `8792`, and `8793` were all free (`PORTS_8790_8793: ALL_FREE`).
2. **IPv6-only `localhost` binding on Windows (`::1:8790`):** When launched via `start_all.ps1` (`npx --yes @truefoundry/trueforge`), TrueForge binds to `http://localhost:8790`, which on Windows resolves to IPv6 loopback **`::1:8790`** (`Get-NetTCPConnection -LocalPort 8790` confirmed `LocalAddress: ::1, LocalPort: 8790`). Direct IPv4 requests to `http://127.0.0.1:8790` fail with `WinError 10061` (`ConnectionRefusedError`) / `ConnectTimeout`, whereas `http://localhost:8790` connects cleanly.

---

## 2. Runtime Version & Environment

- **TrueForge Runtime:** `TrueForge v0.188.0 · standalone` (`@truefoundry/trueforge@0.188.0` via `npx` cache)
- **TrueForge TypeScript SDK:** `@truefoundry/trueforge-sdk@0.185.0`
- **Node.js / npm:** `v22.23.5` / `11.14.1`
- **State Store:** `C:\Users\AKHIL\AppData\Local\trueforge\Data\db\db.sqlite`
- **`.env` Required Keys:** `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`, `EVIDENCE_MCP_TOKEN`, `APPROVAL_SIGNING_SECRET`, `AEGIS_OPERATOR_USERNAME`, `AEGIS_OPERATOR_PASSWORD`, `AEGIS_AUTH_DB_PATH` all verified `SET` (values not printed).

---

## 3. Startup Procedure

Documented cold-boot script `start_all.ps1`:
```powershell
powershell -ExecutionPolicy Bypass -File .\start_all.ps1 -TimeoutSeconds 60
```
- Starts the 3 SSE MCP servers via `start_mcp_servers.ps1`:
  - `evidence_mcp_server.py sse 8791` (`http://127.0.0.1:8791/sse`)
  - `apply_fix_server.py sse 8792` (`http://127.0.0.1:8792/sse`)
  - `incident_intel_server.py sse 8793` (`http://127.0.0.1:8793/sse`)
- Launches TrueForge with `OUTBOUND_URL_ALLOWED_HOSTS='["127.0.0.1","localhost"]'` and strips MCP bearer tokens / `APPROVAL_SIGNING_SECRET` from the TrueForge child environment.
- Clean shutdown verified via:
```powershell
powershell -ExecutionPolicy Bypass -File .\start_all.ps1 -Stop
```

---

## 4. Validation Results (Real HTTP & Runtime Responses)

### A. TrueForge Readiness & Health Endpoints (`http://localhost:8790`)
- `GET http://localhost:8790/api/v1/agents` -> **`200 OK`** (`len=3961`) — TrueForge v0.188.0 readiness endpoint.
- (`GET /health` and `GET /api/v1/health` return `404` in TrueForge v0.188.0.)

### B. Agent Registration
- Registered agent returned by `GET /api/v1/agents`:
  - `id`: `01m8jwxb5s1fsgd7pbyp11kfbq`
  - `name`: `incident-orchestrator`
  - `model`: `{'type': 'fixed', 'name': 'alibaba/gpt-oss-120b', 'params': {}}`
  - `mcp_servers`: `['incident-evidence', 'incident-intel', 'incident-actions']`

### C. Model & Provider Status (No Credentials Exposed)
- `GET http://localhost:8790/api/v1/models` -> **`200 OK`** (`len=2116`), **6** models configured across **2** providers:
  - `alibaba`: `alibaba/gpt-oss-120b`, `alibaba/qwen3-8-27b`
  - `google-gemini`: `google-gemini/gemini-3-1-pro-preview`, `google-gemini/gemini-3-6-flash`, `google-gemini/gemini-3-7-flash`, `google-gemini/gemini-3-8-flash`

### D. MCP Server Connectivity & Auth
- `GET http://localhost:8790/api/v1/mcp-servers` -> **`200 OK`** (`len=393`), **3** registered SSE servers:
  - `incident-evidence` -> `http://127.0.0.1:8791/sse`
  - `incident-actions` -> `http://127.0.0.1:8792/sse`
  - `incident-intel` -> `http://127.0.0.1:8793/sse`
- Direct unauthenticated HTTP probes to `/sse` on `127.0.0.1:{8791, 8792, 8793}` all returned **`401 Unauthorized`** (Bearer token enforcement active).

### E. Gateway-to-TrueForge Connectivity
- `TrueForgeAdapter(base_url='http://localhost:8790', actions_mcp_url='http://127.0.0.1:8792/sse')._request('GET', '/api/v1/agents')` -> **`OK`**, returned `count=1` (`incident-orchestrator`).

---

## 5. Exact Commands Executed

1. Diagnostics: `Get-Command trueforge`, `node --version`, `npm --version`, `Get-NetTCPConnection -LocalPort 8790,8791,8792,8793`, `.env` key-name presence check.
2. Cold boot + live HTTP validation + clean stop:
   - `powershell -ExecutionPolicy Bypass -File .\start_all.ps1 -TimeoutSeconds 60`
   - `Get-NetTCPConnection -LocalPort 8790 -State Listen`
   - `python -c "..."` (`httpx` GET probes to `http://localhost:8790` + `127.0.0.1:8791..8793/sse` + `TrueForgeAdapter._request('GET', '/api/v1/agents')`)
   - `powershell -ExecutionPolicy Bypass -File .\start_all.ps1 -Stop`

---

## 6. Remaining Blockers / Notes

1. **IPv4 vs IPv6 `localhost`:** TrueForge v0.188.0 binds to `::1:8790` on Windows, so `TRUEFORGE_URL` must remain `http://localhost:8790` (not `http://127.0.0.1:8790`).
2. **Windows Sandbox Limitation:** TrueForge logs `LocalSandboxProvider supports macOS and Linux only (got win32)` on startup; native TrueForge sandbox remains unavailable on Windows.
3. **Live Turn Execution:** No paid/live LLM turn was executed in this recovery pass; connectivity, agent registration, model catalog, and MCP SSE endpoints are verified live.
4. **Encryption Key in `start_all.ps1`:** `start_all.ps1` sets `PRODUCTION_MODE="1"` for MCP children, while `.env` does not set `AEGIS_DATA_ENCRYPTION_KEY`; writing encrypted ledger records under `PRODUCTION_MODE=1` requires setting `AEGIS_DATA_ENCRYPTION_KEY` (or running in `DEV` mode).
