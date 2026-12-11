# TrueForge Agent Platform Setup & Reproducibility Guide

This guide details the exact steps and commands required to install, configure, and run the **TrueForge Agent Platform** (`@truefoundry/trueforge`) with the **AEGIS FastAPI Gateway** on local loopback.

---

## 1. Prerequisites & Dependencies

1. **Node.js**: $\ge 22.14.0$ and `npm` installed (`node --version`).
2. **Python**: $\ge 3.10$ with dependencies installed:
   ```bash
   python -m pip install -r requirements.txt
   ```
3. **Frontend Build** (required when serving the UI from the FastAPI Gateway):
   ```bash
   cd frontend && npm ci && npm run build && cd ..
   ```
4. **Optional SDK / Approval Gate Harness**:
   ```bash
   npm install
   ```

---

## 2. Environment & Credential Configuration

Copy `.env.example` to `.env` and populate genuine values (never commit `.env` or real secrets):

- **Required Gateway & MCP Secrets:**
  - `EVIDENCE_MCP_TOKEN`
  - `ACTIONS_MCP_TOKEN`
  - `INTEL_MCP_TOKEN`
  - `APPROVAL_SIGNING_SECRET`
  - `AEGIS_OPERATOR_USERNAME` / `AEGIS_OPERATOR_PASSWORD` (14+ characters)
  - `AEGIS_DATA_ENCRYPTION_KEY` (32-byte base64 key when `AEGIS_ENCRYPT_AT_REST=1` or `PRODUCTION_MODE=1`)
- **Required TrueForge & Gemini Variables:**
  - `AEGIS_EXECUTION_MODE=trueforge`
  - `TRUEFORGE_URL=http://127.0.0.1:8790`
  - `ACTIONS_MCP_SSE_URL=http://127.0.0.1:8792/sse`
  - `GEMINI_API_KEY=<your Google AI Studio API key>`
- **Production Mode Only:**
  - `AEGIS_ENV=production`, `PRODUCTION_MODE=1`, `AEGIS_ENCRYPT_AT_REST=1`
  - `AEGIS_PUBLIC_URL=https://<your-public-domain>` (HTTPS mandatory)
  - `AEGIS_ALLOW_LOOPBACK_INTERNAL_HTTP=1` (permits internal loopback HTTP to `127.0.0.1` / `localhost` only; never relaxes `AEGIS_PUBLIC_URL`)

---

## 3. Clean-Install Startup Procedure

### Step 1 — Start Local SSE MCP Servers (`8791`, `8792`, `8793`)

On **Windows (PowerShell)**:
```powershell
powershell -ExecutionPolicy Bypass -File start_mcp_servers.ps1
```

On **Linux / macOS (Bash)** (run in separate terminals or background):
```bash
export ENFORCE_VALIDATION=1
export ENFORCE_APPROVAL=1
python evidence_mcp_server.py sse 8791
python apply_fix_server.py sse 8792
python incident_intel_server.py sse 8793
```

### Step 2 — Start TrueForge (`127.0.0.1:8790`)

By default, TrueForge blocks outbound connections to loopback addresses to prevent SSRF. Start TrueForge with `OUTBOUND_URL_ALLOWED_HOSTS` and **without** Gateway secrets in its process environment:

**PowerShell:**
```powershell
$env:OUTBOUND_URL_ALLOWED_HOSTS = '["127.0.0.1","localhost"]'
$env:PORT = "8790"
npx @truefoundry/trueforge --port 8790
```

**Bash / Linux:**
```bash
export OUTBOUND_URL_ALLOWED_HOSTS='["127.0.0.1","localhost"]'
PORT=8790 HOST=127.0.0.1 STANDALONE=true npx @truefoundry/trueforge --port 8790
```

Verify TrueForge health:
```bash
curl http://127.0.0.1:8790/healthz
```
*(Expected: `200` with `{"status":"ok","version":"..."}`.)*

### Step 3 — Bootstrap Gemini Provider, MCP Servers, and Agent

Run the idempotent bootstrap script to register the `google-gemini` provider (`gemini-3-1-flash-lite`), register all three SSE MCP servers via `PUT /api/v1/settings/mcp-servers`, and create or update `incident-orchestrator`:

```bash
python scripts/deploy/bootstrap_trueforge.py
```

#### What `bootstrap_trueforge.py` does (First-Time Creation vs. Update)
1. **Model Provider (`PUT /api/v1/settings/model-providers`):** Registers `type: "google-gemini"` with `GEMINI_API_KEY` and model `gemini-3-1-flash-lite` (`gemini-3.1-flash-lite-preview`). Note: `@truefoundry/trueforge` `v0.188.0` does **not** load `GEMINI_API_KEY` from process env automatically; it must be registered via this API or the TrueForge UI.
2. **MCP Servers (`PUT /api/v1/settings/mcp-servers`):** Idempotently registers `incident-evidence` (`:8791/sse`), `incident-actions` (`:8792/sse`), and `incident-intel` (`:8793/sse`) with `auth.type: "header"` and `Authorization: Bearer <token>`.
3. **Agent (`incident-orchestrator`):**
   - Queries `GET /api/v1/agents?agent_name=incident-orchestrator`.
   - **First-time install (absent):** Sends `POST /api/v1/agents` with `config/trueforge/agent_manifest.json` (preserving `require_approval_for_tools: ["apply_fix"]` and `sandbox.enabled: false`).
   - **Existing install (present):** Sends `PUT /api/v1/agents/{agent_id}` to update the manifest in-place.
   - *(If you only want to update an already-created agent manifest during development, you can also run `python scripts/dev/update_agent_manifest.py`.)*

### Step 4 — Start the AEGIS FastAPI Gateway in TrueForge Mode

**PowerShell:**
```powershell
$env:AEGIS_EXECUTION_MODE = "trueforge"
$env:TRUEFORGE_URL = "http://127.0.0.1:8790"
$env:ACTIONS_MCP_SSE_URL = "http://127.0.0.1:8792/sse"
python -m uvicorn gateway.app:app --host 127.0.0.1 --port 8088
```

**Bash / Linux:**
```bash
export AEGIS_EXECUTION_MODE=trueforge
export TRUEFORGE_URL=http://127.0.0.1:8790
export ACTIONS_MCP_SSE_URL=http://127.0.0.1:8792/sse
uvicorn gateway.app:app --host 127.0.0.1 --port 8088
```

Verify Gateway health and execution mode:
```bash
curl http://127.0.0.1:8088/api/health
```
Confirm `"execution_mode": "trueforge"` and all MCP/TrueForge checks report healthy.

---

## 4. Verification

1. **Automated Unit & Security Suite:**
   ```bash
   python -m pytest -q tests/test_trueforge_bridge.py tests/test_trueforge_railway_deploy.py tests/security_tests/
   ```
2. **TrueForge Approval Gate Harness (requires live TrueForge + Gemini + MCP servers):**
   ```bash
   npx tsx tests/approval/check_gate.ts approve --auto --scenario decoy_deploy
   ```

---

## 5. Troubleshooting

- **Gateway runs `stdio` instead of TrueForge:** Confirm `AEGIS_EXECUTION_MODE=trueforge` is exported in the Gateway process (`AEGIS_ORCHESTRATOR_MODE` is not read by `get_execution_mode()`).
- **`update_agent_manifest.py` fails with `Could not find agent with name 'incident-orchestrator'`:** On a fresh database, run `python scripts/deploy/bootstrap_trueforge.py` first so `POST /api/v1/agents` creates the agent.
- **Production startup fails with `TransportSecurityError` on `127.0.0.1`:** Set `AEGIS_ALLOW_LOOPBACK_INTERNAL_HTTP=1` for internal loopback services, and ensure `AEGIS_PUBLIC_URL` is set to an `https://` URL.
- **TrueForge cannot reach local MCP servers (`SSRF` / blocked host):** Ensure `OUTBOUND_URL_ALLOWED_HOSTS='["127.0.0.1","localhost"]'` is set in TrueForge's environment before starting it.
- **Windows sandbox errors:** Keep `sandbox.enabled: false` in `config/trueforge/agent_manifest.json`; native TrueForge sandboxing is not supported on Windows.
