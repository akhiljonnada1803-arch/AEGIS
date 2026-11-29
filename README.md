# AEGIS — Autonomous Incident Response Agent

**Team:** Crusaders | **Track:** Agentic AI & Automation (Web2) | Built on TrueForge

> [!NOTE]
> Autonomous on-call first responder built for the **Code Relay 5.0** hackathon. All telemetry, logs, metrics, deploys, and execution actions are **simulated**. No real cloud or production infrastructure is altered.

AEGIS is an automated incident response system that investigates alerts, queries multi-source telemetry in parallel, isolates root causes with deterministic temporal and pattern guardrails, recalls past incident resolutions, and enforces mandatory human approval before taking remediation action.

---

## Core Workflow

`Alert Ingestion` $\rightarrow$ `Parallel Telemetry Gathering` $\rightarrow$ `Root Cause Analysis & Sandbox Guardrail` $\rightarrow$ `Human Approval Decision` $\rightarrow$ `Simulated Remediation & Post-Fix Verification`

AEGIS provides three integrated layers:
- **Python Reference Pipeline**: An offline, deterministic reference engine and test harness. It runs specialized analysts in parallel threads (`ThreadPoolExecutor`), scores and ranks candidate hypotheses, validates proposals via local sandbox subprocesses, and enforces an explicit human approval callback before dispatching actions.
- **TrueForge Platform Agent**: An autonomous LLM-driven agent powered by `google-gemini/gemini-3-1-flash-lite`. It queries live tools over standard MCP (SSE), calls `validate_proposal` on the intelligence server, and is suspended at runtime by TrueForge's native tool approval gate whenever `apply_fix` is invoked.
- **Operations Command Center (Dashboard v2)**: A unified FastAPI gateway (`gateway/app.py` on port `8088`) serving a React + Vite + TypeScript + Zustand + React Three Fiber (2D/3D) command center with real-time SSE streaming (`Last-Event-ID` replay), incident stage visualization, server-enforced approval decisions, cost telemetry, and security status.

---

## AEGIS v2 Architecture: Privacy, Cost Intelligence & SOLID Modularity

- **Privacy & Encryption (`security/`, `storage/`)**:
  - `PrivacyGateway` (`DataClassifier`, `SecretDetector`, `PIIDetector`, `EvidenceSanitizer`, `OutboundDataPolicy`) classifies data (`PUBLIC`, `INTERNAL`, `CONFIDENTIAL`, `RESTRICTED`), redacts secrets/PII, enforces allowlists, and fails closed on policy violations.
  - `KeyManager` & `EncryptionManager` provide `AES-256-GCM` envelope encryption (`KEK`/`DEK`), enforce key separation (`AEGIS_DATA_ENCRYPTION_KEY != APPROVAL_SIGNING_SECRET`), and support tamper-evident SHA-256 hash-chained records (`AuditChain`, `EncryptedRecordStore`).
- **Cost Intelligence (`cost_intelligence/`)**:
  - `PricingRegistry`, `CostTracker`, `BudgetController`, and deterministic-first `ModelRouter` track token/tool usage and escalate safely (`TIER_3_HUMAN_ESCALATION`) when budgets or LLM call caps are reached.
- **SOLID & Protocol Interfaces (`core/interfaces/`, `gateway/services/`)**:
  - Structural `Protocol` contracts (`MCPClientProtocol`, `MemoryRepositoryProtocol`, `CostRecorderProtocol`, `PrivacyGatewayProtocol`) decouple `IncidentOrchestrator` from concrete implementations.
  - `TopologyProvider` and `DependencyHealthService` isolate topology, dependency health, and security status from `GatewayController`.
  - Gateway endpoints: `/api/health`, `/api/topology`, `/api/incidents`, `/api/incidents/trigger`, `/api/approvals`, `/api/approvals/{id}/decision`, `/api/events`, `/api/memory`, `/api/ledger`, `/api/cost/summary`, `/api/cost/incidents/{id}`, `/api/security/status`.

---

## Architecture Overview

```mermaid
flowchart TD
    subgraph TF_RUNTIME["TrueForge Agent Platform (Port 8790)"]
        TF_AGENT["TrueForge Agent Manifest\n(google-gemini/gemini-3-1-flash-lite)"]
        TF_GATE["Runtime Approval Gate\n(require_approval_for_tools: apply_fix)"]
        TF_PRELOAD["Preloaded Tool Schemas\n(Fewer exploratory list_tools roundtrips)"]
    end

    subgraph MCP_SSE_TIER["TrueForge MCP Servers (SSE on 127.0.0.1)"]
        S1["incident-evidence :8791\nsearch_logs, query_metrics, get_deploy_history"]
        S2["incident-actions :8792\napply_fix (Bearer token auth required)"]
        S3["incident-intel :8793\nrecall, runbook, validate_proposal, rank_root_causes, verify_fix"]
    end

    subgraph PY_PIPELINE["Deterministic Python Pipeline (CLI & Tests)"]
        PY_ORC["IncidentOrchestrator\n(agents/orchestrator.py)"]
        PY_COORD["InvestigationCoordinator\n(ThreadPoolExecutor)"]
        PY_FUSION["EvidenceFusion\n(Hypothesis Scoring)"]
        PY_MEM["MemoryStore\n(memory/memory.json live\nmemory/baseline_memory.json seed)"]
        PY_GATE["Orchestrator Callback & MCP Client Gate"]
    end

    subgraph PY_STDIO_TIER["Python MCP Subprocesses (stdio, no token auth)"]
        P_EVID["evidence_mcp_server.py (stdio)\nsearch_logs, query_metrics, get_deploy_history"]
        P_ACT["apply_fix_server.py (stdio)\napply_fix"]
    end

    TF_AGENT --> TF_PRELOAD
    TF_AGENT --> S1
    TF_AGENT --> S3
    TF_AGENT --> TF_GATE
    TF_GATE -->|"Approved + Bearer Header"| S2

    PY_ORC --> PY_MEM
    PY_ORC --> PY_COORD
    PY_COORD --> P_EVID
    PY_ORC --> PY_FUSION
    PY_ORC --> PY_GATE
    PY_GATE -->|"Approved (Client-side)"| P_ACT
```

### Communication & Transport Architecture

- **TrueForge Agent Path**: Connects to three long-running HTTP/SSE MCP servers on loopback ports:
  - Port 8791: `incident-evidence` (SSE, requires HTTP header `Authorization: Bearer <EVIDENCE_MCP_TOKEN>`)
  - Port 8792: `incident-actions` (SSE, requires HTTP header `Authorization: Bearer <ACTIONS_MCP_TOKEN>`)
  - Port 8793: `incident-intel` (SSE, requires HTTP header `Authorization: Bearer <INTEL_MCP_TOKEN>`)
- **Python Pipeline Path**: Spawns its own isolated local `stdio` subprocesses (`python evidence_mcp_server.py stdio` and `python apply_fix_server.py stdio`) via `mcp.client.stdio` as configured in `config/mcp_config.json`. **Bearer tokens do not apply to the Python path's stdio transport** (which trusts local caller execution); instead, the Python path enforces approval via its internal orchestrator callback and client-side gate (`MCPClientManager`).

---

## Safety Model: Defense-in-Depth per Path

Remediation safety is enforced by strict, isolated controls depending on the execution path. In both paths, every remediation (rollback, restart, scale-down, config change) goes through one tool, `apply_fix`. TrueForge pauses for a human decision; rejecting leaves the ledger untouched and the agent escalates. When `ENFORCE_VALIDATION=1` is set, `apply_fix` additionally enforces prior validation via `validate_proposal` within 10 minutes at the server layer.

| Defense Layer | Python Pipeline Path | TrueForge Platform Path |
|---|---|---|
| **Human Approval Gate** | Lifecycle pauses at `AWAITING_HUMAN_APPROVAL`; requires explicit callback approval ([`agents/orchestrator.py`](agents/orchestrator.py), `_run_approval_checkpoint`). | TrueForge suspends turn with `tool.approval_required`; resumes only upon human `allow` or `deny`. Rejecting leaves ledger untouched and agent escalates. |
| **Server authentication (token)** | Not applicable (runs isolated local stdio subprocesses without network ports). | Server enforces `Authorization: Bearer <ACTIONS_MCP_TOKEN>` header on loopback-only action server ([`apply_fix_server.py`](apply_fix_server.py), `BearerAuthMiddleware`). |
| **Deterministic Guardrails** | Subprocess checks (`onset_check.py`, `pattern_check.py`) evaluate proposals. | `validate_proposal` on port 8793 evaluates temporal causality and error patterns before the LLM calls `apply_fix`. Server-side validation enforcement (`ENFORCE_VALIDATION=1`) blocks unvalidated execution. |
| **Action & Target Allowlists** | Hard-coded action and target validation in [`agents/remediation_planner.py`](agents/remediation_planner.py). | Server-side allowlist in [`apply_fix_server.py`](apply_fix_server.py) rejects unlisted targets or commands. |

---

## Incident Scenarios Reference

AEGIS includes 6 structured incident scenarios under `data/incidents/`:

| Incident ID | Target Service | Scenario Directory | Failure Description & Root Cause | Expected Remediation Action |
|---|---|---|---|---|
| `IR-001` | `registration-api` | `db_conn_leak` | Config change CFG-204 reduced DB connection pool capacity under load | `revert_config` (CFG-204) |
| `IR-002` | `registration-api` | `db_conn_leak_repeat` | Repeat pool exhaustion incident recalling historical operator constraint | `revert_config` (CFG-211) |
| `IR-003` | `checkout-api` | `bad_deploy` | Defective deployment DEPLOY-087 throwing 5xx errors | `rollback_deploy` (DEPLOY-087) |
| `IR-004` | `notification-service` | `memory_leak` | Memory leak causing progressive heap exhaustion and OOM alerts | `restart_service` |
| `IR-005` | `checkout-api` | `decoy_deploy` | Code bug in DEPLOY-092 with decoy config CFG-218 (temporal guardrail drill) | `rollback_deploy` (DEPLOY-092) |
| `IR-006` | `registration-api` | `retry_path` | Downstream connection contention / retry storm | `restart_service` (or escalate on reject) |

---

## TrueForge Capabilities Exercised Today

- **Tool Approval Gate**: TrueForge intercepts calls to sensitive tools marked with `require_approval_for_tools: ["apply_fix"]`. The live turn suspends with `tool.approval_required`, displaying candidate parameters and awaiting human `allow` or `deny`.
- **Model Context Protocol (MCP)**: TrueForge registers and interacts with 3 loopback SSE servers (`incident-evidence`, `incident-actions`, `incident-intel`) over HTTP/SSE, discovering schemas dynamically.
- **Other Platform Features (Honest Assessment)**:
  - *Context Management (Compaction & Large Tool Response)*: Enabled in manifest configuration, but not actively stressed during demo runs because evidence tools return aggregated summaries rather than multi-megabyte log dumps.
  - *Generative UI / Dynamic Sub-Agents / Sandbox*: Enabled in TrueForge agent manifest, but not exercised in the core automated approval turn.
  - *Agent Memory*: Disabled in the TrueForge manifest (`"memory": {"enabled": false}`); incident memory recall is implemented and demonstrated via the `incident-intel` MCP tool (`recall_similar_incidents`) and the Python `MemoryStore`.

---

## Python Reference Pipeline

The Python pipeline is a deterministic, offline implementation serving as our validation testbed:
- **Parallel Evidence Gathering**: `InvestigationCoordinator` queries logs, metrics, and deployments concurrently using Python `ThreadPoolExecutor`.
- **Hypothesis Scoring**: `EvidenceFusion` matches telemetry against diagnostic templates for `db_conn_leak`, `bad_deploy`, and `memory_leak`.
- **Local Guardrails**: Validates timing and error patterns locally via subprocess calls to `onset_check.py` and `pattern_check.py`.
- **Human In The Loop**: Pauses CLI execution for `[A]pprove / [E]dit / [R]eject` inputs, preserving human authority.

---

## Prerequisites

- **Python**: $\ge 3.10$ (`pip install -r requirements.txt`)
- **Node.js**: $\ge 22.14$ (for TrueForge SDK and TypeScript test harness; run `npm install`)
- **WSL / Linux** (optional): Recommended for background daemon persistence with `start_mcp.sh`.
- **TrueForge Platform**: Installed locally via `npx @truefoundry/trueforge`. Full setup steps in [`docs/SETUP_TRUEFORGE.md`](docs/SETUP_TRUEFORGE.md).

---

## Quickstart Guide

> [!NOTE]
> The demonstration runner and state reset scripts are currently **PowerShell-only** (`.ps1`). If running on Linux/macOS or WSL, use `pwsh` or execute the Python commands directly.

### Step 0: Install Dependencies
```bash
python -m pip install -r requirements.txt
npm install
```

### Step 1: Reset Demo State to Clean Baseline
Restores `memory/baseline_memory.json` to `memory/memory.json` and ensures `applied_fixes.jsonl` is cleared:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\reset_demo_state.ps1
```

### Step 2: Configure Environment Tokens from Template
```powershell
Copy-Item .env.example .env
# Linux / macOS / WSL: cp .env.example .env
```
*(Tokens in `.env` are required for SSE MCP servers and TrueForge; the offline Python CLI uses stdio and runs without configured tokens).*

### Step 3: Run Deterministic Python Demo (Offline / Free-Tier Friendly)
Run the local pipeline without any LLM quota consumption or running servers:
```bash
python main.py --incident db_conn_leak --demo
```

### Step 4: Configure the Operator Account and Launch the Command Center (Port 8088)
Copy `.env.example` to `.env` and set a unique operator username and password (minimum 14 characters). Load the local environment into the PowerShell session before starting the gateway:
```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
Get-Content .env | ForEach-Object {
  if ($_ -match '^\s*([^#=]+)\s*=\s*(.*)\s*$') {
    [Environment]::SetEnvironmentVariable($matches[1].Trim(), $matches[2].Trim(), "Process")
  }
}
if ([string]::IsNullOrWhiteSpace($env:AEGIS_OPERATOR_USERNAME) -or
    [string]::IsNullOrWhiteSpace($env:AEGIS_OPERATOR_PASSWORD) -or
    $env:AEGIS_OPERATOR_PASSWORD -eq "replace_with_a_unique_14_plus_character_password") {
  throw "Configure AEGIS_OPERATOR_USERNAME and AEGIS_OPERATOR_PASSWORD in .env before starting the gateway."
}
$env:ENFORCE_VALIDATION="1"
python -m uvicorn gateway.app:app --host 127.0.0.1 --port 8088
```
Open `http://127.0.0.1:8088/command-center` to sign in to the protected React command center. The root URL remains the public landing page. For frontend hot reload, run `npm run dev` inside `frontend/` on port `5173`; the Vite proxy origin is allowed in development.

### Step 5: Boot MCP + TrueForge Services (For TrueForge / SSE Mode)
To launch all 3 MCP servers (8791, 8792, 8793) and TrueForge (8790):
```powershell
powershell -ExecutionPolicy Bypass -File start_all.ps1
```
*(For detailed TrueForge setup and manifest registration, refer to [`docs/SETUP_TRUEFORGE.md`](docs/SETUP_TRUEFORGE.md)).*

### Demonstration Guide

For the ordered live presentation sequence, free-tier rate limit failure plans, and spoken talk tracks, refer to **[`docs/DEMO.md`](docs/DEMO.md)**. Interactive demo execution:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1
```

---

## Running Verification Tests

The repository includes **120 Python tests** (orchestrator lifecycle, MCP integration, adversarial security, approval bridge, FastAPI gateway/SSE, privacy/encryption, and cost routing) plus **5 Frontend Vitest tests**:

```powershell
# Run all 120 Python unit, security, and gateway tests
$env:ENFORCE_VALIDATION="1"
python -m unittest discover -s tests -p "test_*.py"

# Run frontend typecheck, production build, and 5 Vitest tests
Set-Location frontend
npx tsc --noEmit
npm run build
npx vitest run
```

```bash
# Run automated TrueForge approval gate tests (requires running TrueForge on :8790)
npx tsx tests/approval/check_gate.ts approve --auto --scenario decoy_deploy
npx tsx tests/approval/check_gate.ts reject --auto --scenario decoy_deploy
npx tsx tests/approval/check_gate.ts no-bypass --auto --scenario decoy_deploy
```

---

## Evidence & Verification

For verifiable proof of all claims, raw test runs, and shell captures:
- **[Claims Register (`docs/CLAIMS.md`)](docs/CLAIMS.md)**: Exhaustive inventory of all project claims, verified status, and evidence anchors.
- **[Captured Shell Evidence (`docs/evidence/`)](docs/evidence/)**: Raw, unedited terminal transcripts with SHA-256 checksums from LLM-free demo runs.
- **[Demonstration Guide (`docs/DEMO.md`)](docs/DEMO.md)**: Step-by-step operator guide and presenter talk track.

---

## Known Limitations

1. **Simulation Model**: All remediation actions append to `applied_fixes.jsonl`; `verify_fix` reads a scripted simulated outcome model in `data/incidents/*/outcomes.json`.
2. **Deterministic Guardrail Scope & Enforcement Boundary**: Deterministic validation is shown by a direct `validate_proposal` call before `apply_fix`. On the TrueForge path, the agent calls `validate_proposal` before `apply_fix`. When `ENFORCE_VALIDATION=1` is set in the environment, the server enforces that `apply_fix` was preceded by a valid proposal check within 10 minutes, rejecting unvalidated calls with a structured error. Bare execution times are returned as `host_clock_recorded_at` to prevent model timeline hallucination.
   - *Enforcement Scope Note*: Server-side validation stops an autonomous model from skipping `validate_proposal` before calling `apply_fix`. It does not protect against someone who has local write access to `validations.jsonl` or who holds the server bearer token; it is designed to enforce model behavioral integrity in a local evaluation demo.
3. **Diagnostic Templates**: The Python pipeline diagnostic engine (`evidence_fusion.py`) defines hypothesis templates for three scenario families (`db_conn_leak`, `bad_deploy`, and `memory_leak`) and exposes them via `rank_root_causes`. For untemplated incident families (`decoy_deploy`, `retry_path`), it returns `templates_available: false` and the agent generates grounded candidate estimates directly.
4. **Investigation Windows**: The TrueForge evidence tool looks back 240 minutes; the Python deploy analyst uses 30 minutes and can miss slow-onset changes (known limitation, not a design choice).
5. **Loopback Binding**: MCP servers and TrueForge bind strictly to `127.0.0.1` and are not intended for unauthenticated public network exposure.
6. **Free-Tier Model Quotas & Measured Turn Cost**: The TrueForge agent runs on `google-gemini/gemini-3-1-flash-lite`. In measured stability runs, single-fix turns take 5–7 model calls and ~43–54k input tokens, while multi-stage re-plan turns take ~10 model calls and ~84–90k input tokens. The agent emits a structured incident brief before pausing at the approval gate, and a six-section final report after verification. Demo scripts enforce a 65-second cooldown between live turns. Verified in `docs/evidence/phase9/manifest.sha256`.
7. **Soak Test & Upstream Availability**: In soak testing (`scripts/dev/run_soak.py`), 4 of 4 completed runs achieved full brief and report completeness, mandatory approval pausing, and timeline grounding with zero unapproved executions. However, across all invocations, multiple attempts were interrupted by upstream Gemini API timeouts and 503 high-demand errors, under which the system failed safely with 0 ledger writes (never counting failed attempts as passes). Details and honest pass rates across all attempts in `docs/CLAIMS.md`.


## Operator Authentication (Command Center)

The FastAPI command center now requires a provisioned operator account for all operational API routes. Configure `AEGIS_OPERATOR_USERNAME`, a unique `AEGIS_OPERATOR_PASSWORD` (minimum 14 characters), and a persistent `AEGIS_AUTH_DB_PATH` in your local `.env` before signing in. Sessions use opaque HttpOnly cookies, SQLite-backed revocation, CSRF validation, and login throttling. Only the minimal `GET /api/health/live` liveness probe remains public; detailed health requires an operator session. See [Operator Authentication](docs/OPERATOR_AUTHENTICATION.md) for setup, credential rotation, and deployment requirements.

## Backend Startup, API Reference & Recovery

- **Environment Setup:** Copy [`.env.example`](.env.example) to `.env` and populate all required MCP tokens (`EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`), `APPROVAL_SIGNING_SECRET`, and `AEGIS_OPERATOR_*` credentials.
- **Starting Services:**
  - MCP Servers & TrueForge (`127.0.0.1:8790–8793`): run `.\start_all.ps1` (Windows) or `./start_mcp.sh` (Linux/WSL); startup scripts enforce token validation and strip operator credentials from MCP child processes.
  - FastAPI Gateway (`127.0.0.1:8088`): `python -m uvicorn gateway.app:app --host 127.0.0.1 --port 8088`.
- **Documentation:**
  - **[Gateway API Reference](AEGIS_API_REFERENCE.md)**: Complete endpoint inventory, auth/CSRF contract, TrueForge approval-bridge behavior, and frontend follow-up register.
  - **[Backup & Recovery Runbook](docs/BACKUP_AND_RECOVERY_RUNBOOK.md)**: SQLite online backups, encrypted JSONL verification, staged restore, cutover rollback, and monthly drill checklist.

) {
    [Environment]::SetEnvironmentVariable($matches[1].Trim(), $matches[2].Trim(), "Process")
  }
}
if ([string]::IsNullOrWhiteSpace($env:AEGIS_OPERATOR_USERNAME) -or
    [string]::IsNullOrWhiteSpace($env:AEGIS_OPERATOR_PASSWORD) -or
    $env:AEGIS_OPERATOR_PASSWORD -eq "replace_with_a_unique_14_plus_character_password") {
  throw "Configure AEGIS_OPERATOR_USERNAME and AEGIS_OPERATOR_PASSWORD in .env before starting the gateway."
}
$env:ENFORCE_VALIDATION="1"
python -m uvicorn gateway.app:app --host 127.0.0.1 --port 8088
```
Open `http://127.0.0.1:8088/command-center` to sign in to the protected React command center. The root URL remains the public landing page. For frontend hot reload, run `npm run dev` inside `frontend/` on port `5173`; the Vite proxy origin is allowed in development.

### Step 5: Boot MCP + TrueForge Services (For TrueForge / SSE Mode)
To launch all 3 MCP servers (8791, 8792, 8793) and TrueForge (8790):
```powershell
powershell -ExecutionPolicy Bypass -File start_all.ps1
```
*(For detailed TrueForge setup and manifest registration, refer to [`docs/SETUP_TRUEFORGE.md`](docs/SETUP_TRUEFORGE.md)).*

### Demonstration Guide

For the ordered live presentation sequence, free-tier rate limit failure plans, and spoken talk tracks, refer to **[`docs/DEMO.md`](docs/DEMO.md)**. Interactive demo execution:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1
```

---

## Running Verification Tests

The repository includes **120 Python tests** (orchestrator lifecycle, MCP integration, adversarial security, approval bridge, FastAPI gateway/SSE, privacy/encryption, and cost routing) plus **5 Frontend Vitest tests**:

```powershell
# Run all 120 Python unit, security, and gateway tests
$env:ENFORCE_VALIDATION="1"
python -m unittest discover -s tests -p "test_*.py"

# Run frontend typecheck, production build, and 5 Vitest tests
Set-Location frontend
npx tsc --noEmit
npm run build
npx vitest run
```

```bash
# Run automated TrueForge approval gate tests (requires running TrueForge on :8790)
npx tsx tests/approval/check_gate.ts approve --auto --scenario decoy_deploy
npx tsx tests/approval/check_gate.ts reject --auto --scenario decoy_deploy
npx tsx tests/approval/check_gate.ts no-bypass --auto --scenario decoy_deploy
```

---

## Evidence & Verification

For verifiable proof of all claims, raw test runs, and shell captures:
- **[Claims Register (`docs/CLAIMS.md`)](docs/CLAIMS.md)**: Exhaustive inventory of all project claims, verified status, and evidence anchors.
- **[Captured Shell Evidence (`docs/evidence/`)](docs/evidence/)**: Raw, unedited terminal transcripts with SHA-256 checksums from LLM-free demo runs.
- **[Demonstration Guide (`docs/DEMO.md`)](docs/DEMO.md)**: Step-by-step operator guide and presenter talk track.

---

## Known Limitations

1. **Simulation Model**: All remediation actions append to `applied_fixes.jsonl`; `verify_fix` reads a scripted simulated outcome model in `data/incidents/*/outcomes.json`.
2. **Deterministic Guardrail Scope & Enforcement Boundary**: Deterministic validation is shown by a direct `validate_proposal` call before `apply_fix`. On the TrueForge path, the agent calls `validate_proposal` before `apply_fix`. When `ENFORCE_VALIDATION=1` is set in the environment, the server enforces that `apply_fix` was preceded by a valid proposal check within 10 minutes, rejecting unvalidated calls with a structured error. Bare execution times are returned as `host_clock_recorded_at` to prevent model timeline hallucination.
   - *Enforcement Scope Note*: Server-side validation stops an autonomous model from skipping `validate_proposal` before calling `apply_fix`. It does not protect against someone who has local write access to `validations.jsonl` or who holds the server bearer token; it is designed to enforce model behavioral integrity in a local evaluation demo.
3. **Diagnostic Templates**: The Python pipeline diagnostic engine (`evidence_fusion.py`) defines hypothesis templates for three scenario families (`db_conn_leak`, `bad_deploy`, and `memory_leak`) and exposes them via `rank_root_causes`. For untemplated incident families (`decoy_deploy`, `retry_path`), it returns `templates_available: false` and the agent generates grounded candidate estimates directly.
4. **Investigation Windows**: The TrueForge evidence tool looks back 240 minutes; the Python deploy analyst uses 30 minutes and can miss slow-onset changes (known limitation, not a design choice).
5. **Loopback Binding**: MCP servers and TrueForge bind strictly to `127.0.0.1` and are not intended for unauthenticated public network exposure.
6. **Free-Tier Model Quotas & Measured Turn Cost**: The TrueForge agent runs on `google-gemini/gemini-3-1-flash-lite`. In measured stability runs, single-fix turns take 5–7 model calls and ~43–54k input tokens, while multi-stage re-plan turns take ~10 model calls and ~84–90k input tokens. The agent emits a structured incident brief before pausing at the approval gate, and a six-section final report after verification. Demo scripts enforce a 65-second cooldown between live turns. Verified in `docs/evidence/phase9/manifest.sha256`.
7. **Soak Test & Upstream Availability**: In soak testing (`scripts/dev/run_soak.py`), 4 of 4 completed runs achieved full brief and report completeness, mandatory approval pausing, and timeline grounding with zero unapproved executions. However, across all invocations, multiple attempts were interrupted by upstream Gemini API timeouts and 503 high-demand errors, under which the system failed safely with 0 ledger writes (never counting failed attempts as passes). Details and honest pass rates across all attempts in `docs/CLAIMS.md`.


## Operator Authentication (Command Center)

The FastAPI command center now requires a provisioned operator account for all operational API routes. Configure `AEGIS_OPERATOR_USERNAME`, a unique `AEGIS_OPERATOR_PASSWORD` (minimum 14 characters), and a persistent `AEGIS_AUTH_DB_PATH` in your local `.env` before signing in. Sessions use opaque HttpOnly cookies, SQLite-backed revocation, CSRF validation, and login throttling. Only the minimal `GET /api/health/live` liveness probe remains public; detailed health requires an operator session. See [Operator Authentication](docs/OPERATOR_AUTHENTICATION.md) for setup, credential rotation, and deployment requirements.

## Backend Startup, API Reference & Recovery

- **Environment Setup:** Copy [`.env.example`](.env.example) to `.env` and populate all required MCP tokens (`EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`), `APPROVAL_SIGNING_SECRET`, and `AEGIS_OPERATOR_*` credentials.
- **Starting Services:**
  - MCP Servers & TrueForge (`127.0.0.1:8790–8793`): run `.\start_all.ps1` (Windows) or `./start_mcp.sh` (Linux/WSL); startup scripts enforce token validation and strip operator credentials from MCP child processes.
  - FastAPI Gateway (`127.0.0.1:8088`): `python -m uvicorn gateway.app:app --host 127.0.0.1 --port 8088`.
- **Documentation:**
  - **[Gateway API Reference](AEGIS_API_REFERENCE.md)**: Complete endpoint inventory, auth/CSRF contract, TrueForge approval-bridge behavior, and frontend follow-up register.
  - **[Backup & Recovery Runbook](docs/BACKUP_AND_RECOVERY_RUNBOOK.md)**: SQLite online backups, encrypted JSONL verification, staged restore, cutover rollback, and monthly drill checklist.

