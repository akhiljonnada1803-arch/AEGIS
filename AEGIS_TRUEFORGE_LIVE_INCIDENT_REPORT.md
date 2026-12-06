# AEGIS — First Live TrueForge Incident Report (`db_conn_leak`)

**Date:** 2026-12-06  
**Runtime:** `TrueForge v0.188.0 · standalone` (`http://localhost:8790`)  
**Agent:** `incident-orchestrator` (`id: 01m8jwxb5s1fsgd7pbyp11kfbq`)  
**Model / Provider:** `alibaba/gpt-oss-120b` (Groq `openai/gpt-oss-120b` via TrueForge `alibaba` driver)  
**Encryption at Rest:** `ENCRYPTION_ENABLED: True` (`AEGIS_ENCRYPT_AT_REST=1` + 32-byte `AEGIS_DATA_ENCRYPTION_KEY`, `KeyManager` initialized)

---

## 1. Execution Summary & Identifiers

- **Gateway Incident ID:** `IR-001-41f4aa46e6fd48ef` (`POST /api/incidents/trigger` -> `200 OK`, `scenario: db_conn_leak`)
- **TrueForge Session ID:** `01m95h0rj8shsxjfvs8kv098my`
- **TrueForge Turns Executed:** 6 turns (`01m95h0rkfnqfd37zw9r6wbhbj`, `01m95h2meh3jb78rzhby8ge9h5`, `01m95h4d6gzpxsvbs86k1n0tny`, `01m95h6ac28asgjm9tjv7gq2vg`, `01m95h84mpsgsr6mks8h9nxg1k`, `01m95h9xcnmya04yg9pnef3p6r`)
- **Final Gateway State (after 300s poll):** `status: "investigating"` (`raw_status: "PARALLEL_INVESTIGATION"`)
- **Root-Cause Ranking / Proposed Remediation / Approval State:** **Not reached** (execution stalled during intelligence/planning before `rank_root_causes`, `validate_proposal`, or `apply_fix`).

---

## 2. Live MCP Tool Calls & Evidence Captured

Executed live over SSE against `127.0.0.1:8791` (`incident-evidence`) and `127.0.0.1:8793` (`incident-intel`) in Turn 1 (`01m95h0rkfnqfd37zw9r6wbhbj`, `thread_id=main`):

1. **`incident-evidence.search_logs`** (`incident_id="IR-001-41f4aa46e6fd48ef"`, `limit=10`, `raw_window=false`) -> **`success: true`**
   - `top_error`: `"HikariPool"`
   - `total_errors`: `129` (`first_seen`: `2026-11-20T08:59:05Z`, `last_seen`: `2026-11-20T09:10:05Z`)
2. **`incident-evidence.query_metrics`** (`incident_id="IR-001-41f4aa46e6fd48ef"`, `inject_timeout=false`) -> **`success: true`**
   - `anomalies`: `error_rate_pct` (peak `24`, threshold `2` at `2026-11-20T09:00:00Z`), `db_connections_active` (peak `10`, threshold `9` at `2026-11-20T08:59:00Z`)
3. **`incident-evidence.get_deploy_history`** (`incident_id="IR-001-41f4aa46e6fd48ef"`, `service="registration-api"`) -> **`success: true`**
   - `suspect_changes`: `CFG-204` (`config_change` on `registration-api` at `2026-11-20T08:58:00Z`, `changed_by`: `"[REDACTED:EMAIL]"`, `"Reduced DB connection p..."`)
4. **`list_tools(mcp_server="incident-intel")`** -> returned `recall_similar_incidents, record_incident_resolution, validate_proposal, rank_root_causes, get_runbook, verify_fix`.

---

## 3. Exact Failing Step & Root Causes (Why Approval Gate Was Not Reached)

1. **Groq 8,000 TPM Free-Tier Rate Limit (`429`):**
   - `openai/gpt-oss-120b` (Groq `on_demand` tier, `Limit 8000` TPM) returned `429` at the end of every turn (`Used 7089, Requested 4116` on Turn 1; `4406–6814` used + `3810–5210` requested on Turns 2–6), triggering 6 × `52.0s` `trueforge.turn.rate_limit_backoff` cycles across 300s.
2. **Deferred `incident-intel` Tool Calling Failures (`Turns 2–6`):**
   - With `incident-intel` configured as `"preload": false` in `config/trueforge/agent_manifest.json`, `alibaba/gpt-oss-120b` repeatedly invoked `recall_similar_incidents` with `{}` / missing `incident_id` (`pydantic` validation error: `incident_id: Field required`) and attempted `call_tool(mcp_server="deferred-tools", tool_name="get_tool_info")` (`MCP server 'deferred-tools' not found`).
   - Consequently, `rank_root_causes`, `validate_proposal`, and `apply_fix` were never invoked, `GatewayController` received no `TrueForgePausedProposal`, and `evidence` / `hypotheses` / `proposal` / `approval` remained unpopulated on the Gateway incident record (`IR-001-41f4aa46e6fd48ef`).

---

## 4. Honest Capability & Security Observations

- **Proven live:** FastAPI Gateway -> `TrueForgeAdapter` (`http://localhost:8790`) -> TrueForge v0.188.0 -> `alibaba/gpt-oss-120b` -> live SSE MCP calls (`incident-evidence` + `incident-intel` `list_tools`) with AES-256-GCM encryption enabled and email PII redacted (`[REDACTED:EMAIL]`).
- **Not proven live in this run:**
  - `dynamic_sub_agents`: `0` sub-agent spawn events occurred; all Turn 1 tool calls executed on `thread_id="main"`.
  - `rank_root_causes`, `validate_proposal`, and `apply_fix` approval pause: **not reached** due to Groq 8k TPM `429` limits and deferred-tool schema/argument errors.
  - `compaction` / `large_tool_response`: **not triggered**.
- **Cleanup:** `start_all.ps1 -Stop` stopped all 3 MCP servers and TrueForge cleanly; temporary ledger/DB files were removed; zero secrets were exposed or committed.
