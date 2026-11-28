# AEGIS — Architecture Quality Assessment & Gap Analysis

## 1. Architecture Quality Assessment

| Dimension | Assessment |
| --- | --- |
| **Separation of Concerns** | **Good in core/gateway, mixed at edges.** `TopologyProvider`, `DependencyHealthService`, and `EventBus` are cleanly separated from `gateway/app.py`, and frontend screens are now extracted from `App.tsx`. However, `gateway/app.py` still imports helper functions from legacy `web/server.py`. |
| **Modularity** | **Appropriate for product scale.** A modular monolith with in-process `IncidentOrchestrator` threads + optional local MCP servers fits a local-first SRE demo/workbench well; microservices would add unnecessary operational overhead here. |
| **Scalability** | **Single-process bound.** `GatewayController` stores `sessions`, `approvals`, and `_approval_gates` in process memory (`threading.Lock`). Cannot scale horizontally across multiple Uvicorn workers (`--workers > 1`) without externalizing session/gate state. |
| **Reliability & Fault Tolerance** | **Strong in investigation & security.** `InvestigationCoordinator` isolates analyst failures/timeouts; `EventBus` handles SSE disconnects and `Last-Event-ID` gaps (`snapshot.required`); `apply_fix_server.py` and `KeyManager` fail closed. |
| **Observability** | **Moderate.** Structured SSE events (`EventBus`), `CostTracker` token/tool counters, and `/api/security/status` exist, but there are no Prometheus metrics, OpenTelemetry traces, or centralized structured JSON logging across all modules. |
| **Security** | **Strong at execution gate, weak at gateway ingress.** HMAC-SHA256 tokens, SHA-256 validation binding, SQLite replay protection, and AES-256-GCM at rest are solid; however, FastAPI `/api/*` routes lack real operator authentication (trusting `X-Operator-Id` string). |
| **Testability** | **High.** 157 Python `unittest` tests + 10 Vitest frontend tests + TypeScript strict check provide strong regression coverage. |

---

## 2. Current Architecture vs. Recommended Future Architecture

### Current Architecture (Actual Today)
- Single-process FastAPI gateway (`:8088`) serving `web/index.html` + React SPA (`frontend/dist/`).
- In-memory `GatewayController` sessions/approvals/gates + `threading.Event` pause/resume.
- Deterministic Python orchestrator (`IncidentOrchestrator`) with simulated remediation (`apply_fix_server.py` -> `applied_fixes.jsonl`).
- Optional local MCP servers (`8791`, `8792`, `8793`) and optional TrueForge (`8790`).
- Helper imports from legacy `web/server.py`.

### Recommended Evolution Roadmap

| # | Current Limitation | Proposed Improvement | Technical Justification | Complexity | Priority | Code Relay 5.0 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `gateway/app.py` imports `get_applied_fixes`, `get_memory_data`, `get_scenario_logs`, `get_scenario_telemetry` from legacy `web/server.py` | Move those 4 data-access helpers into `gateway/services/` or `storage/` and retire `web/server.py` | Eliminates coupling to the superseded `HTTPServer` module | Low | **P1** | Can be deferred (cleanups) |
| 2 | `/api/incidents/trigger` and `/api/approvals/*/decision` trust unverified `X-Operator-Id` header | Add signed operator session/API token or RBAC middleware on mutating `/api/*` endpoints | Prevents unauthenticated local callers from triggering or approving incidents | Medium | **P1** | Defer unless multi-user |
| 3 | `GatewayController` sessions & pending approvals are purely in-memory (lost on restart) | Persist incident session snapshots & pending approvals to SQLite | Enables crash recovery and multi-worker Uvicorn | Medium | **P2** | Defer |
| 4 | `apply_fix_server.py` linearly scans `validations.jsonl` & `applied_fixes.jsonl` | Index validation/execution records in SQLite alongside `consumed_approvals.db` | Prevents O(N) file scan latency as history grows | Medium | **P2** | Defer |
| 5 | Frontend Vite bundle (`1,095 kB`) triggers chunk-size warning (Three.js/R3F bundled eagerly) | Lazy-load `Topology3D` via `React.lazy()` + `Suspense` | Cuts initial JS payload significantly on 2D-only views | Low | **P2** | Defer |
| 6 | `AuditChain` (`security/audit_integrity.py`) is tested in isolation but not wired into `GatewayController` | Emit gateway approval/execution events into a persisted `AuditChain` | Provides end-to-end tamper-evident operator audit trail | Low | **P3** | Defer |
| 7 | No `Dockerfile` or CI workflow (`.github/workflows/`) | Add reproducible container build + GitHub Actions CI for `tsc`, `vitest`, and `unittest` | Standardizes deployment and automated PR checks | Low | **P3** | Defer |

---

## 3. Repository Architecture Map

| Directory / File | Purpose & Responsibilities | Entry Points / Key Files |
| --- | --- | --- |
| `gateway/` | Canonical FastAPI HTTP + SSE server, topology & health services | `gateway/app.py` (`create_app`, `GatewayController`), `gateway/event_bus.py`, `gateway/services/` |
| `frontend/src/` | React 18 + TypeScript + Zustand Command Center SPA | `main.tsx`, `App.tsx`, `config/pageMeta.ts`, `store/useAegisStore.ts`, `components/*` |
| `agents/` | Deterministic incident pipeline & TrueForge approval bridge | `orchestrator.py`, `investigation_coordinator.py`, `evidence_fusion.py`, `sandbox_runner.py`, `remediation_executor.py`, `approval_bridge.py` |
| `security/` | AES-256-GCM encryption, KEK/DEK key management, privacy gateway, audit chain, transport policy | `key_manager.py`, `encryption_manager.py`, `privacy_gateway.py`, `audit_integrity.py`, `transport_policy.py` |
| `storage/` | SQLite WAL atomic stores (`consumed_approvals.db`, `budget_store.py`) & encrypted JSONL helpers | `approval_store.py`, `budget_store.py`, `encrypted_records.py` |
| `cost_intelligence/` | Deterministic-first `ModelRouter`, `CostTracker`, `BudgetController`, pricing registry | `model_router.py`, `cost_tracker.py`, `budget_controller.py` |
| `mcp_client/` | MCP tool discovery & invocation client (`stdio` / `SSE`) | `client.py`, `connection.py`, `tool_registry.py` |
| `memory/` | Lexical similarity incident recall (`memory.json`) | `memory_store.py` |
| `data/incidents/` | Scenario datasets (`alert.json`, `app.log`, `metrics.csv`, `deploys.json`) | `apache/`, `ssh/`, `bad_deploy/`, `db_conn_leak/`, etc. |
| `web/` | Marketing landing page (`web/index.html`) + **legacy** `web/server.py` | `web/index.html` (active at `/`), `web/server.py` (superseded server) |
| `tests/` | Python `unittest` suite (gateway, security, cost, validation, integration) | `tests/test_*.py`, `tests/security_tests/`, `tests/cost_tests/` |
| Root scripts/files | `state.py` (state machine + HMAC tokens), `apply_fix_server.py` (simulated MCP fix server), `start_all.ps1` | `state.py`, `apply_fix_server.py`, `start_all.ps1` |

---

## 4. Evidence and Confidence

- **Directly verified from source code:** All file locations, imports (`gateway/app.py` importing `web/server.py`), in-memory `GatewayController` structures, and missing `Dockerfile`/CI configs were verified directly from the repository.
- **Verified through tests:** `157/157` Python tests and `10/10` Vitest tests passed prior to this read-only audit; no source code was modified during this audit.
