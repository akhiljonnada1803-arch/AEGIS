# AEGIS — Autonomous Incident Response Agent

**Team:** Crusaders | **Track:** Code Relay 5.0 (IIT Bhubaneswar) — Agentic AI & Automation (Web2) | **Built on TrueForge**

> [!NOTE]
> **Simulation Disclosure:** All incident telemetry, logs, metrics, deployment histories, and remediation actions in AEGIS are **simulated** using synthetic scenario state (`data/incidents/`, `applied_fixes.jsonl`, `applied_fixes.state.json`). No real cloud or production infrastructure is modified.

---

## 1. Project Overview

AEGIS is an autonomous on-call incident response prototype that ingests simulated infrastructure alerts, collects telemetry across logs, metrics, and deployments in parallel, ranks root causes with deterministic temporal and pattern guardrails, recalls prior incident resolutions, and enforces mandatory human approval before executing simulated remediation and post-fix verification.

---

## 2. Problem Statement

On-call engineers face high alert volume and slow Mean Time to Resolution (MTTR) when correlating logs, metrics, and recent deployments across distributed services. Conversely, letting an autonomous LLM agent execute remediation commands without deterministic guardrails or cryptographic human authorization risks hallucinated root causes, infinite retry loops, and unsafe state changes. AEGIS bridges this gap by combining parallel AI/deterministic investigation with a fail-closed, server-enforced human approval boundary.

---

## 3. Key Capabilities

- **Parallel Telemetry Collection:** Concurrent querying of logs, metrics, and deployment history via isolated MCP (`Model Context Protocol`) servers.
- **Deterministic + LLM Root-Cause Fusion:** Hypothesis ranking backed by temporal onset checks (`sandbox/onset_check.py`), error-pattern matching (`sandbox/pattern_check.py`), and historical incident memory recall.
- **Mandatory Human Approval Gate:** Remediation cannot execute until an authenticated operator explicitly approves or rejects the validated proposal.
- **Operations Command Center:** Real-time React + TypeScript dashboard featuring a 3-column Overview with an interactive **2D Radial Hub-and-Spoke Topology** (`2D Radial` and `3D View`), Incident Registry, Investigation Workspace, Trigger notification modal, Approval Queue, Durable Timeline + SSE stream, and Health/Audit verification.
- **Cost & Budget Governance:** Per-incident, monthly, and LLM-call caps backed by atomic SQLite WAL reservations (`BudgetController`), escalating safely when limits are reached.

---

## 4. Architecture Overview

```mermaid
flowchart TD
    subgraph UI_TIER["Operations Command Center (React + TypeScript)"]
        UI["Overview (Radial Topology), Incidents, Investigate, Approvals, Health"]
    end

    subgraph GATEWAY_TIER["FastAPI Gateway (:8088)"]
        GW["Auth + CSRF, SSE EventBus, Incident Orchestrator, SQLite WAL Stores"]
    end

    subgraph AGENT_TIER["Reasoning & Tool Execution"]
        TF["TrueForge Runtime (:8790)\nTool Approval Gate on apply_fix"]
        PY["Python Reference Pipeline\nThreadPoolExecutor + Sandbox Guardrails"]
    end

    subgraph MCP_TIER["Loopback MCP Servers (SSE / stdio)"]
        S1["incident-evidence :8791\nsearch_logs, query_metrics, get_deploy_history"]
        S2["incident-actions :8792\napply_fix (Bearer Auth + Preconditions)"]
        S3["incident-intel :8793\nrecall, runbook, validate_proposal, verify_fix"]
    end

    UI -->|"Same-Origin /api + HttpOnly Cookies"| GW
    GW --> TF
    GW --> PY
    TF --> S1
    TF --> S3
    TF -->|"After Human Approval"| S2
    PY --> S1
    PY --> S2
    PY --> S3
```

### Execution Paths: TrueForge Agent vs. Python Reference Pipeline

- **TrueForge Agent Workflow (`AEGIS_EXECUTION_MODE=trueforge`, standalone local runtime):** Runs LLM-driven investigation turns locally on TrueForge `v0.188.0` (`google-gemini/gemini-3-6-flash`) over Bearer-authenticated HTTP/SSE MCP servers (`8791`, `8792`, `8793`), and is **not** deployed on the hosted Railway prototype. Across separate documented sessions (not one single uninterrupted run), 4 of 6 TrueForge capabilities have been demonstrated:
  - **Tool Approval (demonstrated):** Mandatory `tool.approval_required` pause on `apply_fix`, explicit rejection (`01m9mngxnc8z239vsgya7bn63j`), and separate HMAC-authorized simulated execution (`01m8yhgv1q14eeevkrdwkpbqg6`).
  - **Sub-Agents (demonstrated in a historical session):** Dynamic `log-analyst`, `metrics-analyst`, and `deploy-analyst` threads completed in the `2026-12-04` `v0.188.0` run (`01m913sanjtwef29x422qc0qba`, which stopped before `apply_fix`).
  - **Context Engineering (demonstrated through Deferred Tools):** Native `list_tools` → `get_tool_info` → `call_tool` lazy schema loading on `incident-intel` (`01m9mngxnc8z239vsgya7bn63j`, `tool_definitions` constant at `1,121` tokens). Compaction itself has not been demonstrated live.
  - **MCP Tools & Skills (demonstrated via MCP):** Three authenticated SSE MCP servers (`8791–8793`) and an MCP-served runbook (`SKILL_bad_deploy.md` via `get_runbook`). Native TrueForge `skill`-table registration is **not** implemented/demonstrated (`0` rows).
  - **Native Memory (not demonstrated):** Disabled (`memory.enabled: false`; `v0.188.0` requires an external Zep provider key).
  - **Sandboxed Code Execution (not demonstrated):** Disabled (`sandbox.enabled: false`; native local sandboxing is unavailable on Windows `win32`).
- **Python Reference Pipeline (`AEGIS_EXECUTION_MODE=stdio` / `main.py`, hosted Railway path):** Provides the deterministic investigation and simulated remediation workflow using `ThreadPoolExecutor` analysts, `EvidenceFusion` hypothesis scoring, local subprocess guardrails (`onset_check.py`, `pattern_check.py`), `MemoryStore`, and local `stdio` MCP subprocesses.
- **Implemented vs. Simulated vs. Verified:** Operator auth/CSRF, HMAC single-use approval tokens, execution-time preconditions, AES-256-GCM envelope encryption, SHA-256 audit chaining, and SQLite WAL persistence are implemented in the codebase. Historical trained ML model artifacts (`models/*.pkl`) have been removed; active root-cause investigation relies on evidence fusion, deterministic guardrails, and LLM-assisted investigation, and the 3D topology dashboard (`Topology3D`) remains an active feature. The latest recorded verification results show `402 passed, 2 skipped, 63 subtests passed` for the backend suite and `25` passing frontend tests. All incident telemetry, logs, metrics, deployment histories, and remediation outcomes remain **simulated**.

---

## 5. Technology Stack

- **Backend & Gateway:** Python 3.10+, FastAPI, Uvicorn, Pydantic, Starlette, `sse-starlette`, SQLite (WAL mode)
- **Agent & Tooling Protocol:** Model Context Protocol (`mcp`), TrueForge (`@truefoundry/trueforge@0.188.0`, `google-gemini/gemini-3-6-flash`)
- **Security & Cryptography:** `cryptography` (AES-256-GCM envelope encryption), HMAC-SHA256 approval tokens, PBKDF2-HMAC-SHA256 operator credentials
- **Frontend:** React 18.3 (`^18.3.1`), TypeScript, Vite 5, Tailwind CSS, Zustand, React Three Fiber / Three.js
- **Optional Acceleration:** Rust ledger/index module (`rust_engine/`)

---

## 6. How AEGIS Works

1. **Alert Ingestion:** An operator triggers a simulated scenario (or submits an alert) via `/api/incidents/trigger` or the CLI (`main.py`).
2. **Parallel Evidence Collection:** Evidence analysts query logs, metrics, and deployment records concurrently.
3. **Root-Cause Analysis & Validation:** Hypotheses are scored and filtered through deterministic onset/pattern guardrails, then validated via `validate_proposal` (`validations.jsonl`).
4. **Human Approval Pause:** The incident enters `AWAITING_HUMAN_APPROVAL`, issuing a canonical action-payload hash and HMAC-signed approval request.
5. **Simulated Remediation & Verification:** Only after explicit operator approval does `apply_fix` verify execution-time preconditions, consume the single-use approval token, record the synthetic transition (`applied_fixes.jsonl`, `applied_fixes.state.json`), and run `verify_fix` against the simulated outcome state.

### Simulated Scenarios (`data/incidents/`)

| Incident ID | Target Service | Scenario | Root Cause | Expected Simulated Action |
|---|---|---|---|---|
| `IR-001` | `registration-api` | `db_conn_leak` | Config `CFG-204` reduced DB connection pool capacity | `revert_config` (`CFG-204`) |
| `IR-002` | `registration-api` | `db_conn_leak_repeat` | Repeat pool exhaustion recalling historical operator constraint | `revert_config` (`CFG-211`) |
| `IR-003` | `checkout-api` | `bad_deploy` | Defective deployment `DEPLOY-087` causing 5xx errors | `rollback_deploy` (`DEPLOY-087`) |
| `IR-004` | `notification-service` | `memory_leak` | Progressive heap exhaustion and OOM alerts | `restart_service` |
| `IR-005` | `checkout-api` | `decoy_deploy` | Code bug in `DEPLOY-092` with decoy config `CFG-218` | `rollback_deploy` (`DEPLOY-092`) |
| `IR-006` | `registration-api` | `retry_path` | Downstream connection contention / retry storm | `restart_service` (or escalate on reject) |

---

## 7. Human Approval Workflow

- **Server-Enforced Authority:** Approval decisions are submitted via `POST /api/approvals/{approval_id}/decision` with an authenticated operator session and CSRF token; the browser never generates approval tokens.
- **Canonical Payload Binding:** `validate_proposal`, the approval token, and `apply_fix` bind a canonical SHA-256 hash of `(action, target, change_id, environment, config_key, expected_current_value, proposed_value, rollback_params)`.
- **Single-Use Replay Protection:** `SQLiteApprovalStore` (`consumed_approvals.db`) atomically consumes each `approval_id` before precondition checks and state transitions so failed or already-executed approvals cannot be replayed.
- **UI Confirmation:** Both the Investigation Workspace and Approval Queue require an explicit confirmation modal displaying incident ID, proposal, target, environment, and `SIMULATED EXECUTION` status.

---

## 8. Security Mechanisms

- **Operator Authentication & Proxy Safety:** HttpOnly `SameSite=Strict` session cookies, double-submit CSRF protection, login rate limiting, canonical `AEGIS_PUBLIC_URL` normalization, and trusted reverse-proxy `X-Forwarded-Proto` handling (`security/operator_auth.py`).
- **Encryption at Rest:** AES-256-GCM envelope encryption (`storage/encrypted_records.py`, `security/encryption_manager.py`) with enforced key separation (`AEGIS_DATA_ENCRYPTION_KEY != APPROVAL_SIGNING_SECRET`).
- **Tamper-Evident Audit Chain:** SHA-256 hash-chained gateway audit records verifiable via `/api/audit/verify`.
- **Sanitization & Tool Auth:** Secret/PII redaction (`security/detectors.py`) and constant-time Bearer token middleware (`mcp_http_common.py`) on HTTP/SSE MCP servers.

---

## 9. Installation and Setup

### Prerequisites
- **Python:** $\ge 3.10$
- **Node.js:** $\ge 20$
- **TrueForge (optional, for `trueforge` mode):** See [`docs/SETUP_TRUEFORGE.md`](docs/SETUP_TRUEFORGE.md)

### Setup Steps
```powershell
# 1. Install Python dependencies
python -m pip install -r requirements.txt

# 2. Install & build frontend dependencies
Set-Location frontend
npm ci
npm run build
Set-Location ..

# 3. Configure environment variables
Copy-Item .env.example .env
```

Set the following required values in `.env` (or in your Railway / host environment):
- `AEGIS_OPERATOR_USERNAME` and `AEGIS_OPERATOR_PASSWORD` (minimum 14 characters)
- `AEGIS_DATA_ENCRYPTION_KEY` and `APPROVAL_SIGNING_SECRET` (distinct secrets)
- `EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`
- `AEGIS_PUBLIC_URL` (e.g. `https://<your-domain>` in hosted deployments)

---

## 10. Running the Project

### Offline Deterministic CLI Demo (No LLM Quota Required)
```bash
python main.py --incident db_conn_leak --demo
```

### Local Command Center (Gateway + MCP Servers)
```powershell
# Optional: start MCP SSE servers + TrueForge (ports 8790-8793)
powershell -ExecutionPolicy Bypass -File start_all.ps1

# Start FastAPI Gateway (port 8088)
python -m uvicorn gateway.app:app --host 127.0.0.1 --port 8088

# Optional frontend hot-reload dev server (port 5173 -> proxies /api to 8088)
Set-Location frontend
npm run dev -- --host 127.0.0.1 --port 5173
```

### Railway Deployment
The repository includes [`Dockerfile`](Dockerfile), [`start_railway.sh`](start_railway.sh), and [`railway.toml`](railway.toml) for single-container deployment (building `frontend/dist`, starting loopback MCP SSE servers, and serving Uvicorn with `--proxy-headers` restricted to `FORWARDED_ALLOW_IPS` private ingress CIDRs; healthcheck at `/api/health/live`).

---

## 11. Testing

```powershell
# Full backend pytest suite
python -m pytest -q

# Frontend TypeScript check, Vitest suite, and Vite production build
Set-Location frontend
npx tsc --noEmit
npm test
npm run build
```

---

## 12. Demo Instructions

Follow [`docs/DEMO.md`](docs/DEMO.md) for the full stage walkthrough and failure-recovery plan. For a quick UI walkthrough:
1. Sign in at `/login` with your configured operator account.
2. Review the **Overview** 3-column radial topology and active incident ticker.
3. Open **Incidents**, click **Trigger** on a scenario, inspect the popup notification, and click **Inspect & Respond**.
4. Review evidence, ranked root causes, and rollback plan, then click **Review & Approve** in the confirmation modal to observe simulated remediation and post-fix verification.

---

## 13. Team Contributions

**Team Crusaders** — Code Relay 5.0 (IIT Bhubaneswar):
- **Akhil Jonnada:** Team Lead, Backend & AI Agent Architecture
- **Rohit:** Data Engineering & Frontend
- **Hassini:** AI/ML
- **Joshna:** Research & Development

---

## 14. Current Limitations

1. **Simulated Environment Only:** All telemetry, state transitions, and recovery checks operate on synthetic incident data; no real production infrastructure is modified.
2. **Loopback MCP Binding:** MCP servers bind to `127.0.0.1` inside the host/container and are not designed for direct public exposure.
3. **Process-Local SSE Replay:** The gateway `EventBus` replay buffer (`500` events) is process-local in memory (durable timeline events are persisted in SQLite).
4. **TrueForge Windows Sandbox & Quota Limits:** TrueForge native local sandboxing is unavailable on Windows (`win32`), and live TrueForge turns depend on upstream Gemini API availability/quotas.
5. **Single-Container Persistence on Ephemeral Hosts:** Hosted deployments (such as Railway) require a persistent volume for SQLite WAL databases and JSONL ledgers to survive container restarts.

---

## Additional Documentation

- **[API Reference](docs/API_REFERENCE.md)**
- **[System Architecture](docs/architecture/SYSTEM_ARCHITECTURE.md)** | **[Security Architecture](docs/architecture/SECURITY_ARCHITECTURE.md)** | **[Database Design](docs/architecture/DATABASE_DESIGN.md)**
- **[Operator Authentication](docs/OPERATOR_AUTHENTICATION.md)** | **[Backup & Recovery Runbook](docs/BACKUP_AND_RECOVERY_RUNBOOK.md)**
- **[Claims Register](docs/CLAIMS.md)** | **[Evidence Directory](docs/evidence/README.md)** | **[Rust Engine Docs](docs/rust-engine/RUST_ENGINE_INTEGRATION.md)**
