# AEGIS — API Reference

Canonical backend: **FastAPI Gateway** (`gateway/app.py`, default port `8088`).
No API version prefix is used (`/api/*`); legacy compatibility routes from `web/server.py` are mounted directly on the FastAPI app.

---

## 1. Core Operations & Telemetry Endpoints (`gateway/app.py`)

| Method | Path | Purpose | Request Params / Body | Response Structure | Auth | Errors |
| --- | --- | --- | --- | --- | --- | --- |
| `GET` | `/api/health` | Gateway & dependency health | None | `{gateway, execution_mode, dependencies: {orchestrator, evidence_mcp, metrics_mcp, actions_mcp, intel_mcp, trueforge, memorystore}, timestamp}` | None | `500` on unexpected error |
| `GET` | `/api/topology` | Service dependency graph + incident status overlay | None | `{nodes: TopologyNode[], edges: TopologyEdge[], updated_at}` | None | `500` on unexpected error |
| `GET` | `/api/incidents` | List active sessions + standby disk scenarios | None | `{items: IncidentSummary[], updated_at}` | None | `500` on unexpected error |
| `GET` | `/api/incidents/{incident_id}` | Full incident details, evidence, hypotheses, proposal, execution, verification, logs | Path: `incident_id` | `IncidentDetail` JSON | None | `404` if not found in sessions or `data/incidents/*` |
| `POST` | `/api/incidents/trigger` | Trigger scenario orchestrator in background thread | Body: `TriggerRequest {scenario: str = "bad_deploy"}` | `IncidentDetail` JSON (paused at approval or terminal state) | None | `404` if scenario `alert.json` missing |
| `GET` | `/api/approvals` | List all approval records in current gateway session | None | `{items: ApprovalRecord[], execution_mode: "simulated", updated_at}` | None | — |
| `POST` | `/api/approvals/{approval_id}/decision` | Approve or reject a pending proposal | Path: `approval_id`; Header: `X-Operator-Id`; Body: `ApprovalDecisionRequest {decision, reason, approver}` | `{approval, incident}` | Requires non-empty `X-Operator-Id` or `req.approver` | `400` invalid decision; `401` missing operator; `404` unknown approval; `409` already decided / stale state / proposal mismatch |
| `GET` | `/api/memory` | Historical incident memory episodes | None | `{episodes: MemoryEpisode[], count, source: "memorystore"}` | None | — |
| `GET` | `/api/ledger` | Simulated remediation execution ledger (`applied_fixes.jsonl`) | None | `{records: dict[], count, execution_mode: "simulated"}` | None | — |
| `GET` | `/api/cost/summary` | Aggregate LLM/tool cost & token summary | None | `CostSummaryResponse` JSON | None | — |
| `GET` | `/api/cost/incidents/{incident_id}` | Per-incident cost breakdown | Path: `incident_id` | Incident cost summary JSON | None | — |
| `GET` | `/api/security/status` | Encryption, key separation, privacy gateway, transport & validation flags | None | `SecurityStatusResponse` JSON | None | — |

---

## 2. Real-Time Streaming (SSE)

| Method | Path | Purpose | Headers | Event Categories |
| --- | --- | --- | --- | --- |
| `GET` | `/api/events` | Server-Sent Events stream with replay & 5s heartbeat | Optional `Last-Event-ID` | `system.health`, `incident.created`, `incident.updated`, `evidence.collected`, `analysis.completed`, `remediation.proposed`, `approval.requested`, `approval.updated`, `remediation.started`, `remediation.completed`, `verification.completed`, `verification.failed`, `snapshot.required` |

- **WebSocket endpoints:** None implemented.

---

## 3. Legacy Compatibility Routes (`gateway/app.py` lines 717–753)

Mounted on FastAPI for backward compatibility with `web/index.html` / `web/dashboard.html`:

- `GET /api/status` -> delegates to `ctrl.get_health()`
- `GET /api/scenarios` -> delegates to `ctrl.list_incidents()`
- `GET /api/scenario?id=...` -> delegates to `ctrl.get_incident_detail(id)` or `ctrl.list_incidents()`
- `POST /api/action` -> dispatches `type` (`trigger_incident`, `approve`, `reject`) using `X-Operator-Id` or `payload.approver` (`401` if missing, `409` if no pending approval).

---

## 4. Frontend & Static Serving Routes (`gateway/app.py` lines 792–828)

- `GET /assets/*` — Static mount of `frontend/dist/assets/`
- `GET /` — Serves `web/index.html` (marketing landing page)
- `GET /command-center` — Serves `frontend/dist/index.html` (React SPA)
- `GET /dashboard` and `GET /dashboard.html` — Serves `frontend/dist/index.html` (React SPA)
- `GET /{full_path:path}` — Serves whitelisted `web/` static files (`hero.html`, `syntra.html`, `anime.umd.js`, `Hero.css`) or falls back to `frontend/dist/index.html` for SPA client paths; returns `404` for unknown `/api/*` paths.

---

## 5. Legacy / Superseded Server (`web/server.py`)

`web/server.py` (`IncidentDashboardHandler` on stdlib `HTTPServer`) implements `/api/status`, `/api/scenarios`, `/api/scenario`, `/api/ledger`, `/api/memory`, and `/api/action` (`select_scenario`, `trigger_incident`, `approve`, `reject`, `set_step`, `reset`). It is **superseded** by `gateway/app.py` as the canonical server, though `gateway/app.py` still imports helper functions (`get_applied_fixes`, `get_memory_data`, `get_scenario_logs`, `get_scenario_telemetry`) from `web/server.py`.

---

## 6. Evidence and Confidence

- **Directly verified from source code:** Every route, HTTP method, Pydantic schema, header, status code, and compatibility route was read directly from `gateway/app.py` (lines 657–829) and `web/server.py` (lines 435–515).
- **Verified through tests:** `tests/test_gateway_api.py`, `tests/test_frontend_gateway_integration.py`, `tests/test_v2_architecture.py`.


## Authentication Contract (Current Gateway)

- `POST /api/auth/login`: JSON `{username, password}`; returns authenticated operator metadata and sets HttpOnly session + readable CSRF cookies.
- `GET /api/auth/me`: returns the server-verified operator session.
- `POST /api/auth/logout`: requires the session cookie and `X-CSRF-Token`; revokes the server-side session.
- `GET /api/health/live`: public minimal liveness probe.
- `GET /api/health` and all other operational `/api/*` routes: require a valid operator session.
- State-changing routes (incident trigger, approval decision, legacy action, logout): also require `X-CSRF-Token` matching the `aegis_csrf` cookie and a trusted request origin.
- Approval identity is derived exclusively from the authenticated session. Legacy `X-Operator-Id` and request-body `approver` values are not authentication credentials. `approval_id` is required explicitly for decisions.

---

## Execution Modes & TrueForge Human Approval Bridge

- `AEGIS_EXECUTION_MODE` (`stdio` default | `trueforge`) selects the orchestration path in `GatewayController.trigger_scenario` (`gateway/app.py`):
  - `stdio`: Runs `IncidentOrchestrator` (`agents/orchestrator.py`) against local stdio MCP servers.
  - `trueforge`: Runs `TrueForgeAdapter` (`gateway/services/trueforge_adapter.py`) against the TrueForge runtime (`TRUEFORGE_URL`, default `http://127.0.0.1:8790`) and agent `incident-orchestrator`.
- **Approval Bridge (`trueforge` mode):**
  - TrueForge pauses at `apply_fix` (`state.required_actions` with `type == "tool.approval_required"`). Gateway maps the pending tool call into a `PendingApproval` record (`execution_mode="trueforge"`).
  - Operator decisions via `POST /api/approvals/{approval_id}/decision` require an authenticated session, `X-CSRF-Token`, and trusted origin:
    - `reject`: Submits `user.tool_approval` (`allow=False`) to TrueForge and marks the incident `escalated`.
    - `approve`: Mints a single-use HMAC-SHA256 `approval_token` bound to `(approval_id, proposal_id, incident_id, action, target, change_id, approver)` (`state.issue_approval_token`), executes `apply_fix` directly against Actions MCP (`ACTIONS_MCP_SSE_URL`, default `http://127.0.0.1:8792/sse`) with `ENFORCE_VALIDATION=1` and `ENFORCE_APPROVAL=1`, closes the paused TrueForge tool call (`allow=False` with explanation — **this is a deliberate workaround, not native continuation of the original paused tool call**, because `UserToolApprovalInputEvent` cannot inject `approval_token` into MCP tool arguments), and runs a TrueForge follow-up turn (`verify_fix` via Intel MCP `:8793`).

---

## Observability, Timeline, Audit & Reconciliation Endpoints

### `GET /api/metrics`
- **Purpose:** Returns bounded-label operational counters and latency summaries (`count`, `total_ms`, `min_ms`, `max_ms`, `avg_ms`). Counters are **process-local** (`"scope": "process_local"`) and reset on Gateway restart (persisted table counts are queried separately via SQLite).
- **Auth / CSRF:** Requires authenticated operator session (`require_operator`). No CSRF token required (`GET`).
- **Errors:** `401 Unauthorized` if unauthenticated or session expired.
- **Example Request:** `GET /api/metrics`
- **Example Response (`200 OK`):**
```json
{
  "scope": "process_local",
  "counters": {
    "mcp_requests_total": {"actions-mcp,success": 1},
    "reconciliations_total": {"failure": 1},
    "db_health_degradations_total": {}
  },
  "latencies_ms": {
    "trueforge_turn": {"count": 1, "total_ms": 142.5, "min_ms": 142.5, "max_ms": 142.5, "avg_ms": 142.5}
  },
  "timestamp": "2026-11-29T09:00:00+00:00"
}
```

### `GET /api/audit/verify`
- **Purpose:** Verifies the cryptographic SHA-256 hash chain in SQLite `audit_chain` (`schema_migrations` v4).
- **Auth / CSRF:** Requires authenticated operator session (`require_operator`). No CSRF token required (`GET`).
- **Errors:** `401 Unauthorized` if unauthenticated.
- **Example Request:** `GET /api/audit/verify`
- **Example Response (`200 OK`):**
```json
{
  "valid": true,
  "count": 4,
  "head_hash": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
}
```
*(If tampering is detected, returns `{"valid": false, "error": "..."}`.)*

### `GET /api/incidents/{incident_id}/timeline`
- **Purpose:** Retrieves the durable, sanitized SQLite `incident_timeline` (`schema_migrations` v3) in chronological `seq` order across Gateway restarts.
- **Auth / CSRF:** Requires authenticated operator session (`require_operator`). No CSRF token required (`GET`).
- **Path Parameters:** `incident_id` (e.g., `IR-001`).
- **Errors:** `401 Unauthorized` if unauthenticated; `404 Not Found` if `incident_id` is unknown.
- **Example Request:** `GET /api/incidents/IR-001/timeline`
- **Example Response (`200 OK`):**
```json
{
  "incident_id": "IR-001",
  "count": 2,
  "items": [
    {
      "seq": 1,
      "event_id": "IR-001:incident.created:a1b2c3d4e5f6",
      "incident_id": "IR-001",
      "event_type": "incident.created",
      "timestamp": "2026-11-29T09:00:00+00:00",
      "request_id": "req-synthetic-001",
      "approval_id": null,
      "proposal_id": null,
      "operation_id": null,
      "outcome": "created",
      "details": {"scenario": "db_conn_leak"}
    }
  ]
}
```

### `POST /api/incidents/{incident_id}/reconcile`
- **Purpose:** Runs verification-only reconciliation for an escalated or interrupted remediation using `applied_fixes.jsonl` / `consumed_approvals.db` and `verify_fix`. **Reconciliation never automatically executes `apply_fix`.** Retrying on an already-resolved incident (`CLOSED` with `reconciliation_required=false`) returns `idempotent_replay: true` without duplicating metrics or audit records.
- **Auth / CSRF:** Requires authenticated operator session, matching `X-CSRF-Token` header/cookie, and trusted `Origin` (`require_operator_csrf`).
- **Path Parameters:** `incident_id` (e.g., `IR-001`). Request body: none.
- **Errors:** `401 Unauthorized` (no session), `403 Forbidden` (missing/invalid CSRF or untrusted origin), `404 Not Found` (unknown `incident_id`).
- **Example Request:** `POST /api/incidents/IR-001/reconcile` with `X-CSRF-Token: <csrf>`
- **Example Response (`200 OK`):**
```json
{
  "incident": {"id": "IR-001", "status": "resolved"},
  "reconciliation": {
    "outcome": "VERIFIED_RECOVERED",
    "operator": "operator",
    "operation_id": "op-synthetic-001",
    "reconciled_at": "2026-11-29T09:01:00+00:00"
  },
  "history": []
}
```

---

## Frontend Follow-Up Register (For Rohit)

| Endpoint | Purpose | Expected Frontend Integration Responsibility |
|---|---|---|
| `GET /api/metrics` | Process-local operational counters & latencies | Poll/display MCP failure, Gemini 429, and turn latency indicators in `HealthScreen` / `OverviewAnalytics` (noting `scope: "process_local"`). |
| `GET /api/audit/verify` | SQLite `audit_chain` integrity check | Surface tamper-evident audit chain status badge and manual verify trigger in `SettingsScreen` / `HealthScreen`. |
| `GET /api/incidents/{incident_id}/timeline` | Durable SQLite incident lifecycle timeline | Hydrate `EventStream` / `IncidentPanel` from durable backend timeline on page load or SSE `snapshot.required` instead of relying only on in-memory SSE history. |
| `POST /api/incidents/{incident_id}/reconcile` | Verification-only recovery action | Add an authenticated operator "Reconcile" button (with `X-CSRF-Token`) on escalated/unverified incidents in `IncidentPanel` / `HistoryScreen`. |
