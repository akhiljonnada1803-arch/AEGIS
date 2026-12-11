# AEGIS — Phase 2.2.2: Live TrueForge Incident Lifecycle Validation

**Date:** `2026-12-04T17:35Z` (`23:05+05:30`)  
**Branch:** `feat/trueforge-approval-bridge` (`0976cf5` + local hardening changes)  
**Target Environment:**
- **TrueForge (`v0.188.0`):** `http://localhost:8790`
- **Gateway (`uvicorn`):** `http://127.0.0.1:8088` (`AEGIS_EXECUTION_MODE=trueforge`, `AEGIS_TRUEFORGE_AUTO_REPLAN=1`, `ENFORCE_VALIDATION=1`, `ENFORCE_APPROVAL=1`)
- **MCP Servers:** `incident-evidence` (`127.0.0.1:8791/sse`), `incident-actions` (`127.0.0.1:8792/sse`), `incident-intel` (`127.0.0.1:8793/sse`)

**Overall Result:** **FAIL / BLOCKED MID-TURN** — Live TrueForge orchestration, deferred tool discovery (`incident-intel` `preload: false`), dynamic parallel sub-agents (`log-analyst`, `metrics-analyst`, `deploy-analyst`), and authenticated Evidence MCP (`:8791`) execution all succeeded live. Execution then aborted upstream on **Google Gemini Free Tier `HTTP 429` (`limit: 5` requests per minute on `gemini-3-6-flash`)** before root-cause ranking (`rank_root_causes`), validation (`validate_proposal`), human approval pause (`apply_fix`), simulated execution, or stateful verification could execute. Gateway failed closed (`ESCALATED`, zero ledger mutations).

---

## Acceptance Criteria Summary

| Phase | Acceptance Criterion | Result | Basis |
|---|---|---|---|
| **Phase 1** | Preflight: Git state clean/preserved, `:8790`/`:8088`/`:8791–8793` UP, `orchestrator_mode: trueforge`, `execution_mode: simulated`, agent/MCP/security active | **PASS** | Live `/api/health`, `/api/security/status`, TrueForge agent & MCP queries |
| **Phase 1** | Expected model provider (`google-gemini/gemini-3-6-flash`) available for full multi-step turn | **FAIL** | Provider authenticated & answered initial calls, then returned HTTP `429` (`limit: 5 RPM`) under turn burst |
| **Phase 2** | Trigger `bad_deploy` via Gateway (`POST /api/incidents/trigger`) routed through TrueForge (not `stdio`) | **PASS** | `IR-003-81c92ef4511649d0` created TrueForge Session `01m9120y4ckrk17prdv0a10spf` / Turn `01m9120y5y066wnj4kt6xsr1nh` |
| **Phase 2** | Live Evidence MCP investigation, deferred tool lookup, and dynamic sub-agent delegation | **PASS** | `list_tools`, `get_tool_info` x4, `create_sub_agent` x3, `search_logs`, `query_metrics`, `get_deploy_history` executed live |
| **Phase 2** | Complete root-cause ranking, selected cause, and remediation proposal (`proposal_id`) | **FAIL** | Turn aborted on `HTTP 429` (`gemini-3-6-flash` 5 RPM limit) at `17:36:43.599Z` before `rank_root_causes` / `validate_proposal` ran |
| **Phase 3** | Workflow pauses before remediation (`AWAITING_HUMAN_APPROVAL`) + proposal inspection & explicit Gateway approval | **NOT VERIFIED** | Blocked by Phase 2 `HTTP 429`; `APPROVAL: []` for `IR-003-81c92ef4511649d0` |
| **Phase 3** | No direct bypass of approval / fail-closed rejection on fake approvals & unauthenticated Actions MCP | **PASS** | Fake approval -> `HTTP 404`; unauthenticated `127.0.0.1:8792/sse` -> `HTTP 401`; `applied_fixes.jsonl` stayed at `106` lines |
| **Phase 4** | Execute approved fix via Actions MCP in `SIMULATION` mode, persist runtime state, confirm HMAC single-use | **NOT VERIFIED** | Blocked by Phase 2 `HTTP 429` (0 executions recorded; pre-flight/post-run count unchanged at `106`) |
| **Phase 5** | Verify recovery via `verify_fix` using `stateful_synthetic_telemetry` and threshold checks | **NOT VERIFIED** | Blocked by Phase 2 `HTTP 429` (`stateful_synthetic_telemetry` path unexecuted in this live TrueForge run) |
| **Phase 6** | Final incident status, timeline, escalation/report state captured | **PASS** | Captured `ESCALATED` state, timeline `seq 23–25`, TrueForge turn events, and sanitized logs |

---

## 1. Preflight Results

- **Git Status:** Preserved existing `feat/trueforge-approval-bridge` modifications (`start_all.ps1`, `scripts/dev/update_agent_manifest.py`, `gateway/services/health_service.py`, `gateway/app.py`, `gateway/services/trueforge_adapter.py`, `incident_intel_server.py`, `evidence_mcp_server.py`, `apply_fix_server.py`, `outcome_model.py`, `config/trueforge/agent_manifest.json`, frontend & docs/tests). Zero files reverted or deleted.
- **Port Connectivity (`127.0.0.1`):** Ports `8791`, `8792`, `8793`, `8088` all `UP`; TrueForge listening on `http://localhost:8790`.
- **Gateway `/api/health` (`17:35:29.302689Z`):**
  ```json
  {
    "gateway": "live",
    "execution_mode": "simulated",
    "orchestrator_mode": "trueforge",
    "dependencies": {
      "orchestrator": "live",
      "evidence_mcp": "live",
      "metrics_mcp": "live",
      "actions_mcp": "live",
      "intel_mcp": "live",
      "trueforge": "live",
      "memorystore": "live",
      "gateway_db": "live",
      "approvals_db": "live",
      "auth_db": "live"
    },
    "databases": {
      "gateway_db": "live",
      "approvals_db": "live",
      "auth_db": "live"
    }
  }
  ```
- **Gateway `/api/security/status` (`17:35:29.332136Z`):**
  ```json
  {
    "encryption_algorithm": "AES-256-GCM",
    "encryption_key_configured": false,
    "approval_signing_configured": true,
    "key_separation_valid": true,
    "privacy_gateway": "active",
    "transport_mode": "development",
    "tls_enforced": false,
    "enforce_validation": true
  }
  ```
- **TrueForge Registrations (`http://localhost:8790`):**
  - Agent: `incident-orchestrator` (`id: 01m8jwxb5s1fsgd7pbyp11kfbq`), model `{"type": "fixed", "name": "google-gemini/gemini-3-6-flash", "params": {"reasoning_effort": "medium"}}`.
  - Providers configured: `['alibaba', 'google-gemini']` (no credentials read or exposed).
  - MCP Servers (`auth_status: authenticated`): `incident-evidence` (`8791/sse`), `incident-actions` (`8792/sse`), `incident-intel` (`8793/sse`).
- **Pre-Run Ledger Baseline:** `applied_fixes.jsonl` line count = `106`.

---

## 2. Actual Execution Path

1. Authenticated via `POST http://127.0.0.1:8088/api/auth/login` with CSRF cookie `aegis_csrf`.
2. Invoked `POST http://127.0.0.1:8088/api/incidents/trigger` with payload `{"scenario": "bad_deploy", "auto_replan": true}`.
3. Gateway reserved `IR-003-81c92ef4511649d0`, logged `execution_mode="trueforge"`, and spawned `worker_trueforge` -> `TrueForgeAdapter.start_incident_turn` against `http://localhost:8790`.
4. TrueForge initialized SSE connections to `incident-actions`, `incident-evidence`, and `incident-intel` (`mcp.initialize`).
5. `main` discovered deferred `incident-intel` tools (`list_tools`, `get_tool_info` x4), then dynamically created 3 parallel sub-agent threads (`create_sub_agent` x3: `log-analyst`, `metrics-analyst`, `deploy-analyst`).
6. All 3 sub-agents called live authenticated MCP tools on `incident-evidence` (`:8791`). `metrics-analyst` returned a complete hand-back summary (`thread.done` `status="done"`). Immediately thereafter (`17:36:38–17:36:43Z`), `deploy-analyst`, `log-analyst`, and the terminal `main` synthesis hit Gemini Free Tier `HTTP 429` (`limit: 5` RPM on `gemini-3-6-flash`).
7. `TrueForgeAdapter.start_incident_turn` raised `TrueForgeAdapterError`, and Gateway cleanly transitioned `IR-003-81c92ef4511649d0` to `ESCALATED` without creating any approval record or writing to `applied_fixes.jsonl`.

---

## 3. Incident & Turn Identifiers

- **Gateway Incident Run ID:** `IR-003-81c92ef4511649d0` (scenario `bad_deploy`)
- **TrueForge Session ID:** `01m9120y4ckrk17prdv0a10spf`
- **TrueForge Turn ID:** `01m9120y5y066wnj4kt6xsr1nh`
- **Sub-Agent Thread IDs (`dynamic`):**
  - `log-analyst`: `078407a5-656d-4558-a36a-9daf13ed4bd3` (`thread.created` `01m91224kxkf8650wyqcgsxqyf`)
  - `metrics-analyst`: `8ae91467-566e-47cc-81c8-00d827121fea` (`thread.created` `01m91224m25bwsvcj5xmg4k7xe`)
  - `deploy-analyst`: `75f48d68-7a0a-4019-a94f-5b8122b39906` (`thread.created` `01m91224m5at3ncgmzdnmc7hrx`)
- **Turn Usage Totals (`turn.done`):** `26,614` input tokens, `3,067` output tokens (`2,044` reasoning tokens), `29,681` total tokens (`50,158.26 ms` Gateway turn duration).

---

## 4. Runtime Event Evidence

### Gateway Timeline Events (`GET /api/incidents/IR-003-81c92ef4511649d0/timeline`)
- `seq 23` (`17:35:53.965260Z`): `incident.created` (`outcome: "created"`, `scenario: "bad_deploy"`)
- `seq 24` (`17:35:53.973965Z`): `investigation.started` (`outcome: "started"`, `execution_mode: "trueforge"`)
- `seq 25` (`17:36:44.149470Z`): `incident.escalated` (`outcome: "error"`, `TrueForge turn 01m9120y5y066wnj4kt6xsr1nh failed: [Model Error] Request failed (429) ... limit: 5, model: gemini-3.6-flash`)

### TrueForge Turn Events (`GET /api/v1/sessions/01m9120y4ckrk17prdv0a10spf/turns/01m9120y5y066wnj4kt6xsr1nh/events`, 27 events)
- `[1]` `mcp.initialize` (`17:35:54.492Z`, `main`): SSE init for `incident-actions`, `incident-evidence`, `incident-intel`.
- `[2]–[9]` Deferred Context Loading (`main`): `list_tools({"mcp_server": "incident-intel"})` → `get_tool_info` x4 (`get_runbook`, etc.).
- `[10]–[12]` Dynamic Sub-Agents Spawned (`17:36:33.405–17:36:33.413Z`): `create_sub_agent` x3 (`log-analyst`, `metrics-analyst`, `deploy-analyst`).
- `[13]–[19]` Parallel Sub-Agent Evidence MCP Calls (`17:36:35Z`).
- `[20]–[25]` Sub-Agent Completion (`17:36:38.462–17:36:39.871Z`):
  - `metrics-analyst` (`thread.done` `01m9122axzt3rfak1nb4nzkz2k`): `status="done"`, structured hand-back summary returned (`2,805` in / `594` out).
  - `deploy-analyst` (`thread.done` `01m91229hyevn3t6vd1pynrz0k`): `status="error"` (`429 limit: 5`).
  - `log-analyst` (`thread.done` `01m91229yrja4hv4dydrgtghpa`): `status="error"` (`429 limit: 5`).
- `[26]` `turn.done` (`17:36:43.599Z`): `status="error"`, `429 limit: 5` on `gemini-3.6-flash`.

---

## 5. MCP Calls and Results

| Thread / Agent | Tool | Arguments | Observed Live Result |
|---|---|---|---|
| `log-analyst` (`078407a5...`) | `incident-evidence:search_logs` | `{"incident_id":"IR-003-81c92ef4511649d0"}` | `success: true`, `top_error: "NullPointerException"`, `total_errors: 23`, `first_seen: "2026-11-20T11:27:21Z"`, `last_seen: "2026-11-20T11:40:03Z"` |
| `metrics-analyst` (`8ae91467...`) | `incident-evidence:query_metrics` | `{"incident_id":"IR-003-81c92ef4511649d0","inject_timeout":false}` | `success: true`, `5xx_rate_pct` peak `15.8` (crossed `2026-11-20T11:28:00Z`), `latency_p99_ms` peak `2450` (crossed `2026-11-20T11:28:00Z`), `request_rate_rpm` peak `355` |
| `deploy-analyst` (`75f48d68...`) | `incident-evidence:get_deploy_history` | `{"incident_id":"IR-003-81c92ef4511649d0","service":"checkout-api"}` | `success: true`, `suspect_changes: [{"event_id":"DEPLOY-087","event_type":"deploy","timestamp":"2026-11-20T11:27:00Z","version":"v4.11.0","changed_files":["src/services/CartService.java",...]}]` |
| `incident-orchestrator` | `rank_root_causes`, `recall_similar_incidents`, `get_runbook`, `validate_proposal`, `apply_fix`, `verify_fix`, `record_incident_resolution` | — | **Not reached** due to upstream `429` after sub-agent telemetry phase |

*(HTTP logs on `:8791–:8793` also recorded `401 Unauthorized` for unauthenticated `/sse` probes and `200 OK` / `202 Accepted` for Bearer-authenticated SSE sessions.)*

---

## 6. Approval & HMAC Evidence

- **Paused Proposal State:** **NOT REACHED** (`PROPOSAL: null`, `APPROVAL: []`) because Turn `01m9120y5y066wnj4kt6xsr1nh` failed on `429` prior to `validate_proposal` and `apply_fix`.
- **No-Bypass Verification Conducted Against Live Services:**
  - Sending `POST http://127.0.0.1:8088/api/approvals/APR-FAKE/decision` returned **`HTTP 404`** (`{"detail":"Approval 'APR-FAKE' not found"}`).
  - Connecting directly to Actions MCP `http://127.0.0.1:8792/sse` without Bearer auth returned **`HTTP 401`** (`Unauthorized`).
  - Gateway `/api/security/status` confirmed `approval_signing_configured: true`, `enforce_validation: true`, and `applied_fixes.jsonl` count remained **`106`** before and after the run.
- **HMAC Generation & Single-Use Consumption For This Turn:** **NOT VERIFIED** live because no proposal entered `AWAITING_HUMAN_APPROVAL`.

---

## 7. Simulated Execution Evidence

- **NOT VERIFIED** for this live incident run: `0` lines appended to `applied_fixes.jsonl` (`106` → `106`), `applied_fixes.state.json` untouched, zero real infrastructure mutation.

---

## 8. Stateful Verification Evidence

- **NOT VERIFIED** for this live incident run: `verify_fix` and `query_metrics(..., post_fix=True)` were not executed because no fix was applied; therefore **`verification_source: "stateful_synthetic_telemetry"` could not be confirmed on a live TrueForge turn in this validation pass.**

---

## 9. Final Incident Report

- **Final Incident Status (`GET /api/incidents/IR-003-81c92ef4511649d0`):** `status: "escalated"`, `raw_status: "ESCALATED"`, `execution_mode: "simulated"`.
- **Structured Gateway Fields:** `evidence: []`, `hypotheses: []`, `proposal: null`, `validation: null`, `report_text: ""` (artifact extraction runs on paused proposal; aborted turn escalated via Gateway error handler at `seq 25`).
- **Escaping Reason Recorded:** `TrueForge turn 01m9120y5y066wnj4kt6xsr1nh failed: [Model Error] Request failed (429): Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 5, model: gemini-3.6-flash`.

---

## 10. Failures and Limitations

1. **Primary Validation Blocker — Gemini Free Tier `5 RPM` vs Burst Sub-Agent Fan-Out:**
   - The registered `incident-orchestrator` (`01m8jwxb5s1fsgd7pbyp11kfbq`) is configured on `google-gemini/gemini-3-6-flash`, whose active API key enforces **`limit: 5` requests per minute** (`generate_content_free_tier_requests`).
   - With `dynamic_sub_agents: true` (`create_sub_agent` x3) and `incident-intel` `preload: false` (`list_tools` + `get_tool_info`), one uninterrupted investigation burst requires well over 5 Gemini API calls inside `< 50s`, exhausting the 5 RPM ceiling before `rank_root_causes`, `validate_proposal`, or `apply_fix` can run.
2. **Untested Downstream Stages in This Pass:**
   - Proposal generation, Gateway HMAC approval pause/resume, `apply_fix` `SIMULATION` execution, `verify_fix` `stateful_synthetic_telemetry` check, `auto_replan`, and `record_incident_resolution` remain **NOT VERIFIED** live on `gemini-3-6-flash` (though all passed offline/mocked regression in Phase 2.2.1 `272 passed` pytest suite).
3. **Gateway Aborted-Turn `report_text`:**
   - In `worker_trueforge`'s outer `except Exception` handler (`gateway/app.py`), escalated turns recorded the timeline/audit failure without populating `st.report_text` via `write_escalation_summary` (`report_text: ""`).
4. **Operational Remediation Options (Requires Explicit Authorization Outside Validation Task):**
   - Run TrueForge against a higher-RPM provider/tier (e.g., Groq `alibaba/openai/gpt-oss-120b` validated in Phase 2.1 or upgraded Gemini tier), **or** keep sequential tool execution on low-RPM keys rather than 3 concurrent dynamic LLM sub-agent calls inside one 5-RPM minute window.
