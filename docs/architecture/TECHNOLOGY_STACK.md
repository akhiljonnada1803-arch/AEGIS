# AEGIS — Technology Stack Audit

All versions below are taken directly from repository manifests (`frontend/package.json`, `requirements.txt`) or the active runtime environment (`python --version`, `pip list`).

---

## 1. Frontend

| Category | Technology | Version (Manifest) | Purpose | Location | Status |
| --- | --- | --- | --- | --- | --- |
| Framework | React + ReactDOM | `^18.3.1` | Component UI & rendering | `frontend/package.json`, `frontend/src/` | **Actively used** |
| Language | TypeScript | `^5.6.3` | Static typing & `tsc` check | `frontend/tsconfig.json`, `frontend/src/` | **Actively used** |
| Build Tool | Vite + `@vitejs/plugin-react` | `^5.4.10` / `^4.3.4` | Dev server & production bundle | `frontend/vite.config.ts`, `frontend/dist/` | **Actively used** |
| State Management | Zustand | `^5.0.0` | Centralized store, API calls, SSE state | `frontend/src/store/useAegisStore.ts` | **Actively used** |
| Styling | Custom CSS + CSS Variables | N/A | AEGIS 2.0 Oxblood & Burgundy tokens (`--aegis-*`) | `frontend/src/index.css` | **Actively used** |
| Icons | `lucide-react` | `^0.460.0` | Sidebar & UI icons | `frontend/src/components/Sidebar.tsx` | **Actively used** |
| 2D Topology | Custom SVG | N/A | Interactive dependency graph with search/filter | `frontend/src/components/Topology2D.tsx` | **Actively used** |
| 3D Topology | `three`, `@react-three/fiber`, `@react-three/drei` | `^0.169.0`, `^8.17.10`, `^9.114.3` | WebGL 3D topology with `Topology2D` fallback | `frontend/src/components/Topology3D.tsx` | **Actively used** |
| Charts | Custom SVG / HTML bars | N/A | Severity distribution & telemetry trend sparklines | `frontend/src/components/OverviewAnalytics.tsx` | **Actively used** (no external chart lib) |
| Routing | State-based (`activeNav: NavSection`) | N/A | In-app view switching via Zustand | `frontend/src/App.tsx`, `frontend/src/config/pageMeta.ts` | **Actively used** (no `react-router`) |
| API & Real-Time | Native `fetch` + `EventSource` | Browser API | REST JSON calls + `/api/events` SSE stream | `frontend/src/store/useAegisStore.ts` | **Actively used** |
| Testing | Vitest + Testing Library + jsdom | `^2.1.4`, `^16.0.1`, `^25.0.1` | Component & accessibility unit tests | `frontend/src/test/dashboard.test.tsx` | **Actively used** |

---

## 2. Backend

| Category | Technology | Version | Purpose | Location | Status |
| --- | --- | --- | --- | --- | --- |
| Language | Python | `3.14.6` (runtime) | Backend, orchestrator, MCP servers, security | Repository-wide | **Actively used** |
| Web Framework | FastAPI | `0.139.0` | Canonical REST + SSE gateway & static SPA host | `gateway/app.py` | **Actively used** |
| ASGI Server | Uvicorn + Starlette + AnyIO | `0.51.0` / `1.6.0` / `4.14.1` | HTTP serving & async event loop | `gateway/app.py`, `apply_fix_server.py` | **Actively used** |
| Validation | Pydantic | `2.13.4` | Request body models (`TriggerRequest`, `ApprovalDecisionRequest`) | `gateway/app.py` | **Actively used** |
| Real-Time | `sse-starlette` | `3.7.0` | `EventSourceResponse` for `/api/events` | `gateway/app.py`, `gateway/event_bus.py` | **Actively used** |
| Middleware | `CORSMiddleware` | Starlette built-in | Loopback dev/prod origins (`5173`, `8088`) | `gateway/app.py` | **Actively used** |
| HTTP Client | `httpx` / `urllib.request` | `0.28.1` / stdlib | MCP SSE / TrueForge health probes | `requirements.txt`, `gateway/app.py` | **Actively used** |
| Concurrency | `threading`, `concurrent.futures` | Python stdlib | Background orchestrator threads, `ThreadPoolExecutor`, `threading.Event` approval gates | `gateway/app.py`, `agents/investigation_coordinator.py` | **Actively used** |
| Legacy Server | `http.server.HTTPServer` | Python stdlib | Legacy dashboard server (`web/server.py`); helper functions still imported by `gateway/app.py` | `web/server.py` | **Partially used (helpers only); server superseded** |

---

## 3. Database and Storage

| Technology | Version | Purpose | Location | Status |
| --- | --- | --- | --- | --- |
| SQLite 3 (WAL mode) | Python stdlib `sqlite3` | Atomic single-use approval replay store (`consumed_approvals.db`) | `storage/approval_store.py` | **Actively used** |
| SQLite 3 (WAL mode) | Python stdlib `sqlite3` | Cross-process budget reservation & spend ledger | `storage/budget_store.py` | **Implemented & tested; optional in `CostTracker`/`BudgetController`** |
| JSONL Files | Flat files | `applied_fixes.jsonl` (remediation ledger) & `validations.jsonl` (sandbox records) | `apply_fix_server.py`, `agents/sandbox_runner.py`, `storage/encrypted_records.py` | **Actively used** |
| JSON File | Flat file | `memory/memory.json` (historical incident recall) | `memory/memory_store.py` | **Actively used** |
| Scenario Datasets | JSON / CSV / Log / MD | `data/incidents/<scenario>/{alert.json, app.log, metrics.csv, deploys.json}` | `data/incidents/` | **Actively used** |

---

## 4. AI and Agentic Systems

| Technology | Version | Purpose | Location | Status |
| --- | --- | --- | --- | --- |
| Deterministic Python State Machine | N/A | Primary incident pipeline (`IncidentOrchestrator`, `EvidenceFusion`, `RemediationPlanner`, `SandboxRunner`, `Verifier`) | `agents/*.py`, `state.py` | **Actively used** |
| MCP SDK (`mcp`) | `2.3.0` | Tool server & client (`incident-evidence`, `incident-actions`, `incident-intel`) | `apply_fix_server.py`, `mcp_client/` | **Actively used** |
| TrueForge Runtime (Node) | External (`:8790`) | Optional external agent runtime for LLM-driven MCP runs (`agent_manifest.json` targets `google-gemini/gemini-3-1-flash-lite`) | `config/trueforge/agent_manifest.json`, `agents/approval_bridge.py`, `start_all.ps1` | **Partially integrated / optional** (gateway orchestrator runs deterministically without requiring TrueForge) |
| `ModelRouter` & `CostTracker` | Internal Python | Deterministic-first routing (`deterministic/python` -> `gemini-3-1-flash-lite` -> `gemini-2.5-pro` -> human escalation) | `cost_intelligence/model_router.py`, `cost_intelligence/cost_tracker.py` | **Implemented & tested; gateway records deterministic tool calls** |
| `google-genai`, `openai` | `2.33.0`, `3.7.0` (installed) | Installed in Python environment | `pip list` | **Not directly imported by `gateway/` or `agents/orchestrator.py`** |
| Token-Overlap Memory Recall | Internal Python | Jaccard + containment similarity (`>= 0.45`) over `memory.json` | `memory/memory_store.py` | **Actively used** (lightweight lexical recall, not vector RAG) |

---

## 5. Security & Infrastructure

| Technology | Version | Purpose | Location | Status |
| --- | --- | --- | --- | --- |
| `cryptography` (AES-256-GCM) | `49.0.0` | Envelope encryption (KEK/DEK) for JSONL records & audit chains | `security/encryption_manager.py`, `security/key_manager.py` | **Actively used when `AEGIS_ENCRYPT_AT_REST=1`** |
| HMAC-SHA256 | Python stdlib `hmac`, `hashlib` | Approval token signing/verification & Bearer auth | `state.py`, `apply_fix_server.py` | **Actively used** |
| PowerShell Scripts | Windows PS | Cold-boot MCP + TrueForge launcher (`start_all.ps1`, `start_mcp_servers.ps1`, `start_mcp.sh`) | Root directory | **Actively used for local orchestration** |
| Docker / CI/CD | — | Containerization & automated CI pipelines | Repository root | **Not implemented** (no `Dockerfile`, `docker-compose.yml`, or `.github/workflows/`) |

---

## 6. Evidence and Confidence

- **Directly verified from source code / manifests:** All versions from `frontend/package.json`, `requirements.txt`, `python --version`, and `pip list`. Absence of `Dockerfile`, `docker-compose.yml`, and `react-router` verified from repository file listing.
- **Verified through tests:** Python `unittest` suite (`157/157`) and Vitest (`10/10`).
