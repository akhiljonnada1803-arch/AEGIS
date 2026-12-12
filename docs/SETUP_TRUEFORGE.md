# TrueForge v0.188.0 Setup & Operations Guide

This guide covers installing, configuring, running, and verifying the **standalone local TrueForge integration** for **AEGIS**.

> **Deployment Boundary:**
> - **Hosted AEGIS Prototype (Railway):** Runs the deterministic **Python reference pipeline** (`Dockerfile`, `start_railway.sh`, `railway.toml`) using synthetic data and simulated remediation. TrueForge is **not** deployed on Railway.
> - **Standalone Local TrueForge (This Guide):** Runs `@truefoundry/trueforge@0.188.0` locally on `http://localhost:8790` against three loopback Bearer-authenticated SSE MCP servers (`127.0.0.1:8791–8793`). All incident telemetry and remediation remain **simulated**.

---

## 1. Prerequisites

- **Node.js:** $\ge 22.14$ and `npm`
- **Python:** $\ge 3.10$ (verified on Python 3.14)
- **Repository dependencies:**
  ```powershell
  python -m pip install -r requirements.txt
  npm install
  ```
- **Frontend build (when serving UI from Gateway):**
  ```powershell
  Set-Location frontend
  npm ci
  npm run build
  Set-Location ..
  ```

## 2. TrueForge v0.188.0 Installation

AEGIS targets **`@truefoundry/trueforge@0.188.0`** (pinned in `start_all.ps1`). You can launch it via `npx`:

```powershell
npx.cmd --yes @truefoundry/trueforge@0.188.0
```

*(Note: When running offline from an existing npx cache, invoke `node <npx-cache>\node_modules\@truefoundry\trueforge\dist\cli.js` directly.)*

## 3. Gemini Model Provider Configuration

The verified model in `config/trueforge/agent_manifest.json` is **`google-gemini/gemini-3-6-flash`**.

- **Why not Groq `alibaba/gpt-oss-120b` or `qwen3-8-27b`?** During Phase 1–3 compatibility probes on `v0.188.0`, `gpt-oss-120b` wrapped `list_tools` inside `call_tool` and `qwen3-8-27b` hallucinated `call_search_tool`. `google-gemini/gemini-3-6-flash` invoked native `list_tools` cleanly.

## 4. Secure API Key Configuration

1. Open `http://localhost:8790` in your browser.
2. Go to **Settings → Model Providers → Google Gemini**.
3. Paste your API key and save (TrueForge stores provider credentials in its local SQLite DB — **never** commit keys to Git or `.env.example`).

## 5. Environment Variable Reference

Copy `.env.example` to `.env` and populate genuine local values:

| Variable | Required | Purpose |
|---|---|---|
| `EVIDENCE_MCP_TOKEN` | Yes | Bearer token for `incident-evidence` (`:8791`) |
| `ACTIONS_MCP_TOKEN` | Yes | Bearer token for `incident-actions` (`:8792`) |
| `INTEL_MCP_TOKEN` | Yes | Bearer token for `incident-intel` (`:8793`) |
| `APPROVAL_SIGNING_SECRET` | Yes | Dedicated HMAC-SHA256 secret for approval tokens (never passed to TrueForge) |
| `AEGIS_OPERATOR_USERNAME` | Yes | Gateway operator username (isolated from MCP/TrueForge) |
| `AEGIS_OPERATOR_PASSWORD` | Yes | Gateway operator password (14+ chars, isolated from MCP/TrueForge) |
| `AEGIS_AUTH_DB_PATH` | Optional | Operator auth SQLite path (default: `data/auth/operator_auth.sqlite3`) |
| `GATEWAY_DB_PATH` | Optional | Gateway SQLite path (default: `data/gateway_state.db`) |
| `APPROVAL_STORE_PATH` | Optional | Single-use consumed approvals SQLite DB (default: `consumed_approvals.db`) |
| `AEGIS_ENCRYPT_AT_REST` | Optional | `1` to enable AES-256-GCM JSONL ledger encryption |
| `AEGIS_DATA_ENCRYPTION_KEY` | If encrypted / prod | 32-byte base64 key (must differ from `APPROVAL_SIGNING_SECRET`) |
| `AEGIS_EXECUTION_MODE` | Optional | `stdio` (default Python reference pipeline) or `trueforge` |
| `TRUEFORGE_URL` | Optional | TrueForge base URL (default: `http://localhost:8790`) |
| `AEGIS_PUBLIC_URL` | Production | Canonical HTTPS public origin |
| `AEGIS_ENV` | Optional | `development` or `production` |
| `ENFORCE_VALIDATION` | Default `1` | Require matching `validate_proposal` record before `apply_fix` |
| `ENFORCE_APPROVAL` | Default `1` | Require valid single-use HMAC approval token before `apply_fix` |
| `OUTBOUND_URL_ALLOWED_HOSTS` | TrueForge | Set `'["127.0.0.1","localhost"]'` so TrueForge can reach loopback MCP servers |

## 6. MCP Server Configuration

Reference template: `config/trueforge/mcp_servers.example.json`.

> **Important:** `start_all.ps1` strips `EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`, and `APPROVAL_SIGNING_SECRET` from TrueForge's process environment. Configure the real Bearer tokens directly in TrueForge (**Settings → MCP Servers**) as `auth: { "type": "header", "headers": { "Authorization": "Bearer <token>" } }`.

## 7. Evidence MCP (`incident-evidence`, `:8791`)

- File: `evidence_mcp_server.py`
- URL: `http://127.0.0.1:8791/sse`
- Manifest: `preload: true`, `require_approval_for_tools: ["@write", "@destructive"]`
- Tools: `search_logs`, `query_metrics`, `get_deploy_history`

## 8. Actions MCP (`incident-actions`, `:8792`)

- File: `apply_fix_server.py`
- URL: `http://127.0.0.1:8792/sse`
- Manifest: `preload: true`, `require_approval_for_tools: ["apply_fix"]`
- Tools: `apply_fix` (simulated only; requires Bearer token + valid `validate_proposal` + single-use HMAC token + execution-time preconditions)

## 9. Incident Intelligence MCP (`incident-intel`, `:8793`)

- File: `incident_intel_server.py`
- URL: `http://127.0.0.1:8793/sse`
- Manifest: **`preload: false`, `preload_tools: []`** *(enables TrueForge Deferred Tools)*
- Tools: `recall_similar_incidents`, `rank_root_causes`, `validate_proposal`, `get_runbook`, `verify_fix`, `record_incident_resolution`

## 10. Specialist Sub-Agent Configuration

AEGIS does **not** register separate static TrueForge agent rows for specialists. Only **`incident-orchestrator`** exists in TrueForge's `agent` table; it spawns dynamic child threads at runtime:
- **`log-analyst`** → `search_logs`
- **`metrics-analyst`** → `query_metrics`
- **`deploy-analyst`** → `get_deploy_history`

## 11. Dynamic Sub-Agent Orchestration

Enabled via `manifest.config.dynamic_sub_agents: { "enabled": true }`. Under Gemini free-tier `5 RPM`, instruct the orchestrator to spawn **one dynamic sub-agent at a time** (waiting for `thread.done` before spawning the next) to avoid parallel `HTTP 429` bursts.

```mermaid
sequenceDiagram
    participant O as incident-orchestrator
    participant L as log-analyst
    participant M as metrics-analyst
    participant D as deploy-analyst
    participant E as incident-evidence (:8791)
    O->>L: create_sub_agent
    L->>E: search_logs(IR-003)
    L-->>O: thread.done (23 NPEs)
    O->>M: create_sub_agent
    M->>E: query_metrics(IR-003)
    M-->>O: thread.done (5xx peak 15.8%)
    O->>D: create_sub_agent
    D->>E: get_deploy_history(IR-003)
    D-->>O: thread.done (DEPLOY-087)
```

## 12. Deferred Tool Discovery

Because `incident-intel` sets `preload: false` and `preload_tools: []`, TrueForge omits its 6 schemas from initial `tool_definitions` (measured constant at **`1,121` tokens** on `v0.188.0`, down from `1,398`). The agent discovers and invokes tools lazily via TrueForge's `deferred-tools` system tools:

1. `list_tools({ "mcp_server": "incident-intel" })` — returns tool names only.
2. `get_tool_info({ "mcp_server": "incident-intel", "tool_name": "<name>" })` — returns `description`, `inputSchema`, and `outputSchema`.
3. `call_tool({ "mcp_server": "incident-intel", "tool_name": "<name>", "input": { ... } })` — executes the remote MCP tool.

## 13. Human Approval Workflow

1. After `validate_proposal` returns `status: "passed"`, `incident-orchestrator` calls `apply_fix`.
2. TrueForge intercepts it and emits `tool.approval_required`, pausing the turn (`status: "paused"`).
3. An explicit human operator decision is required:
   - **Approve:** Gateway mints a single-use HMAC-SHA256 token, executes `apply_fix` via Actions MCP (`:8792`), then closes TrueForge's paused turn with `user.tool_approval` `status: "deny"` (`reason: "Executed via Gateway-authorized Actions MCP operation_id=<id>"`) so TrueForge cannot replay `apply_fix` directly.
   - **Reject:** Sends `user.tool_approval` `status: "deny"` — execution is blocked and `applied_fixes.jsonl` remains unchanged.

## 14. HMAC Approval Token Requirements (`state.py`)

- Signed with dedicated `APPROVAL_SIGNING_SECRET` (`hmac.compare_digest` verification).
- Bound to `(approval_id, incident_id, proposal_id, action, target_service, change_id, decision, approver, issued_at, expires_at, action_payload_hash)`.
- Strict mode (`PRODUCTION_MODE=1` or `ENFORCE_VALIDATION=1`) requires non-empty matching `action_payload_hash`.
- Rejects expired tokens and future `issued_at > now + 30.0` (`APPROVAL_CLOCK_SKEW_SECONDS`).
- Atomically consumed once in `SQLiteApprovalStore` (`storage/approval_store.py`, SQLite WAL `BEGIN IMMEDIATE`).

## 15. Starting All Services

```powershell
# Starts MCP servers (8791-8793) + pinned TrueForge v0.188.0 (8790)
powershell -ExecutionPolicy Bypass -File start_all.ps1

# In a separate terminal, start the Gateway (8088)
python -m uvicorn gateway.app:app --host 127.0.0.1 --port 8088
```

## 16. Health Checks

```powershell
foreach ($p in 8791,8792,8793) {
  "{0}: {1}" -f $p, (Test-NetConnection -ComputerName 127.0.0.1 -Port $p -InformationLevel Quiet)
}
(Invoke-RestMethod -Uri "http://localhost:8790/api/v1/agents").data |
  Select-Object id, name, @{n="model";e={$_.manifest.model.name}}
```

Unauthenticated probes to `http://127.0.0.1:8791/sse`, `8792/sse`, and `8793/sse` must return **`HTTP 401 Unauthorized`**.

## 17. Running a Complete Incident Investigation

1. Ensure the live `incident-orchestrator` manifest matches `config/trueforge/agent_manifest.json` (verify with `python scripts/dev/update_agent_manifest.py` if needed).
2. Create a session via `POST http://localhost:8790/api/v1/sessions` with `{"agent": {"name": "incident-orchestrator"}}`.
3. Start a turn via `POST /api/v1/sessions/{session_id}/turns` with `"stream": false` and synthetic alert `IR-003` (`bad_deploy`, `checkout-api`, `5xx_rate_pct=15.2`, threshold `2.0`).
4. Poll `GET /api/v1/sessions/{session_id}/turns/{turn_id}` and `/events` until `status == "paused"`.

## 18. Testing Approval and Simulated Remediation

- **Before approval:** Confirm `applied_fixes.jsonl` line count has not changed.
- **Approve path:** Verified via `TrueForgeAdapter.execute_approved_fix_via_mcp` in Phase 14 (`01m9n22mtw8pb5yntfcgztsz7x` → `operation_id: 23c9c6e9-4a11-486d-90b1-8bb2164baae5`, `applied_fixes.jsonl`: `161` → `162`).
- **Reject path:** Send `POST /api/v1/sessions/{sid}/turns/{tid}/events` with `{"events": [{"type": "user.tool_approval", "thread_id": "main", "tool_call_id": "<id>", "approval": {"status": "deny", "reason": "<reason>"}}]}` (verified in Phase 4 `01m9mngxnc8z239vsgya7bn63j`, `applied_fixes.jsonl`: `161` → `161`).

## 19. Recovery Verification

After simulated execution, run a follow-up turn invoking `incident-intel:verify_fix` (`incident_id="IR-003"`, `operation_id="<op_id>"`) and `incident-evidence:query_metrics` (`post_fix=True`). Verified Phase 14 outcome (`01m9n3sf55syvw48ak0n4a81q1`): `5xx_rate_pct: 0.35` vs threshold `2`, `verdict: "recovered"`, `rolled_back_deploys: ["DEPLOY-087"]`, and `record_incident_resolution` `saved: true`.

## 20. Shutdown Instructions

```powershell
powershell -ExecutionPolicy Bypass -File start_all.ps1 -Stop
```

Verify ports `8790–8793` are no longer listening.

## 21. Troubleshooting

- **`127.0.0.1:8790` refuses connection:** Standalone TrueForge `v0.188.0` binds IPv6 `localhost` on Windows; use `http://localhost:8790`.
- **Groq model wraps `list_tools` inside `call_tool`:** Switch to `google-gemini/gemini-3-6-flash` (see Section 3).
- **`HTTP 429` during investigation:** Run dynamic sub-agents sequentially (1 at a time), wait for the sliding window to clear, and **never** auto-retry `apply_fix`.
- **TrueForge blocked from calling loopback MCP:** Ensure `OUTBOUND_URL_ALLOWED_HOSTS='["127.0.0.1","localhost"]'` is set in TrueForge's environment.
- **`TransportSecurityError` on `http://localhost:8790`:** `PRODUCTION_MODE=1` enforces HTTPS; use `PRODUCTION_MODE=0` / `AEGIS_ENV=development` for local loopback adapter clients.

## 22. Windows-Specific Considerations

- Native TrueForge local sandboxing is unavailable on Windows (`win32`); keep `sandbox: { "enabled": false, "file_downloads": false }` in both `config/trueforge/agent_manifest.json` and `scripts/dev/update_agent_manifest.py`.
- Use PowerShell 5.1 syntax (`;` instead of `&&`) and `npx.cmd`.

## 23. Security Precautions

- Never commit `.env`, API keys, Bearer tokens, `APPROVAL_SIGNING_SECRET`, or `AEGIS_DATA_ENCRYPTION_KEY`.
- Rotate any key accidentally pasted into chat or logs.
- Keep MCP servers bound strictly to `127.0.0.1`.
- Never disable `ENFORCE_VALIDATION`, `ENFORCE_APPROVAL`, or `require_approval_for_tools: ["apply_fix"]`.

## 24. Known Limitations

- **Simulated only:** All telemetry and remediation run against synthetic scenario state.
- **Not deployed on Railway:** TrueForge is local-only; the hosted Railway app runs the Python reference pipeline.
- **Native Memory disabled:** Requires an external Zep provider key (`memory.enabled: false`; Python `MemoryStore` is separate).
- **Native Skills table empty:** `0` rows in TrueForge's `skill` table; `runbooks/SKILL_*.md` are served via `incident-intel:get_runbook`.
- **Windows Sandbox disabled:** `sandbox.enabled: false`.
- **Free-tier Gemini limits:** `5 RPM` and occasional upstream `Headers Timeout Error` can interrupt unpaced runs.
