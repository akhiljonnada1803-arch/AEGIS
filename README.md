# AEGIS — Autonomous Incident Response Agent

**Team:** Crusaders | **Track:** Agentic AI & Automation (Web2) | Built on TrueForge

> [!NOTE]
> Autonomous on-call first responder built for the **Code Relay 5.0** hackathon (IIT Bhubaneswar). All telemetry, logs, metrics, deploys, and execution actions are **simulated**. No real cloud or production infrastructure is altered.

AEGIS investigates alerts, queries multi-source telemetry in parallel, isolates root causes with deterministic temporal and pattern guardrails, recalls past incident resolutions, and enforces mandatory human approval before taking simulated remediation action.

---

## Core Workflow

`Alert Ingestion` $\rightarrow$ `Parallel Telemetry Gathering` $\rightarrow$ `Root Cause Analysis & Sandbox Guardrail` $\rightarrow$ `Human Approval Decision` $\rightarrow$ `Simulated Remediation & Post-Fix Verification`

AEGIS provides three integrated layers:
- **Python Reference Pipeline (`main.py`, `agents/`):** Deterministic engine and test harness running parallel analysts (`ThreadPoolExecutor`), hypothesis scoring (`EvidenceFusion`), local sandbox guardrails, and explicit human approval checkpoints.
- **TrueForge Platform Agent:** Autonomous LLM-driven agent (`google-gemini/gemini-3-1-flash-lite`) querying live MCP tools over HTTP/SSE, calling `validate_proposal`, and pausing at TrueForge's native `apply_fix` approval gate.
- **Operations Command Center (`gateway/app.py` + `frontend/`):** FastAPI gateway (`:8088`) serving a React + Vite + TypeScript + Zustand + React Three Fiber command center with:
  - Cookie + CSRF operator authentication (`/login`) and production fail-closed startup.
  - 3-column Overview dashboard with an interactive **Radial Hub-and-Spoke Topology** (`2D Radial` + `3D View`), incident ticker, service status bar, cost telemetry, and pending approvals rail.
  - Incident Registry, Investigation Workspace, Human Approval Center (confirmation modal + single-use HMAC-SHA256 approval tokens), Trigger notification modal, Durable Timeline + real-time SSE stream, and Health/Audit verification.

---

## AEGIS v2 Security, Persistence & Cost Controls

- **Operator Auth & Origin Security (`security/operator_auth.py`):** HttpOnly `SameSite=Strict` session cookies, double-submit CSRF tokens, login throttling, canonical `AEGIS_PUBLIC_URL` origin normalization, and trusted reverse-proxy `X-Forwarded-Proto` handling.
- **Approval & Execution Integrity (`apply_fix_server.py`, `state.py`, `outcome_model.py`):** HMAC-SHA256 approval tokens, canonical action-payload hashing, single-use SQLite WAL consumption (`consumed_approvals.db`), execution-time precondition checks, and atomic synthetic state transitions.
- **Encryption & Auditability (`security/`, `storage/`):** `AES-256-GCM` envelope encryption (`AEGIS_DATA_ENCRYPTION_KEY != APPROVAL_SIGNING_SECRET`), SHA-256 hash-chained audit records, and secret/PII redaction.
- **Cost Intelligence (`cost_intelligence/`, `storage/budget_store.py`):** Atomic SQLite WAL budget reservations (`per_incident_usd`, monthly `monthly_usd`, `max_llm_calls`) with safe escalation (`TIER_3_HUMAN_ESCALATION`) on cap exhaustion.

---

## Architecture Overview

```mermaid
flowchart TD
    subgraph TF_RUNTIME["TrueForge Agent Platform (Port 8790)"]
        TF_AGENT["TrueForge Agent Manifest\n(google-gemini/gemini-3-1-flash-lite)"]
        TF_GATE["Runtime Approval Gate\n(require_approval_for_tools: apply_fix)"]
    end

    subgraph MCP_SSE_TIER["MCP Servers (SSE on 127.0.0.1)"]
        S1["incident-evidence :8791\nsearch_logs, query_metrics, get_deploy_history"]
        S2["incident-actions :8792\napply_fix (Bearer token auth required)"]
        S3["incident-intel :8793\nrecall, runbook, validate_proposal, rank_root_causes, verify_fix"]
    end

    subgraph GATEWAY_UI["Command Center (Port 8088 / Vite :5173)"]
        GW["FastAPI Gateway (gateway/app.py)\nAuth, CSRF, SSE EventBus, SQLite WAL"]
        UI["React + TypeScript Command Center\nOverview, Incidents, Investigate, Approvals, Health"]
    end

    TF_AGENT --> S1
    TF_AGENT --> S3
    TF_AGENT --> TF_GATE
    TF_GATE -->|"Approved + Bearer Header"| S2
    UI -->|"Same-Origin /api + Cookies"| GW
    GW --> S1
    GW --> S2
    GW --> S3
```

---

## Incident Scenarios Reference

AEGIS includes structured simulated incident scenarios under `data/incidents/`:

| Incident ID | Target Service | Scenario Directory | Failure Description & Root Cause | Expected Remediation Action |
|---|---|---|---|---|
| `IR-001` | `registration-api` | `db_conn_leak` | Config change CFG-204 reduced DB connection pool capacity under load | `revert_config` (CFG-204) |
| `IR-002` | `registration-api` | `db_conn_leak_repeat` | Repeat pool exhaustion incident recalling historical operator constraint | `revert_config` (CFG-211) |
| `IR-003` | `checkout-api` | `bad_deploy` | Defective deployment DEPLOY-087 throwing 5xx errors | `rollback_deploy` (DEPLOY-087) |
| `IR-004` | `notification-service` | `memory_leak` | Memory leak causing progressive heap exhaustion and OOM alerts | `restart_service` |
| `IR-005` | `checkout-api` | `decoy_deploy` | Code bug in DEPLOY-092 with decoy config CFG-218 (temporal guardrail drill) | `rollback_deploy` (DEPLOY-092) |
| `IR-006` | `registration-api` | `retry_path` | Downstream connection contention / retry storm | `restart_service` (or escalate on reject) |

---

## Prerequisites & Local Quickstart

- **Python:** $\ge 3.10$ (`pip install -r requirements.txt`)
- **Node.js:** $\ge 20$ (`cd frontend && npm ci`)
- **TrueForge (optional, for `trueforge` mode):** Setup details in [`docs/SETUP_TRUEFORGE.md`](docs/SETUP_TRUEFORGE.md).

### 1. Configure `.env`
```powershell
Copy-Item .env.example .env
```
Populate `AEGIS_OPERATOR_USERNAME`, `AEGIS_OPERATOR_PASSWORD` (14+ characters), `AEGIS_DATA_ENCRYPTION_KEY`, `APPROVAL_SIGNING_SECRET`, and the MCP tokens (`EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`).

### 2. Run Deterministic Offline CLI Demo
```bash
python main.py --incident db_conn_leak --demo
```

### 3. Run the Command Center Locally
```powershell
# Optional: start MCP SSE servers + TrueForge (8790-8793)
powershell -ExecutionPolicy Bypass -File start_all.ps1

# Start FastAPI Gateway (port 8088)
python -m uvicorn gateway.app:app --host 127.0.0.1 --port 8088

# Optional hot-reload dev server (port 5173, proxies /api -> 8088)
Set-Location frontend
npm run dev -- --host 127.0.0.1 --port 5173
```
Open `http://127.0.0.1:8088/login` (or `http://127.0.0.1:5173/` in dev) to sign in.

---

## Railway Deployment

The repository includes [`Dockerfile`](Dockerfile), [`start_railway.sh`](start_railway.sh), and [`railway.toml`](railway.toml) for single-container deployment on Railway:
- Builds `frontend/dist` with Node 20 and serves both the UI and `/api/*` from FastAPI.
- Starts the 3 loopback MCP SSE servers (`8791`, `8792`, `8793`) and runs `uvicorn` with `--proxy-headers` restricted to trusted private ingress CIDRs (`FORWARDED_ALLOW_IPS`).
- Healthcheck endpoint: `/api/health/live`.

**Required Railway Variables:**
- `AEGIS_OPERATOR_USERNAME` & `AEGIS_OPERATOR_PASSWORD` *(14+ chars)*
- `AEGIS_PUBLIC_URL` *(e.g. `https://<your-app>.up.railway.app`)*
- `AEGIS_DATA_ENCRYPTION_KEY` & `APPROVAL_SIGNING_SECRET` *(distinct keys)*
- `EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`
- `AEGIS_EXECUTION_MODE=stdio` *(recommended on Railway unless TrueForge is also running)*
- `AEGIS_ENV=production`

---

## Verification Tests

```powershell
# Full backend pytest suite (393 passed, 2 skipped)
python -m pytest -q

# Frontend typecheck, Vitest (4 files / 25 passed), and production build
Set-Location frontend
npx tsc --noEmit
npm test
npm run build
```

---

## Documentation & Known Limitations

- **[Gateway API Reference](AEGIS_API_REFERENCE.md)** | **[System Architecture](AEGIS_SYSTEM_ARCHITECTURE.md)** | **[Security Architecture](AEGIS_SECURITY_ARCHITECTURE.md)** | **[Backup & Recovery Runbook](docs/BACKUP_AND_RECOVERY_RUNBOOK.md)**
- **Simulated Scope:** All telemetry, state transitions (`applied_fixes.jsonl`, `applied_fixes.state.json`), and verification outcomes are simulated for safe hackathon evaluation.
- **Process-Local SSE & Loopback MCP:** SSE `EventBus` history is in-memory per gateway worker; MCP servers bind strictly to `127.0.0.1`.
