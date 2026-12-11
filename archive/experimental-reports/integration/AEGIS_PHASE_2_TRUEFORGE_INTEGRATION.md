# AEGIS — Phase 2: TrueForge Integration & Live Agent Execution Audit

**Branch:** `feat/trueforge-approval-bridge`  
**Base Commit (`HEAD`):** `0976cf5` (`feat: harden AEGIS approval, persistence, and recovery`)  
**Verdict:** **PASS WITH LIMITATIONS** *(Live TrueForge + MCP + Gateway integration & offline E2E verified; live LLM-backed E2E completion BLOCKED upstream by Gemini `503` high-demand / `429` Free-Tier quota exhaustion / `HeadersTimeoutError`)*

---

## 1. Executive Summary

Phase 2 exercised the real TrueForge runtime (`v0.187.0`), all three Bearer-authenticated MCP servers (`evidence_mcp_server.py` `:8791`, `apply_fix_server.py` `:8792`, `incident_intel_server.py` `:8793`), the registered `incident-orchestrator` TrueForge agent (`01m8jwxb5s1fsgd7pbyp11kfbq`), and the FastAPI Gateway + React frontend.

- **Verified Live:** TrueForge runtime discovery (`localhost:8790`, IPv6 `::1`), `google-gemini` provider registration (with 4 models), authenticated discovery of all 9 tools across all 3 MCP servers inside TrueForge (`auth_status: authenticated`), live fail-closed HTTP `401` enforcement on all MCP servers, live Gateway `/api/health` reporting all 10 dependencies `"live"`, dynamic agent resolution (`01m8jwxb5s1fsgd7pbyp11kfbq`), and real `TrueForgeAdapter` HTTP session/turn error escalation when upstream Gemini fails.
- **Verified E2E (Gateway + Real Stdio MCPs + SQLite):** Authenticated operator login, approval workflow (`bad_deploy`: pause at `awaiting_approval` -> human `approve` -> HMAC-bound `apply_fix` -> `verify_fix` `recovered` -> `resolved`), duplicate approval `409 Conflict`, rejection workflow (`db_conn_leak` -> `escalated`, `applied_fixes` count unchanged), and pre-approval deterministic escalation (`retry_path`).
- **Blocked Externally:** Minimal live LLM inference probes through TrueForge failed upstream on all configured Gemini models (`503` high demand on `gemini-3-7-flash` / `gemini-3-8-flash`, `429` Free-Tier limit `0` on `gemini-3-1-pro-preview`, `HeadersTimeoutError` on `gemini-3-6-flash`). Consistent with Phase 2 rules, mocked turns were not substituted for live LLM completion; the live LLM E2E gate is honestly marked **BLOCKED**.

---

## 2. Environment Readiness

| Component | Endpoint / Binding | Status | Notes |
| :--- | :--- | :--- | :--- |
| TrueForge Runtime | `http://localhost:8790` (`::1:8790` on Windows) | **Verified Online (`v0.187.0`)** | Standalone mode with SQLite store (`AppData\Local\trueforge\Data\db\db.sqlite`); stopped cleanly via `start_all.ps1 -Stop` after testing. |
| Evidence MCP | `http://127.0.0.1:8791/sse` | **Verified Online** | Bearer auth enabled (`401` without token); SSE operational. |
| Actions MCP | `http://127.0.0.1:8792/sse` | **Verified Online** | Bearer auth enabled (`401` without token); `ENFORCE_VALIDATION=1`, `ENFORCE_APPROVAL=1`, `PRODUCTION_MODE=1`. |
| Intel MCP | `http://127.0.0.1:8793/sse` | **Verified Online** | Bearer auth enabled (`401` without token); SSE operational. |
| Gateway & Auth Env (`.env`) | N/A | **Verified Non-Placeholder** | `EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`, `APPROVAL_SIGNING_SECRET`, `AEGIS_OPERATOR_*` present; `GEMINI_API_KEY` / `GOOGLE_API_KEY` unset in `.env`/OS env (stored directly in TrueForge provider DB). |

> [!NOTE]
> On Windows, `npx @truefoundry/trueforge` binds `localhost:8790` on IPv6 loopback (`::1:8790`), not IPv4 (`127.0.0.1:8790`). `gateway/app.py` (`_check_trueforge_status`) probes `"http://localhost:8790/api/v1/agents"` first, and `TrueForgeAdapter` defaults `base_url` to `"http://localhost:8790"`, avoiding false negatives.

---

## 3. Gemini Provider Configuration

- **Registered Provider (`GET /api/v1/settings/model-providers` -> `200`):** `google-gemini` (`https://generativelanguage.googleapis.com/v1beta`), credential stored in TrueForge DB (never printed or exposed).
- **Available Models (`GET /api/v1/models` -> `200`):** `google-gemini/gemini-3-1-pro-preview`, `google-gemini/gemini-3-6-flash`, `google-gemini/gemini-3-7-flash`, `google-gemini/gemini-3-8-flash`.
- **Network Reachability:** Both Python `urllib` (`0.26s`) and Node `fetch` reached `https://generativelanguage.googleapis.com/v1beta/models` (`HTTP 403` unauthenticated baseline).
- **Live Minimal Connectivity Probes via TrueForge:**
  - `google-gemini/gemini-3-6-flash` (`session 01m8ydw7m7r06f5ap4q1ftg03j`, `turn 01m8ydw7mxfc8br9kbc008qg5a`): `error` — `[Model Error] Cannot connect to API: Headers Timeout Error` (`undici` client headers timeout in `@ai-sdk/google` streaming path).
  - `google-gemini/gemini-3-8-flash` (`session 01m8ydyd2xbcjsxf6fcj0hp7gv`, `turn 01m8ydyd3d0abpyt9fptez7nnz`): `error` — `[Model Error] Request failed (503): This model is currently experiencing high demand.`
  - `google-gemini/gemini-3-7-flash`: `error` — `[Model Error] Request failed (503): This model is currently experiencing high demand.`
  - `google-gemini/gemini-3-1-pro-preview`: `error` — `[Model Error] Request failed (429): You exceeded your current quota... Free Tier limit: 0 (model: gemini-3.1-pro).`

---

## 4. MCP Server Integration

Verified directly via authenticated SSE (`mcp.client.sse`) and through TrueForge `/api/v1/mcp-servers` & `/api/v1/mcp-servers/{name}/tools`:

| Server | Unauth HTTP | TrueForge Auth Status | Discovered Tools & Verified Contract |
| :--- | :--- | :--- | :--- |
| `incident-evidence` (`:8791`) | `HTTP 401` | `authenticated` | `search_logs(incident_id, query, limit)`, `query_metrics(incident_id, metric, threshold)`, `get_deploy_history(incident_id, service, window_minutes)`. Live `search_logs("bad_deploy", "NullPointerException")` returned `success: true`, 23 matches. |
| `incident-actions` (`:8792`) | `HTTP 401` | `authenticated` | `apply_fix(action, target, change_id, reason, incident_id, proposal_id, target_service, approval_token)`. Live unvalidated call rejected fail-closed (`Validation enforcement failed`). |
| `incident-intel` (`:8793`) | `HTTP 401` | `authenticated` | `recall_similar_incidents`, `validate_proposal`, `rank_root_causes`, `get_runbook`, `verify_fix`. Live `get_runbook("bad_deploy")` returned `SKILL_bad_deploy.md`. |

---

## 5. TrueForge Agent Registration & AEGIS Agent Architecture

- **Registered TrueForge Agent (`GET /api/v1/agents`):**
  - Name: `incident-orchestrator` (Live ID: `01m8jwxb5s1fsgd7pbyp11kfbq`, dynamically resolved by `TrueForgeAdapter.find_orchestrator_agent_id()`).
  - Model: `google-gemini/gemini-3-6-flash` (`reasoning_effort: medium`).
  - MCP Associations & Approvals: `incident-evidence` (`@write`/`@destructive` gated), `incident-intel` (all 5 read/validate/verify tools enabled), `incident-actions` (`apply_fix` strictly in `require_approval_for_tools`).
- **Inline Isolated Read-Only AgentSpec (`TrueForgeAdapter.build_readonly_agent_spec`):** Configured strictly with the 6 read-only Evidence/Intel tools (`disable_tools: ["validate_proposal", "verify_fix"]`, no `incident-actions`).
- **Deterministic Pipeline Modules (`agents/`):** `investigation_coordinator.py` (parallel `log_analyst`, `metrics_analyst`, `deploy_analyst`), `evidence_fusion.py`, `remediation_planner.py`, `remediation_executor.py`, `verifier.py`, `approval_bridge.py`, and `report_writer.py`. Existing agent registrations were reused with zero duplicate registrations.

---

## 6. Gateway <-> TrueForge Architecture & Flow

```mermaid
sequenceDiagram
    participant UI as Operator UI
    participant GW as FastAPI Gateway (:8088)
    participant TF as TrueForge (:8790)
    participant EV as Evidence/Intel MCP (:8791/:8793)
    participant ACT as Actions MCP (:8792)

    UI->>GW: POST /api/incidents/trigger (Session + CSRF)
    GW->>TF: POST /api/v1/sessions & /turns
    TF->>EV: Bearer SSE tool calls (logs/metrics/deploys/rank/validate)
    TF->>ACT: Attempts apply_fix -> Paused (tool.approval_required)
    TF-->>GW: Paused proposal + artifacts
    GW-->>UI: status=awaiting_approval + SSE incident.updated
    UI->>GW: POST /api/approvals/{id}/decision (approve/reject)
    alt Approve
        GW->>ACT: execute_approved_fix_via_mcp(proposal, HMAC approval_token)
        GW->>TF: POST /events (user.tool_approval, tool_call_id, thread_id, allow)
        GW->>TF: Verification follow-up turn -> verify_fix
    else Reject
        GW->>TF: POST /events (user.tool_approval, allow=false)
        GW-->>UI: status=escalated (Actions MCP never invoked)
    end
```

---

## 7. Approval Workflow, E2E Execution & Recovery Verification

### Gateway + Real Stdio MCP Verification (Isolated Temp DB/Ledgers, `ENFORCE_VALIDATION=1`)
- **Gateway Health & Auth:** `POST /api/auth/login` -> `200`; `GET /api/health` -> `200` (`gateway: "live"`, `trueforge: "live"`, `evidence_mcp: "live"`, `actions_mcp: "live"`, `intel_mcp: "live"`, `gateway_db: "live"`, `approvals_db: "live"`, `auth_db: "live"`); `GET /api/topology` -> `200` (`14` nodes, `16` edges); `GET /api/security/status` -> `200` (`enforce_validation: true`, `approval_signing_configured: true`, `key_separation_valid: true`).
- **Scenario A (Approve -> Remediate -> Verify):** `bad_deploy` paused at `awaiting_approval` (`human_approval`), approved via `/api/approvals/{id}/decision` -> `200`, executed `apply_fix` (`applied_fixes.jsonl` count = 1), verified `verdict="recovered"` -> `resolved`. Timeline recorded full chain `incident.created -> investigation.started -> evidence.collection.completed -> analysis.completed -> remediation.proposed -> approval.requested -> approval.decided -> remediation.started -> verification.completed -> incident.resolved -> remediation.completed`.
- **Duplicate Replay:** Second decision on same `approval_id` -> `HTTP 409 Conflict`.
- **Scenario B (Reject):** `db_conn_leak` rejected -> `200`, status `escalated`, `execution=None`, zero writes to `applied_fixes.jsonl`, timeline ends at `incident.escalated`.
- **Scenario C (Pre-Approval Deterministic Escalation):** `retry_path` -> `escalated` with `approval_id=None`.
- **Live `TrueForgeAdapter` Failure Handling:** `adapter.find_orchestrator_agent_id()` returned `01m8jwxb5s1fsgd7pbyp11kfbq`, and `adapter.run_readonly_investigation_turn(..., model_name="google-gemini/gemini-3-1-pro-preview")` raised `TrueForgeAdapterError` cleanly on `429 Quota exceeded` while emitting structured logs (`trueforge.readonly_turn.started` -> `trueforge.readonly_turn.failed`).

---

## 8. Failure Handling, Limitations & Crash Recovery

- All failure scenarios—unreachable TrueForge, Gemini `429`/`503`/timeout, unreachable MCPs, invalid tool outputs, malformed/inconclusive verification verdicts, approval replay/expiry/mismatch, and Gateway restart mid-flight—are covered by automated tests in `tests/test_trueforge_bridge.py`, `tests/test_trueforge_readonly_spike.py`, `tests/test_approval_bridge.py`, `tests/test_mcp_integration.py`, `tests/test_resilience_hardening.py`, and `tests/test_gateway_crash_recovery.py`.
- **Gateway State Limitation:** While `SQLiteGatewayStore` persists incident records, approvals, timeline events, and reconciliations in SQLite WAL, an active background `threading.Event` approval wait (`gate`) for a paused TrueForge turn lives only in process memory; on Gateway restart before completion, recovery escalates interrupted/stale runs safely without auto-retrying remediation (`reconcile_incident` supports operator recovery checks).

---

## 9. Test Evidence

| Suite / Command | Passed | Failed | Skipped | Exit | Scope |
| :--- | :---: | :---: | :---: | :---: | :--- |
| Live `probe_phase2.py` (`localhost:8790`, `8791–8793`) | MCPs + Agents | 0 *(LLM probes errored upstream)* | 0 | `0` | Real TrueForge `v0.187.0` + Bearer MCPs + Gemini ping probes (`503`/`429`/`HeadersTimeoutError`) |
| Live `probe_gateway_phase2.py` (Gateway + stdio MCPs) | Auth, Health, Scenarios A/B/C | 0 | 0 | `0` | `bad_deploy` resolved, duplicate `409`, `db_conn_leak` rejected, `retry_path` escalated |
| Targeted Phase 2 `pytest` (12 integration/security/E2E files) | **114** (+16 subtests) | 0 | 1 (`AEGIS_RUN_LIVE_TRUEFORGE_B3`) | `0` | TrueForge bridge, readonly spike, approval bridge, MCP integration & security, Gateway API/topology, crash recovery, resilience, adversarial security |
| `ENFORCE_VALIDATION=1 python -m pytest tests -q` | **268** (+57 subtests) | 0 | 2 (POSIX permission on Windows; gated live TrueForge) | `0` | Full backend regression suite |
| Frontend `npm run test` (`vitest run`) | **16** (2 files) | 0 | 0 | `0` | `stage32_integration.test.tsx`, `dashboard.test.tsx` |
| Frontend `npm run build` (`tsc && vite build`) | Clean | 0 | 0 | `0` | TypeScript compilation + Vite bundle (`dist/assets/index-BwlZfLSW.js`) |

---

## 10. Remaining Blockers & Verdict

- **External Blocker:** Live Gemini model execution via TrueForge requires non-exhausted quota / responsive model endpoints for `google-gemini/gemini-3-6-flash` (currently hitting `HeadersTimeoutError`), `gemini-3-7-flash`/`gemini-3-8-flash` (`503` high demand), or `gemini-3-1-pro-preview` (`429` Free-Tier limit `0`).
- **Final Verdict:** **PASS WITH LIMITATIONS** — Infrastructure, MCP connectivity/auth, agent registration, Gateway <-> TrueForge bridge logic, HMAC/SQLite approval enforcement, recovery verification, full backend regression (`268 passed`), and frontend validation (`16 passed`, `tsc && vite build`) are verified; one live Gemini-backed TrueForge E2E turn (`AEGIS_RUN_LIVE_TRUEFORGE_B3=1`) remains blocked on upstream Gemini provider capacity/quota and should be executed once quota/service health recovers.
