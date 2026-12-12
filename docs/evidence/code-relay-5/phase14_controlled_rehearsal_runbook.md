# AEGIS — Phase 14: Controlled TrueForge Rehearsal Runbook (`IR-003`)

**Date:** `2026-12-12`  
**Branch:** `competition/code-relay-5-ready`  
**Runtime Target:** TrueForge **`v0.188.0`** (standalone, `http://localhost:8790`) + **`google-gemini/gemini-3-6-flash`** (free tier `5 RPM`)  
**Scenario:** Synthetic **`IR-003` (`bad_deploy` on `checkout-api`)**  
**Mode:** Runbook only — **not yet executed**. Zero API keys or secrets appear in this document.

---

## 1. Honest Pacing Limitation (Read Before Running)

- **Global pacing is NOT enforced inside TrueForge `v0.188.0`.** If the parent LLM spawns 3 `create_sub_agent` threads in parallel, TrueForge dispatches all 3 outbound Gemini calls simultaneously.
- **Best available control (without modifying TrueForge internals):**
  1. Instruct the orchestrator to invoke **one dynamic sub-agent at a time** (wait for `thread.done` before spawning the next).
  2. Enforce `>= 13s` spacing between **Gateway-initiated turns** and **max 2 retries** per failed non-mutating model step.
  3. **Never** automatically retry `apply_fix` or any step that may already have executed.

---

## 2. Startup Commands (Windows PowerShell 5.1)

### A. Start All 3 Authenticated MCP Servers (`8791`, `8792`, `8793`)
Run in separate terminals (or background processes) with `.env` loaded (never print token values):
```powershell
# Load .env into current shell only (excludes operator auth vars)
Get-Content ".env" | Where-Object { $_ -match '^\s*([^#=]+)\s*=\s*(.*)\s*$' } | ForEach-Object {
  $k = $matches[1].Trim(); $v = $matches[2].Trim()
  if ($k -notin @("AEGIS_OPERATOR_USERNAME","AEGIS_OPERATOR_PASSWORD","AEGIS_AUTH_DB_PATH","AEGIS_CORS_ORIGINS","AEGIS_PUBLIC_URL")) {
    [Environment]::SetEnvironmentVariable($k, $v, "Process")
  }
}
$env:ENFORCE_VALIDATION = "1"
$env:ENFORCE_APPROVAL   = "1"
$env:PRODUCTION_MODE    = "1"
.\start_mcp_servers.ps1
```

### B. Start TrueForge `v0.188.0` (Isolated from MCP Tokens & Approval Secret)
```powershell
Remove-Item Env:EVIDENCE_MCP_TOKEN, Env:ACTIONS_MCP_TOKEN, Env:INTEL_MCP_TOKEN, `
            Env:APPROVAL_SIGNING_SECRET, Env:AEGIS_OPERATOR_USERNAME, `
            Env:AEGIS_OPERATOR_PASSWORD, Env:AEGIS_AUTH_DB_PATH -ErrorAction SilentlyContinue
$env:OUTBOUND_URL_ALLOWED_HOSTS = '["127.0.0.1","localhost"]'
npx.cmd --yes @truefoundry/trueforge@0.188.0
```
*(Or invoke the cached `v0.188.0` `dist\cli.js` directly with `node` to avoid npm network checks.)*

### C. Health & Config Verification (Zero Gemini Quota Used)
```powershell
foreach ($p in 8791,8792,8793) {
  "{0}: {1}" -f $p, (Test-NetConnection -ComputerName 127.0.0.1 -Port $p -InformationLevel Quiet)
}
(Invoke-RestMethod -Uri "http://localhost:8790/api/v1/agents").data |
  Select-Object id, name, @{n="model";e={$_.manifest.model.name}}
```
Expected: ports `8791–8793` `True`, `incident-orchestrator` (`01m8jwxb5s1fsgd7pbyp11kfbq`) on `google-gemini/gemini-3-6-flash`, `incident-intel` `preload: false, preload_tools: []`, `dynamic_sub_agents.enabled: true`, `apply_fix` in `require_approval_for_tools`.

Confirm baseline ledger line count before starting:
```powershell
(Get-Content "applied_fixes.jsonl" | Measure-Object -Line).Lines
```

---

## 3. 13-Step Rehearsal Sequence (`IR-003` / `bad_deploy`)

1. **Alert intake** — fresh session on `incident-orchestrator` with `IR-003` (`checkout-api`, `5xx_rate_pct=15.2`, threshold `2.0`).
2. **Dynamic sub-agents (sequential, 1 at a time):**
   - `log-analyst` → wait `thread.done`
   - `metrics-analyst` → wait `thread.done`
   - `deploy-analyst` → wait `thread.done`
3. **Deferred Tool discovery** — native `list_tools({"mcp_server":"incident-intel"})` → `get_tool_info` (batched).
4. **Log evidence** — `incident-evidence:search_logs` (`23` `NullPointerException`s).
5. **Metrics evidence** — `incident-evidence:query_metrics` (`5xx_rate_pct` peak `15.8%`).
6. **Deployment history** — `incident-evidence:get_deploy_history` (`DEPLOY-087`).
7. **Evidence synthesis** — parent consolidates all 3 sub-agent hand-backs.
8. **Root-cause ranking** — deferred `call_tool(incident-intel, rank_root_causes)`.
9. **Proposal validation** — deferred `call_tool(incident-intel, validate_proposal, rollback_deploy, checkout-api, DEPLOY-087)`.
10. **Human approval pause** — `tool.approval_required` on `apply_fix`. **Capture pre-approval snapshot & confirm `applied_fixes.jsonl` line count unchanged.**
11. **Simulated `apply_fix`** — ONLY after explicit human approval via Gateway HMAC token (`user.tool_approval` `deny` closeout sent to TrueForge to prevent direct replay).
12. **`verify_fix`** — verify simulated post-fix `5xx_rate_pct` (`0.35%` vs `2.0%` threshold).
13. **Audit record** — capture post-approval `applied_fixes.jsonl` delta (`+1` if approved, `+0` if rejected) + TrueForge `session_id`, `turn_id`, and event IDs.

---

## 4. Request Ledger Format (No Secrets)

Record every turn/request in a local scratch CSV/JSONL (never store API keys, tokens, or org IDs):

| Field | Example |
|---|---|
| `timestamp_utc` | `2026-12-12T10:00:13.000Z` |
| `session_id` | `01m9...` |
| `seq` | `1` |
| `agent_name` | `incident-orchestrator` / `log-analyst` / `metrics-analyst` / `deploy-analyst` |
| `operation` | `create_sub_agent` / `list_tools` / `get_tool_info` / `call_tool` / `apply_fix` / `verify_fix` |
| `http_status` | `200` / `201` / `429` / `timeout` |
| `retry_count` | `0` (`max 2` for non-mutating steps) |
| `duration_ms` | `1420` |

**RPM Monitoring:** Count rows in the trailing `60s` window. Pause **`>= 13s`** before launching the next turn whenever trailing `60s` count `>= 4`.

---

## 5. Safety Checks, `429` Recovery & Abort Procedure

- **Pre-run checks:** Synthetic `IR-003` only; `ENFORCE_VALIDATION=1`, `ENFORCE_APPROVAL=1`, `PRODUCTION_MODE=1`; `applied_fixes.jsonl` baseline recorded; `APPROVAL_SIGNING_SECRET` NOT present in TrueForge's environment.
- **On `HTTP 429` (non-mutating step only):** Wait `max(retry_after + 2s, 13s)`, retry at most **2 times** per failed step with instruction *"Do not repeat already-completed sub-agents or tool calls."*
- **On `HTTP 429` or timeout after `apply_fix` was called:** **ABORT immediately.** Never auto-retry remediation; inspect `applied_fixes.jsonl` and `consumed_approvals.db` before any manual action.
- **On unrecoverable failure / abort:** Gateway marks incident `ESCALATED`; confirm `applied_fixes.jsonl` line count matches pre-run baseline.
- **Clean shutdown:**
  ```powershell
  .\start_all.ps1 -Stop
  ```
  Verify ports `8790–8793` are no longer listening.
