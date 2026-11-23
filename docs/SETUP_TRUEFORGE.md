# TrueForge Agent Platform Setup & Reproducibility Guide

This guide details the exact steps and commands required to set up the **TrueForge Agent Platform** (`@truefoundry/trueforge`) and reproduce the AEGIS live agent environment on local loopback.

---

## 1. Prerequisites & Dependencies

1. **Node.js**: $\ge 22.14$ and `npm` installed.
2. **Python**: $\ge 3.10$ with dependencies installed (`pip install -r requirements.txt`).
3. **Repository Dependencies**:
   Install the TrueForge TypeScript SDK and test runner dependencies:
   ```bash
   npm install
   ```
   *(Verified: installs `@truefoundry/trueforge-sdk` and enables `npx tsx` execution).*

---

## 2. Gemini API Key Configuration

The TrueForge cloud orchestrator uses `google-gemini/gemini-3-1-flash-lite`.

### Option A: Via TrueForge UI (Recommended)
1. Open the TrueForge UI in your browser: `http://127.0.0.1:8790`.
2. Navigate to **Settings** $\rightarrow$ **Model Providers** $\rightarrow$ **Google Gemini**.
3. Enter your Gemini API key from Google AI Studio and save.

### Option B: Via Environment Variable
Set the environment variable in your terminal session before launching TrueForge:
- **PowerShell**:
  ```powershell
  $env:GEMINI_API_KEY = "your-gemini-api-key"
  ```
- **Bash / Linux**:
  ```bash
  export GEMINI_API_KEY="your-gemini-api-key"
  ```
*(Note: Loading provider keys directly via environment variable without first configuring in the UI is marked as **not verified**; entering the key via the TrueForge UI is the verified method).*

---

## 3. Starting TrueForge with Loopback Outbound Access

By default, TrueForge restricts outbound tool connections to prevent SSRF against loopback addresses. To permit connections to local MCP servers on ports 8791, 8792, and 8793, TrueForge must be started with `OUTBOUND_URL_ALLOWED_HOSTS`:

### PowerShell:
```powershell
$env:OUTBOUND_URL_ALLOWED_HOSTS = '["127.0.0.1","localhost"]'
npx @truefoundry/trueforge
```

### Bash / Linux:
```bash
export OUTBOUND_URL_ALLOWED_HOSTS='["127.0.0.1","localhost"]'
npx @truefoundry/trueforge
```

TrueForge will start and listen on `http://127.0.0.1:8790`. Verify health with:
- **PowerShell**:
  ```powershell
  Invoke-RestMethod -Uri "http://127.0.0.1:8790/api/v1/agents" -Method Get
  ```
- **Bash / Linux**:
  ```bash
  curl http://127.0.0.1:8790/api/v1/agents
  ```
*(Verified: returns HTTP 200 with list of agents).*

---

## 4. Starting Local MCP Servers

Before registering tools with TrueForge, ensure the three MCP servers are running and healthy on their respective ports:
- **incident-evidence** on port 8791 (SSE, telemetry tools)
- **incident-actions** on port 8792 (SSE, Bearer token auth required, `ENFORCE_VALIDATION=1`)
- **incident-intel** on port 8793 (SSE, Bearer token auth required, `ENFORCE_VALIDATION=1`)

### Server-Side Validation Enforcement (`ENFORCE_VALIDATION`)
- When `ENFORCE_VALIDATION=1` is set in the environment, `apply_fix` enforces that every remediation proposal has been validated by `validate_proposal` with status `passed` or `warning` within the last 10 minutes.
- `validate_proposal` on `incident-intel` records successful validations (with SHA-256 hash of `action|target|change_id`, UTC timestamp, and status) to `validations.jsonl` (configurable via `VALIDATIONS_PATH`, gitignored).
- If `apply_fix` is invoked without a matching validation within 600s, it refuses execution with a structured rejection (`status: "rejected"`, `error: "validation_required"`), leaving `applied_fixes.jsonl` unwritten.
- When `ENFORCE_VALIDATION` is unset or 0, existing behaviour is preserved (no rejection, no log required).

Start all three servers via PowerShell (which automatically configures `ENFORCE_VALIDATION=1`):
```powershell
powershell -ExecutionPolicy Bypass -File start_mcp_servers.ps1
```
Or start each server individually:
```bash
# Terminal 1: Evidence (SSE port 8791)
python evidence_mcp_server.py sse 8791

# Terminal 2: Actions (SSE port 8792, requires ACTIONS_MCP_TOKEN in .env and ENFORCE_VALIDATION=1)
export ENFORCE_VALIDATION=1
export VALIDATIONS_PATH=validations.jsonl
python apply_fix_server.py sse 8792

# Terminal 3: Intel (SSE port 8793, requires INTEL_MCP_TOKEN in .env and ENFORCE_VALIDATION=1)
export ENFORCE_VALIDATION=1
export VALIDATIONS_PATH=validations.jsonl
python incident_intel_server.py sse 8793
```

---

## 5. Registering MCP Servers in TrueForge

Reference configuration: `config/trueforge/mcp_servers.example.json`.

In the TrueForge UI (**MCP Servers** tab $\rightarrow$ **Add Server**), or via API:

1. **`incident-evidence`**:
   - **URL**: `http://127.0.0.1:8791/sse`
   - **Auth Type**: None
2. **`incident-actions`**:
   - **URL**: `http://127.0.0.1:8792/sse`
   - **Auth Type**: Header
   - **Header Name**: `Authorization`
   - **Header Value**: `Bearer <your_ACTIONS_MCP_TOKEN_from_env>`
3. **`incident-intel`**:
   - **URL**: `http://127.0.0.1:8793/sse`
   - **Auth Type**: Header
   - **Header Name**: `Authorization`
   - **Header Value**: `Bearer <your_INTEL_MCP_TOKEN_from_env>`

*(Verified: `GET http://127.0.0.1:8790/api/v1/mcp-servers` reports all 3 servers registered and authenticated).*

---

## 6. Creating or Updating the Incident Response Agent

The agent manifest specification is exported in `config/trueforge/agent_manifest.json`.

### Updating the Existing Agent
To update an existing agent manifest in-place with instructions, model (`google-gemini/gemini-3-1-flash-lite`), tools, and mandatory tool approval (`require_approval_for_tools: ["apply_fix"]`), run the helper script:
```bash
python scripts/dev/update_agent_manifest.py
```
*(Verified: `scripts/dev/update_agent_manifest.py` makes a `PUT` request to `http://127.0.0.1:8790/api/v1/agents/{agent_id}` and returns HTTP 200 with the active manifest).*

### Creating a New Agent from Scratch
To create a fresh agent using the manifest template:
1. Copy `config/trueforge/agent_manifest.json`.
2. Send a `POST` request to `http://127.0.0.1:8790/api/v1/agents`:
- **PowerShell**:
  ```powershell
  Invoke-RestMethod -Uri "http://127.0.0.1:8790/api/v1/agents" -Method Post -ContentType "application/json" -InFile "config\trueforge\agent_manifest.json"
  ```
- **Bash / Linux**:
  ```bash
  curl -X POST http://127.0.0.1:8790/api/v1/agents \
    -H "Content-Type: application/json" \
    -d @config/trueforge/agent_manifest.json
  ```
*(Note: Creating a new agent purely via raw `curl POST` without previous UI project initialization is marked as **not verified**; updating an existing agent via `scripts/dev/update_agent_manifest.py` is fully verified).*

---

## 7. Verification

Verify the entire setup by checking the automated TrueForge approval gate test harness:
```bash
npx tsx tests/approval/check_gate.ts approve --auto --scenario decoy_deploy
```
*(Verified: triggers turn on port 8790, detects `tool.approval_required` on `apply_fix`, approves, and verifies execution).*

