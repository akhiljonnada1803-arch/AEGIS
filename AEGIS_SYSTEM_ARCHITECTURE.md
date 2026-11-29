# AEGIS — System Architecture

## 1. Architectural Style

AEGIS is a **local-first, modular monolith** centered on a single **FastAPI + Uvicorn gateway** (`gateway/app.py`) that serves both the compiled React SPA (`frontend/dist/`) and the `/api/*` REST + SSE endpoints on port `8088`, while spawning in-process **thread-based deterministic orchestrator workers** (`IncidentOrchestrator` in `agents/orchestrator.py`) and optionally communicating with local **MCP (Model Context Protocol) servers** over `stdio` or loopback `SSE` (`8791`, `8792`, `8793`) and an external **TrueForge** agent runtime (`8790`) when present.

All remediation actions are **strictly simulated** (`apply_fix_server.py` appends to `applied_fixes.jsonl` with `"mode": "SIMULATION"` — no production infrastructure is mutated).

---

## 2. High-Level Component Architecture

```mermaid
flowchart TB
  subgraph Presentation["Presentation Layer (Browser)"]
    Landing["web/index.html\n(Landing / Entry at GET /)"]
    SPA["React 18 + Zustand SPA\n(frontend/src/App.tsx, /dashboard.html, /command-center)"]
    Viz2D["Topology2D (Custom SVG)"]
    Viz3D["Topology3D (Three.js / R3F + WebGL Fallback)"]
    SPA --> Viz2D
    SPA --> Viz3D
  end

  subgraph API["API Layer (gateway/app.py :8088)"]
    FastAPI["FastAPI 0.139.0 + CORSMiddleware"]
    Ctrl["GatewayController\n(threading.Lock, in-memory sessions & gates)"]
    Bus["EventBus (gateway/event_bus.py)\nMonotonic SSE, 500-event ring buffer"]
    Topo["TopologyProvider\n(gateway/services/topology_provider.py)"]
    Health["DependencyHealthService\n(gateway/services/health_service.py)"]
    FastAPI --> Ctrl
    Ctrl --> Bus
    Ctrl --> Topo
    Ctrl --> Health
  end

  subgraph Intelligence["Intelligence & Agent Layer (agents/)"]
    Orch["IncidentOrchestrator\n(agents/orchestrator.py)"]
    Coord["InvestigationCoordinator\n(ThreadPoolExecutor: Log, Metrics, Deploy)"]
    Fusion["EvidenceFusion\n(agents/evidence_fusion.py)"]
    Planner["RemediationPlanner\n(agents/remediation_planner.py)"]
    Sandbox["SandboxRunner\n(agents/sandbox_runner.py)"]
    Verifier["Verifier\n(agents/verifier.py)"]
    Cost["CostTracker & ModelRouter\n(cost_intelligence/)"]
    Orch --> Coord
    Orch --> Fusion
    Orch --> Planner
    Orch --> Sandbox
    Orch --> Verifier
    Orch --> Cost
  end

  subgraph Security["Security & Approval Layer"]
    Gate["Human Approval Gate\n(threading.Event pause in GatewayController)"]
    Token["HMAC-SHA256 Token Engine\n(state.py: issue_approval_token / verify_approval_token)"]
    Bridge["TrueForge Approval Bridge\n(agents/approval_bridge.py)"]
    Priv["PrivacyGateway & EvidenceSanitizer\n(security/privacy_gateway.py)"]
    Enc["EncryptionManager & KeyManager\n(AES-256-GCM, security/)"]
    Transport["TransportPolicy\n(security/transport_policy.py)"]
  end

  subgraph Execution["Execution Layer (Simulated)"]
    MCPClient["MCPClientManager\n(mcp_client/client.py)"]
    Exec["RemediationExecutor\n(agents/remediation_executor.py)"]
    Actions["apply_fix_server.py\n(MCP incident-actions :8792, SIMULATED)"]
    Exec --> MCPClient
    Exec --> Actions
    MCPClient -->|"stdio / SSE"| Actions
  end

  subgraph Persistence["Persistence Layer"]
    ApprDB[("consumed_approvals.db\n(SQLite WAL)")]
    BudgetDB[("SQLiteBudgetStore\n(SQLite WAL)")]
    FixesLog[("applied_fixes.jsonl\n(Optional AES-256-GCM)")]
    ValLog[("validations.jsonl\n(Optional AES-256-GCM)")]
    MemJSON[("memory/memory.json\n(MemoryStore)")]
    IncData[("data/incidents/*\n(Scenario datasets & report.md)")]
  end

  subgraph External["External / Sibling Local Services"]
    EvMCP["evidence_mcp_server.py (:8791)"]
    IntelMCP["intel_mcp (:8793)"]
    TrueForge["TrueForge Runtime (:8790, optional)"]
  end

  SPA -->|"REST JSON (/api/*)"| FastAPI
  Bus -->|"SSE (/api/events, Last-Event-ID)"| SPA
  Ctrl -->|"Spawns daemon thread"| Orch
  Ctrl <-->|"approval_cb + threading.Event"| Gate
  Orch -->|"Reads scenario datasets"| IncData
  Orch -->|"Saves resolution"| MemJSON
  Sandbox -->|"Appends validation"| ValLog
  Actions -->|"Atomic single-use check"| ApprDB
  Actions -->|"Appends simulated fix"| FixesLog
  Cost -.->|"Optional SQLite mode"| BudgetDB
  MCPClient -.->|"stdio / SSE"| EvMCP
  MCPClient -.->|"stdio / SSE"| IntelMCP
  Health -->|"TCP probe 8791/8792/8793 + HTTP 8790"| External
  Bridge -.->|"HTTP GET turn events :8790"| TrueForge
```

---

## 3. Component Responsibilities & Boundaries

| Layer | Component | Responsibility & Boundary | Source |
| --- | --- | --- | --- |
| **Presentation** | React SPA | Interactive Command Center, Investigation, Approval Queue (with accessible confirmation modal), 2D/3D Topology, SSE Event Stream | `frontend/src/App.tsx`, `frontend/src/store/useAegisStore.ts` |
| **Presentation** | Marketing Landing | Static/bundled HTML entry page at `GET /` with Oxblood palette | `web/index.html` |
| **API** | `GatewayController` | Owns in-memory `sessions`, `approvals`, `_approval_gates`, routes `AEGIS_EXECUTION_MODE` (`stdio` default via `IncidentOrchestrator` or `trueforge` via `TrueForgeAdapter`), enforces HTTP `409` on duplicate/stale approval decisions | `gateway/app.py` |
| **API** | `TrueForgeAdapter` | Connects Gateway to TrueForge (`:8790`) REST sessions/turns, extracts `tool.approval_required` proposals, executes HMAC-signed `apply_fix` via Actions MCP (`:8792/sse`) on operator approval, and runs `verify_fix` follow-up turns | `gateway/services/trueforge_adapter.py` |
| **API** | `EventBus` | Thread-safe monotonic SSE publisher (500-event `deque`), `Last-Event-ID` replay, `snapshot.required` gap signal | `gateway/event_bus.py` |
| **API** | `TopologyProvider` | Maps static 14-node/16-edge service graph + live `sessions` + TCP `8791` check into node statuses (`healthy`, `degraded`, `critical`, `unknown`) | `gateway/services/topology_provider.py` |
| **API** | `DependencyHealthService` | Checks TCP `8791`, `8792`, `8793`, HTTP `8790`, `MemoryStore` path, and security env status | `gateway/services/health_service.py` |
| **Agents** | `IncidentOrchestrator` | Deterministic finite-state machine (`IncidentStatus`) from `ALERT_RECEIVED` through `CLOSED` or `ESCALATED` | `agents/orchestrator.py`, `state.py` |
| **Agents** | `InvestigationCoordinator` | Concurrent `ThreadPoolExecutor` executing `log_analyst`, `metrics_analyst`, `deploy_analyst` with per-agent timeouts | `agents/investigation_coordinator.py` |
| **Agents** | `EvidenceFusion` | Rule- and template-based hypothesis ranking (`KNOWN_HYPOTHESIS_TEMPLATES`), onset window causality (`ONSET_WINDOW_SECONDS = 300`), sufficiency gating | `agents/evidence_fusion.py` |
| **Security** | `state.py` + `apply_fix_server.py` | HMAC-SHA256 `issue_approval_token` / `verify_approval_token`, target/action allowlists, `ENFORCE_VALIDATION=1` SHA-256 binding | `state.py`, `apply_fix_server.py` |
| **Security** | `security/*` | AES-256-GCM envelope encryption (`KeyManager` + `EncryptionManager`), `PrivacyGateway`, `AuditChain`, `TransportPolicy` | `security/*.py` |
| **Persistence** | `SQLiteApprovalStore` | Cross-process atomic single-use `approval_id` / `proposal_id` consumption (`BEGIN IMMEDIATE` + `UNIQUE` constraint) | `storage/approval_store.py` |
| **Legacy** | `web/server.py` | Legacy stdlib `HTTPServer` (`BackendSessionManager`); **not** the production server, though `gateway/app.py` imports its helper functions (`get_applied_fixes`, `get_memory_data`, `get_scenario_logs`, `get_scenario_telemetry`) | `web/server.py` |

---

## 4. Evidence and Confidence

- **Directly verified from source code:** All component names, ports (`8088`, `8790`, `8791`, `8792`, `8793`), class names, and boundaries were inspected directly in `gateway/`, `agents/`, `security/`, `storage/`, `frontend/src/`, and `apply_fix_server.py`.
- **Verified through tests:** `tests/test_gateway_api.py`, `tests/test_frontend_gateway_integration.py`, `tests/test_approval_bridge.py`, `tests/test_trueforge_bridge.py`, `tests/security_tests/*`, and `frontend/src/test/dashboard.test.tsx`.
- **Inferred from implementation:** `intel_mcp` (port `8793`) and TrueForge (`8790`) are optional external/sibling processes probed by `DependencyHealthService` rather than required in-process dependencies of `IncidentOrchestrator`.
