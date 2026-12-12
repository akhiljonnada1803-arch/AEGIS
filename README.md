# AEGIS — Human-in-the-Loop Incident Response Agent

**Team:** CRUSADERS | **Track:** Code Relay 5.0 (IIT Bhubaneswar) — Agentic AI & Automation (Web2) | **Built with TrueForge & MCP**

> **Simulation Disclosure:** All incident telemetry, logs, metrics, deployment histories, and remediation actions in AEGIS are **simulated** using synthetic scenario state (`data/incidents/`, `applied_fixes.jsonl`, `applied_fixes.state.json`). No real cloud or production infrastructure is modified. Do not treat this prototype as production-ready infrastructure automation.

---

## 1. Project Introduction

**AEGIS** is an incident-response agent prototype that ingests simulated infrastructure alerts, delegates investigation across logs, metrics, and deployment history to specialist analysts, fuses evidence into ranked root causes using deterministic guardrails, validates remediation proposals, enforces a cryptographic human-approval pause, executes simulated remediation, and verifies post-fix recovery with an auditable trail.

## 2. Problem Statement

On-call engineers face high alert volume and slow Mean Time to Resolution (MTTR) when correlating scattered logs, metrics, and deployment records under pressure. Conversely, letting an LLM execute remediation commands without deterministic checks or cryptographic human authorization risks hallucinated root causes, replay bugs, and unsafe state changes.

## 3. AEGIS Solution

AEGIS pairs **LLM-driven orchestration** with **fail-closed deterministic security controls**:
- **AI proposes and investigates; deterministic guardrails validate.**
- **Humans authorize; server-side cryptography enforces.**
- **Post-fix telemetry verifies; SQLite WAL and SHA-256 chaining audit.**

AEGIS provides two clearly separated execution paths:
- **Hosted Prototype (Railway — `AEGIS_EXECUTION_MODE=stdio`):** Runs the deterministic **Python reference pipeline** over `stdio` MCP subprocesses (`Dockerfile`, `start_railway.sh`, `railway.toml`).
- **Standalone Local TrueForge Integration (`AEGIS_EXECUTION_MODE=trueforge`):** Runs LLM-driven turns locally on **TrueForge `v0.188.0`** (`google-gemini/gemini-3-6-flash`) over three Bearer-authenticated HTTP/SSE MCP servers (`:8791–:8793`). It is **not** currently deployed to Railway.

## 4. Key Capabilities

| Capability | Status | Details |
|---|---|---|
| **Multi-Source Evidence Collection** | Live-demonstrated | Logs, metrics, and deployment history via `incident-evidence` MCP (`:8791`) |
| **Dynamic Specialist Sub-Agents** | Live-demonstrated | Sequential `log-analyst`, `metrics-analyst`, and `deploy-analyst` threads on TrueForge `v0.188.0` |
| **Deferred Tool Discovery** | Live-demonstrated | `incident-intel` (`preload: false`, `preload_tools: []`) loaded lazily via `list_tools` → `get_tool_info` → `call_tool` (`tool_definitions`: `1,121` tokens) |
| **Deterministic Guardrails & Fusion** | Unit-tested & live-demonstrated | Temporal onset checks, error-pattern checks, bounded hypothesis ranking (`rank_root_causes`), proposal validation (`validate_proposal`) |
| **Cryptographic Human Approval** | Unit-tested & live-demonstrated | Mandatory `tool.approval_required` pause, HMAC-SHA256 single-use tokens, strict-mode `action_payload_hash`, `issued_at` skew check (`30s`) |
| **Simulated Remediation & Verification** | Live-demonstrated | Precondition-checked `apply_fix` (`:8792`) + stateful `verify_fix` (`:8793`) + resolution write-back (`record_incident_resolution`) |
| **Tamper-Evident Audit & Encryption** | Unit-tested & implemented | AES-256-GCM JSONL envelope encryption, SQLite WAL stores, SHA-256 audit chain (`/api/audit/verify`) |
| **Native TrueForge Memory (Zep)** | **Not demonstrated** | Disabled (`memory.enabled: false`); `v0.188.0` requires an external Zep provider key |
| **Sandboxed Code Execution** | **Not demonstrated** | Disabled (`sandbox.enabled: false`); native local sandboxing is unavailable on Windows (`win32`) |
| **Native TrueForge Skills Table** | **Not implemented** | `skill` SQLite table has `0` rows; `runbooks/SKILL_*.md` are served through `incident-intel:get_runbook` |

## 5. Multi-Agent Investigation Architecture

- **Orchestrator (`incident-orchestrator`):** Coordinates investigation, synthesizes specialist outputs, invokes deferred `incident-intel` tools, pauses at `apply_fix`, and triggers `verify_fix` after authorized simulated remediation (`config/trueforge/agent_manifest.json`).
- **Log Analyst (`log-analyst`):** Queries `incident-evidence:search_logs` to extract dominant error patterns, counts, and onset timestamps.
- **Metrics Analyst (`metrics-analyst`):** Queries `incident-evidence:query_metrics` to identify breached thresholds (e.g. `5xx_rate_pct`, `latency_p99_ms`).
- **Deployment Analyst (`deploy-analyst`):** Queries `incident-evidence:get_deploy_history` to surface suspect deploys and config changes preceding error onset.

In the Python reference pipeline, equivalent specialist roles run concurrently via `ThreadPoolExecutor` (`agents/`).

## 6. End-to-End Incident-Response Workflow

1. **Alert Intake:** Trigger a synthetic scenario via the web UI, `POST /api/incidents/trigger`, or `python main.py`.
2. **Evidence Delegation:** Specialist analysts collect logs, metrics, and deployment history.
3. **Evidence Fusion & Root-Cause Ranking:** Hypotheses are scored and filtered through deterministic onset and pattern checks (`rank_root_causes`).
4. **Proposal Validation:** `validate_proposal` checks action/target/change consistency and appends a signed record to `validations.jsonl`.
5. **Mandatory Human Approval Pause:** Execution halts at `AWAITING_HUMAN_APPROVAL` (TrueForge `tool.approval_required` on `apply_fix`).
6. **Simulated Remediation:** Only after explicit operator approval does the Gateway mint a single-use HMAC-SHA256 token and invoke `apply_fix` (`applied_fixes.jsonl`, `applied_fixes.state.json`).
7. **Recovery Verification:** `verify_fix` and `query_metrics(post_fix=True)` inspect simulated post-fix telemetry against thresholds.
8. **Audit & Resolution Write-Back:** Verified recoveries record provenance via `record_incident_resolution` and remain verifiable in the SHA-256 audit chain.

## 7. Architecture Diagram

```mermaid
flowchart TD
    UI["React 18 Command Center\n(Overview / Topology3D / Approvals)"] -->|"Same-Origin /api + HttpOnly Cookies + CSRF"| GW["FastAPI Gateway (:8088)\nAuth, Budget, HMAC Signing, Audit Chain"]

    subgraph LocalTF["Standalone Local TrueForge Path (Not on Railway)"]
        TF["TrueForge v0.188.0 (:8790)\nincident-orchestrator (gemini-3-6-flash)"]
        LA["log-analyst"]
        MA["metrics-analyst"]
        DA["deploy-analyst"]
        TF -->|"create_sub_agent"| LA
        TF -->|"create_sub_agent"| MA
        TF -->|"create_sub_agent"| DA
    end

    subgraph HostedPy["Hosted Railway Reference Path"]
        PY["Python Reference Pipeline\nThreadPoolExecutor + Deterministic Guardrails"]
    end

    subgraph MCP["Loopback Authenticated MCP Servers"]
        S1["incident-evidence (:8791)\nsearch_logs, query_metrics, get_deploy_history"]
        S3["incident-intel (:8793)\nDeferred: rank_root_causes, validate_proposal,\nverify_fix, get_runbook, recall/record"]
        S2["incident-actions (:8792)\napply_fix (HMAC + Single-Use + Preconditions)"]
    end

    GW --> TF
    GW --> PY
    LA --> S1
    MA --> S1
    DA --> S1
    TF -->|"list_tools / get_tool_info / call_tool"| S3
    TF -->|"Pause at tool.approval_required"| GW
    GW -->|"After Explicit Human Approval"| S2
    PY --> S1
    PY --> S3
    PY --> S2
```

## 8. Technology Stack

- **Backend & Gateway:** Python 3.10+ (verified on 3.14), FastAPI, Uvicorn, Pydantic, Starlette, `sse-starlette`, SQLite (WAL mode)
- **Agent & Protocol Layer:** Model Context Protocol (`mcp`), TrueForge (`@truefoundry/trueforge@0.188.0`, `google-gemini/gemini-3-6-flash`), `@truefoundry/trueforge-sdk`
- **Security & Cryptography:** `cryptography` (AES-256-GCM envelope encryption), HMAC-SHA256 approval tokens, PBKDF2-HMAC-SHA256 operator credentials
- **Frontend:** React 18.3 (`^18.3.1`), TypeScript, Vite 5, Tailwind CSS, Zustand, React Three Fiber / Three.js (`Topology3D`), Vitest
- **Optional Acceleration:** Rust ledger/index module (`rust_engine/`)

## 9. MCP Server Architecture

| Server | File | Port | Auth | Tools |
|---|---|---:|---|---|
| `incident-evidence` | `evidence_mcp_server.py` | `8791` | Bearer (`EVIDENCE_MCP_TOKEN`) | `search_logs`, `query_metrics`, `get_deploy_history` |
| `incident-actions` | `apply_fix_server.py` | `8792` | Bearer (`ACTIONS_MCP_TOKEN`) + HMAC token | `apply_fix` *(approval-gated, simulated)* |
| `incident-intel` | `incident_intel_server.py` | `8793` | Bearer (`INTEL_MCP_TOKEN`) | `recall_similar_incidents`, `rank_root_causes`, `validate_proposal`, `get_runbook`, `verify_fix`, `record_incident_resolution` |

All HTTP/SSE servers enforce constant-time Bearer token validation via `mcp_http_common.py` (`hmac.compare_digest`). Unauthenticated `/sse` probes return `HTTP 401`.

## 10. Evidence Fusion and Root-Cause Analysis

- `agents/evidence_fusion.py` correlates log error signatures, metric threshold breaches, and change events preceding onset (`sandbox/onset_check.py`, `sandbox/pattern_check.py`).
- Known synthetic scenarios produce bounded confidence scores (e.g., `0.98` for `IR-003` / `DEPLOY-087`).
- When templates or metrics are unavailable, degraded mode applies explicit confidence penalties and labels outputs rather than fabricating certainty.
- `runbooks/SKILL_*.md` (`SKILL_bad_deploy.md`, `SKILL_db_conn_leak.md`, `SKILL_memory_leak.md`, `SKILL_apache_http_403.md`, `SKILL_ssh_bruteforce.md`) are served deterministically via `incident-intel:get_runbook`.

## 11. Human Approval and Remediation Security

- **Server-Side Authority:** Operator decisions go through `POST /api/approvals/{approval_id}/decision` with an authenticated session and CSRF token; the browser never mints approval tokens.
- **Canonical Payload Binding (`state.py`):** `issue_approval_token` and `verify_approval_token` bind a canonical SHA-256 `action_payload_hash` (mandatory in strict mode: `PRODUCTION_MODE=1` or `ENFORCE_VALIDATION=1`).
- **Timestamp & Replay Protection:** Tokens reject expired `expires_at`, future `issued_at` beyond `APPROVAL_CLOCK_SKEW_SECONDS` (`30.0s`), and invalid types. `SQLiteApprovalStore` (`storage/approval_store.py`) consumes each `approval_id` atomically (`BEGIN IMMEDIATE`, SQLite WAL).
- **Precondition Enforcement & Secret Isolation:** `apply_fix_server.py` validates execution preconditions before mutating synthetic state. `start_all.ps1` strips `APPROVAL_SIGNING_SECRET` and all MCP tokens from TrueForge's process environment.
- **UI Safety:** Both the Investigation Workspace and Approval Queue require an explicit confirmation modal clearly labeled `SIMULATED EXECUTION`.

## 12. Auditability and Persistence

- **Gateway State:** `data/gateway_state.db` (SQLite WAL — incidents, approvals, timeline, reconciliations, SHA-256 hash-chained `audit_chain` verifiable via `/api/audit/verify`).
- **Ledgers & State Files:** `validations.jsonl`, `applied_fixes.jsonl`, `applied_fixes.state.json`, `mcp_audit.jsonl`, `consumed_approvals.db` (with optional AES-256-GCM envelope encryption via `storage/encrypted_records.py`).
- **Operator Auth Store:** `data/auth/operator_auth.sqlite3` (HttpOnly `SameSite=Strict` sessions, double-submit CSRF, login rate limiting).

## 13. Installation and Setup

### Prerequisites
- **Python:** $\ge 3.10$ (tested on Python 3.14)
- **Node.js:** $\ge 20$ ($\ge 22.14$ for local TrueForge `v0.188.0`)
- **TrueForge (optional local mode):** See [`docs/SETUP_TRUEFORGE.md`](docs/SETUP_TRUEFORGE.md)

```powershell
# 1. Install Python dependencies
python -m pip install -r requirements.txt

# 2. Install & build frontend
Set-Location frontend
npm ci
npm run build
Set-Location ..

# 3. Create .env from template (never commit .env)
Copy-Item .env.example .env
```

Required environment variables (see `.env.example`): `EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`, `APPROVAL_SIGNING_SECRET`, `AEGIS_OPERATOR_USERNAME`, `AEGIS_OPERATOR_PASSWORD` (14+ chars), plus `AEGIS_DATA_ENCRYPTION_KEY` (32-byte base64) when encryption at rest / production mode is enabled, and `AEGIS_PUBLIC_URL` in HTTPS production deployments.

## 14. Running the Application

```powershell
# Offline deterministic CLI demo (no LLM quota required)
python main.py --incident db_conn_leak --demo

# Optional: start local MCP SSE servers (8791-8793) + TrueForge v0.188.0 (8790)
powershell -ExecutionPolicy Bypass -File start_all.ps1

# Start FastAPI Gateway (port 8088)
python -m uvicorn gateway.app:app --host 127.0.0.1 --port 8088

# Optional: frontend dev server (port 5173 -> proxies /api to 8088)
Set-Location frontend
npm run dev -- --host 127.0.0.1 --port 5173
```

### Simulated Scenarios (`data/incidents/`)

| Incident / Folder | Service | Scenario | Expected Simulated Action |
|---|---|---|---|
| `IR-001` (`db_conn_leak`) | `registration-api` | `CFG-204` reduced DB pool capacity | `revert_config` (`CFG-204`) |
| `IR-002` (`db_conn_leak_repeat`) | `registration-api` | Repeat pool exhaustion with recalled constraint | `revert_config` (`CFG-211`) |
| `IR-003` (`bad_deploy`) | `checkout-api` | Defective deploy `DEPLOY-087` causing 5xx / NPEs | `rollback_deploy` (`DEPLOY-087`) |
| `IR-004` (`memory_leak`) | `notification-service` | Progressive heap exhaustion / OOM | `restart_service` |
| `IR-005` (`decoy_deploy`) | `checkout-api` | Code bug in `DEPLOY-092` with decoy `CFG-218` | `rollback_deploy` (`DEPLOY-092`) |
| `IR-006` (`retry_path`) | `registration-api` | Downstream contention / retry storm | `restart_service` (or escalate) |

Additional scenario directories in `data/incidents/`: `Apache`, `SSH`, and `stress_test_10k`.

### Hosted Railway Deployment
[`Dockerfile`](Dockerfile), [`start_railway.sh`](start_railway.sh), and [`railway.toml`](railway.toml) deploy the **Python reference pipeline** and built React frontend as a single container (`/api/health/live`). TrueForge is **not** deployed in this container.

## 15. Testing and Validation

```powershell
# Full backend suite
python -m pytest -q

# Wave 1, TrueForge reliability, MCP security, approval, and validation suites
python -m pytest -q tests/test_wave1_hardening.py tests/test_trueforge_reliability_248.py tests/test_mcp_security.py tests/test_approval_bridge.py tests/test_validation_enforcement.py

# Frontend checks
Set-Location frontend
npx tsc --noEmit
npm test
npm run build
```

**Latest recorded verification results:**
- Full Python suite (Phase 8.2 baseline): **`402 passed, 2 skipped, 1 warning, 63 subtests passed`** (`exit 0`).
- Targeted backend suite (clean submission branch): **`35 passed, 2 subtests passed`** (`exit 0`).
- Frontend (clean submission branch): `tsc --noEmit` **`exit 0`**, Vitest **`26 passed (26)`** across 4 test files, Vite production build **`exit 0`** (`Topology3D` intact).

## 16. Demonstration Results (Phase 14 Unified Live E2E)

Session **`01m9n22mtw8pb5yntfcgztsz7x`** executed live on **TrueForge `v0.188.0`** with **`google-gemini/gemini-3-6-flash`** for synthetic incident **`IR-003` (`bad_deploy`)**:

1. **Three dynamic sub-agents completed sequentially (`done`):**
   - `log-analyst` (`01m9n23acv2x6x6hz6h1gq6kd0`) → `search_logs` (`23` `NullPointerException`s)
   - `metrics-analyst` (`01m9n243ktk877cjtwr4n6d0g2`) → `query_metrics` (`5xx_rate_pct` peak **`15.8`**)
   - `deploy-analyst` (`01m9n26g5fh9a32j7808c81gns`) → `get_deploy_history` (**`DEPLOY-087`**)
2. **Deferred Tools discovery & invocation (`tool_definitions` constant at `1,121` tokens):**
   - `list_tools` → `get_tool_info(rank_root_causes)` → `call_tool(rank_root_causes)` (`0.98`, `proceed_to_remediation`) → `get_tool_info(validate_proposal)` → `call_tool(validate_proposal)` (`status: "passed"`).
3. **Mandatory approval pause & explicit human approval:**
   - Paused at `tool.approval_required` (`01m9n3cdr6w0qt4s8kjqqty01w`).
   - After explicit human `APPROVE`, a single-use HMAC-SHA256 token (`APR-IR-003-PROP-IR-003-P14-1`) authorized simulated `rollback_deploy` via Actions MCP (`:8792`) → **`status: "simulated_applied"`**, **`operation_id: 23c9c6e9-4a11-486d-90b1-8bb2164baae5`** (`applied_fixes.jsonl`: `161` → `162`).
   - TrueForge's paused turn closed out with `user.tool_approval` `deny` (`HTTP 201`) to prevent direct replay.
4. **Post-remediation verification & persistence (`verify_turn_id: 01m9n3sf55syvw48ak0n4a81q1`):**
   - `verify_fix` (`01m9n3sw2vtvf34cnybz441zrm`): `5xx_rate_pct` **`0.35`** vs threshold **`2`**, **`verdict: "recovered"`**.
   - `query_metrics(post_fix=true)` (`01m9n3t95n53vx17t7a23f10gt`): `rolled_back_deploys: ["DEPLOY-087"]`, `anomalies: []`.
   - `record_incident_resolution` (`01m9n3ttm9tefppmwm0b6tcngv`): `saved: true`, `verification_source: "stateful_synthetic_telemetry"`.

Full evidence package: [`docs/evidence/code-relay-5/`](docs/evidence/code-relay-5/) (see [`phase14_complete_e2e_report.md`](docs/evidence/code-relay-5/phase14_complete_e2e_report.md), [`final_capability_matrix.md`](docs/evidence/code-relay-5/final_capability_matrix.md), and [`evidence_manifest.sha256`](docs/evidence/code-relay-5/evidence_manifest.sha256)).

## 17. Known Limitations

1. **Synthetic Data & Simulated Remediation Only:** No real cloud or production infrastructure is queried or modified.
2. **Not Production-Ready:** Single-node SQLite/JSONL state, single-operator auth, and local loopback MCP servers are prototype-tier controls.
3. **Native TrueForge Memory & Sandbox:** Native TrueForge memory requires an external Zep provider key (`memory.enabled: false`); native local sandboxing is unavailable on Windows (`win32`, `sandbox.enabled: false`).
4. **Native TrueForge Skill Registration:** TrueForge's native `skill` table has `0` rows; `runbooks/SKILL_*.md` are served through `incident-intel:get_runbook`.
5. **LLM Rate Limits & Timeouts:** Free-tier Gemini `5 RPM` and occasional upstream timeouts require sequential sub-agent execution and pacing.
6. **Compaction Not Exercised Live:** Deferred Tools (`list_tools` / `get_tool_info` / `call_tool`) are live-demonstrated; `compaction` has not been triggered live in archived logs.

## 18. Future Roadmap

- Containerized Linux deployment for native TrueForge sandboxing and `SKILL.md` registration.
- Distributed Postgres/Redis state and replay locking for multi-replica Gateways.
- Read-only integrations with live observability tools (Prometheus, Loki/OpenTelemetry, GitHub Releases).
- Secret rotation automation and RBAC/SSO operator identity.
- Modular refactoring of `gateway/app.py` and `gateway/services/trueforge_adapter.py`.

## 19. Team CRUSADERS

**Code Relay 5.0 — IIT Bhubaneswar**
- **Akhil Jonnada:** Team Lead, Backend & AI Agent Architecture
- **Rohit:** Data Engineering & Frontend
- **Hassini:** AI/ML
- **Joshna:** Research & Development

---

## Additional Documentation

- **[TrueForge Setup Guide](docs/SETUP_TRUEFORGE.md)** | **[Demo Guide](docs/DEMO.md)** | **[API Reference](docs/API_REFERENCE.md)**
- **[System Architecture](docs/architecture/SYSTEM_ARCHITECTURE.md)** | **[Security Architecture](docs/architecture/SECURITY_ARCHITECTURE.md)** | **[Database Design](docs/architecture/DATABASE_DESIGN.md)**
- **[Operator Authentication](docs/OPERATOR_AUTHENTICATION.md)** | **[Backup & Recovery Runbook](docs/BACKUP_AND_RECOVERY_RUNBOOK.md)**
- **[Claims Register](docs/CLAIMS.md)** | **[Code Relay 5.0 Evidence](docs/evidence/code-relay-5/)**
