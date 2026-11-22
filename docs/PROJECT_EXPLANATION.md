# Incident Response Agent — Complete Project Explanation & System Reference

> [!NOTE]
> Built for the **Code Relay 5.0** hackathon. All telemetry, logs, metrics, deployment history, and execution actions are **simulated**. No production infrastructure is altered, no real credentials are leaked, and all remediation commands log to an append-only ledger (`applied_fixes.jsonl`).

---

## Table of Contents

1. [What It Is & Why It Exists](#1-what-it-is--why-it-exists)
2. [Dual Architecture: Python Pipeline vs TrueForge Agent](#2-dual-architecture-python-pipeline-vs-trueforge-agent)
3. [Project Directory Structure](#3-project-directory-structure)
4. [State Machine: The Spine of the System](#4-state-machine-the-spine-of-the-system)
5. [Entry Points & CLI Workflow](#5-entry-points--cli-workflow)
6. [The Core Orchestrator](#6-the-core-orchestrator)
7. [Parallel Investigation Layer](#7-parallel-investigation-layer)
8. [The Three Investigation Analysts](#8-the-three-investigation-analysts)
9. [Evidence Fusion & Hypothesis Scoring](#9-evidence-fusion--hypothesis-scoring)
10. [Deterministic Sandbox & Causality Windows](#10-deterministic-sandbox--causality-windows)
11. [Remediation Planning & Action Rules](#11-remediation-planning--action-rules)
12. [Approval Gates & Defense-in-Depth Layers](#12-approval-gates--defense-in-depth-layers)
13. [Remediation Execution & Simulation Model](#13-remediation-execution--simulation-model)
14. [Post-Remediation Telemetry Verification](#14-post-remediation-telemetry-verification)
15. [Incident Memory & Similarity Deduplication](#15-incident-memory--similarity-deduplication)
16. [Markdown Incident Reporting](#16-markdown-incident-reporting)
17. [MCP Servers & Protocol Transport](#17-mcp-servers--protocol-transport)
18. [Synthetic Incident Scenarios](#18-synthetic-incident-scenarios)
19. [Verification Test Suites](#19-verification-test-suites)
20. [TrueForge SDK & Approval-Gate Testing](#20-trueforge-sdk--approval-gate-testing)
21. [End-to-End Walkthrough](#21-end-to-end-walkthrough)
22. [Design Decisions & System Trade-Offs](#22-design-decisions--system-trade-offs)
23. [Verification Log](#23-verification-log)

---

## 1. What It Is & Why It Exists

The **Incident Response Agent** is an **autonomous on-call first responder** engineered to handle the initial triage, root-cause investigation, and remediation of production incidents without requiring human intervention until a concrete, verified, and risk-assessed remediation proposal is prepared for approval.

### The Problem It Solves

When an alert triggers at 3 AM:
1. On-call engineers scramble to manually parse application logs, metrics dashboards, and deployment histories.
2. Cross-correlating timestamps across disparate tools introduces human error, high cognitive load, and delayed resolution (Mean Time To Remediate).
3. Rushing a fix risks executing an incorrect action that exacerbates the outage.
4. Adhering to change-freeze and peer-review policies requires manual approval before applying mitigations.

This system executes multi-source investigations in parallel, isolates root causes through deterministic temporal and pattern guardrails, consults historical incident memory, and enforces human approval before taking any action.

### Key System Properties

| Property | Implementation & Controls | Real Code Location |
|---|---|---|
| **Simulated Remediation** | Remediation actions evaluate against local simulated telemetry models; append-only JSONL logging. | [`data/incidents/*/outcomes.json`](file:///c:/PROJECTS/Incident%20Response/data/incidents/bad_deploy/outcomes.json), [`apply_fix_server.py`](file:///c:/PROJECTS/Incident%20Response/apply_fix_server.py#L38-L52) |
| **State Machine Spine** | 18 discrete, strictly validated states prevent arbitrary jumping or race conditions. | [`state.py:24-43`](file:///c:/PROJECTS/Incident%20Response/state.py#L24-L43) |
| **Parallel Investigation** | Concurrently queries logs, metrics, and deployments in a `ThreadPoolExecutor` with fault isolation. | [`agents/investigation_coordinator.py:53-75`](file:///c:/PROJECTS/Incident%20Response/agents/investigation_coordinator.py#L53-L75) |
| **Defense-in-Depth Gates** | Disjoint approval layers for Python pipeline (callback + MCP client gate) and TrueForge path (approval gate + allowlist + Bearer auth). | [`agents/orchestrator.py:168`](file:///c:/PROJECTS/Incident%20Response/agents/orchestrator.py#L168), [`mcp_client/client.py:270`](file:///c:/PROJECTS/Incident%20Response/mcp_client/client.py#L270), [`apply_fix_server.py:55-75`](file:///c:/PROJECTS/Incident%20Response/apply_fix_server.py#L55-L75) |
| **Deterministic Guardrails** | Temporal causality window heuristics and error pattern checkers validate proposals before execution. | [`state.py:48-93`](file:///c:/PROJECTS/Incident%20Response/state.py#L48-L93), [`sandbox/onset_check.py`](file:///c:/PROJECTS/Incident%20Response/sandbox/onset_check.py) |
| **Incident Memory** | Recalls past resolutions using Jaccard word-level signature similarity. | [`memory/memory_store.py:65-98`](file:///c:/PROJECTS/Incident%20Response/memory/memory_store.py#L65-L98) |
| **Model Context Protocol (MCP)** | Standardized tool exposure across 3 SSE loopback servers on ports 8791, 8792, and 8793. | [`evidence_mcp_server.py`](file:///c:/PROJECTS/Incident%20Response/evidence_mcp_server.py), [`apply_fix_server.py`](file:///c:/PROJECTS/Incident%20Response/apply_fix_server.py), [`incident_intel_server.py`](file:///c:/PROJECTS/Incident%20Response/incident_intel_server.py) |
| **Audit Trail & Redaction** | All MCP calls logged to `mcp_audit.jsonl` with token/secret redaction. | [`mcp_client/client.py:290-320`](file:///c:/PROJECTS/Incident%20Response/mcp_client/client.py#L290-L320) |

---

## 2. Dual Architecture: Python Pipeline vs TrueForge Agent

The project comprises two operational execution environments that share common data, tools, and simulation models:

```mermaid
flowchart TD
    subgraph TF_RUNTIME["TrueForge Agent Platform (Port 8790)"]
        TF_AGENT["TrueForge Agent Manifest\n(google-gemini/gemini-3-1-flash-lite)"]
        TF_GATE["Runtime Approval Gate\n(require_approval_for_tools: apply_fix)"]
        TF_PRELOAD["Preloaded Tool Schemas\n(Zero list_tools roundtrips)"]
    end

    subgraph MCP_TIER["Model Context Protocol (SSE / Loopback)"]
        S1["incident-evidence :8791\nsearch_logs, query_metrics, get_deploy_history"]
        S2["incident-actions :8792\napply_fix (Bearer token auth required)"]
        S3["incident-intel :8793\nrecall, runbook, validate_proposal, verify_fix"]
    end

    subgraph PY_PIPELINE["Deterministic Python Pipeline (CLI / Tests)"]
        PY_ORC["IncidentOrchestrator\n(agents/orchestrator.py)"]
        PY_COORD["InvestigationCoordinator\n(ThreadPoolExecutor)"]
        PY_FUSION["EvidenceFusion\n(Hypothesis Scoring)"]
        PY_MEM["MemoryStore\n(memory/memory.json)"]
        PY_GATE["MCPClientManager & Orchestrator Callback"]
    end

    TF_AGENT --> TF_PRELOAD
    TF_AGENT --> S1
    TF_AGENT --> S3
    TF_AGENT --> TF_GATE
    TF_GATE -->|"Approved + Bearer Header"| S2

    PY_ORC --> PY_MEM
    PY_ORC --> PY_COORD
    PY_COORD --> S1
    PY_ORC --> PY_FUSION
    PY_ORC --> PY_GATE
    PY_GATE -->|"Approved"| S2
```

### 1. The TrueForge Path (Autonomous LLM Agent)
- Runs on the TrueForge Agent Platform hosted at `http://127.0.0.1:8790`.
- Driven by `google-gemini/gemini-3-1-flash-lite` configured with `reasoning_effort: medium`.
- Interacts with 3 MCP tool servers registered via SSE transport on ports 8791, 8792, and 8793.
- When proposing a remediation, the agent calls `validate_proposal` on port 8793 as an advisory deterministic sanity-check.
- When proposing `apply_fix`, the TrueForge platform suspends the turn in a `paused` state (`tool.approval_required`), requiring explicit human authorization (`allow` or `deny`) via the TrueForge UI or SDK.
- The action server (`apply_fix_server.py`) additionally validates incoming requests against a local Bearer token (`ACTIONS_MCP_TOKEN`).

### 2. The Python Pipeline Path (Deterministic Core)
- Executed locally via `python main.py --incident <scenario> [--demo] [--mcp]`.
- Implements a synchronous orchestrator with a parallel `ThreadPoolExecutor` for telemetry analysis.
- Evaluates evidence against pre-compiled diagnostic hypothesis templates (`KNOWN_HYPOTHESIS_TEMPLATES` in [`agents/evidence_fusion.py`](file:///c:/PROJECTS/Incident%20Response/agents/evidence_fusion.py#L35-L95)).
- Enforces human approval through an injected callback (`make_demo_approval_callback` or interactive CLI prompt).
- When `--mcp` is passed, routes through `MCPClientManager` with an internal state check that blocks execution if `state.approval_status.decision != APPROVED`.

---

## 3. Project Directory Structure

```
Incident Response/
├── main.py                             ← CLI entry point & scenario dispatcher
├── state.py                            ← State machine enum (18 states) & typed dataclasses
├── requirements.txt                    ← Core dependencies (mcp>=1.0.0, uvicorn, starlette)
├── .env.example                        ← Template for loopback bearer tokens
├── .gitignore                          ← Ignores .env, applied_fixes, backups, logs, reports
│
├── config/
│   └── mcp_config.json                 ← Stdio configuration for Python MCP client
│
├── agents/                             ← Python pipeline agent modules
│   ├── orchestrator.py                 ← Lifecycle controller & bounded retry loop
│   ├── investigation_coordinator.py    ← ThreadPoolExecutor fan-out dispatcher
│   ├── log_analyst.py                  ← Error regex matcher & onset calculator
│   ├── metrics_analyst.py              ← CSV metric threshold evaluator
│   ├── deploy_analyst.py               ← 30-minute pre-alert deploy window analyzer
│   ├── evidence_fusion.py              ← Hypothesis scoring & template evaluation
│   ├── sandbox_runner.py               ← Subprocess safety runner for onset & patterns
│   ├── remediation_planner.py          ← Remediation proposal generator
│   ├── remediation_executor.py         ← Execution enforcement & outcome recording
│   ├── verifier.py                     ← Post-fix telemetry verification
│   └── report_writer.py                ← Markdown resolution & escalation generator
│
├── mcp_client/                         ← Modular async MCP client implementation
│   ├── __init__.py                     ← Package exports
│   ├── client.py                       ← MCPClientManager with 8-step security pipeline
│   ├── connection.py                   ← Per-server connection lifecycle & stdio transport
│   └── tool_registry.py                ← DynamicToolRegistry (RBAC & schema validation)
│
├── evidence_mcp_server.py              ← MCP Server :8791 (search_logs, query_metrics, get_deploy_history)
├── apply_fix_server.py                 ← MCP Server :8792 (apply_fix with Bearer auth & allowlists)
├── incident_intel_server.py            ← MCP Server :8793 (recall, runbook, validate_proposal, verify_fix)
│
├── memory/
│   ├── memory_store.py                 ← Incident signature similarity & deduplication engine
│   ├── baseline_memory.json            ← Immutable synthetic seed records (HIST-101, HIST-102, HIST-103)
│   └── memory.json                     ← Active persisted memory store
│
├── sandbox/
│   ├── onset_check.py                  ← Subprocess temporal causality validator
│   └── pattern_check.py                ← Subprocess error-to-action consistency validator
│
├── data/
│   ├── backups/                        ← Archived memory, fixes, scripts, and reports
│   └── incidents/                      ← 6 synthetic incident scenario directories
│       ├── db_conn_leak/               ← P1 error_rate_pct on registration-api (CFG-204)
│       ├── db_conn_leak_repeat/        ← P1 recurrence testing memory recall
│       ├── bad_deploy/                 ← P1 5xx_rate_pct on checkout-api (DEPLOY-087)
│       ├── memory_leak/                ← P2 mem_used_pct on notification-service (OOM)
│       ├── decoy_deploy/               ← P1 decoy scenario for testing live TrueForge turns
│       └── retry_path/                 ← P1 registration-api scenario triggering escalation
│
├── runbooks/                           ← Operational runbook markdown files
│   ├── SKILL_bad_deploy.md
│   ├── SKILL_db_conn_leak.md
│   └── SKILL_memory_leak.md
│
├── scripts/
│   ├── reset_demo_state.ps1            ← Cleans applied_fixes and restores baseline_memory.json
│   ├── start_all.ps1                   ← Boots all 3 MCP servers + TrueForge runtime
│   ├── start_mcp_servers.ps1           ← PowerShell wrapper for MCP servers
│   ├── start_mcp.sh                    ← Bash daemon launcher for WSL / Linux
│   └── demo/
│       └── run_demo.ps1                ← Free-tier safe demonstration harness (60s cooldown)
│
├── docs/
│   ├── DEMO.md                         ← Demonstration walkthrough & free-tier failure plan
│   ├── RECORDING.md                    ← 7-shot reference video storyboard
│   └── PROJECT_EXPLANATION.md          ← This document
│
└── tests/                              ← Complete automated test suite (60 tests)
    ├── test_incident_agent.py          ← 28 core orchestrator & pipeline unit tests
    ├── test_intel_mcp.py               ← 19 incident-intel MCP tool tests
    ├── test_mcp_integration.py         ← 13 MCP client, RBAC, schema, and security tests
    └── approval/
        ├── run_alert.ts                ← TrueForge SDK turn runner & event streamer
        └── check_gate.ts               ← TrueForge approval gate test harness
```

---

## 4. State Machine: The Spine of the System

**File:** [`state.py:24-43`](file:///c:/PROJECTS/Incident%20Response/state.py#L24-L43)

The lifecycle of an incident is modeled as a strictly validated finite state machine comprising **18 discrete states**. Transitions are checked against `ALLOWED_TRANSITIONS`; any invalid state progression raises a `ValueError`.

### State Diagram

```mermaid
stateDiagram-v2
    [*] --> ALERT_RECEIVED
    ALERT_RECEIVED --> INITIALIZE_INCIDENT
    INITIALIZE_INCIDENT --> PARALLEL_INVESTIGATION
    PARALLEL_INVESTIGATION --> EVIDENCE_FUSION
    EVIDENCE_FUSION --> ROOT_CAUSE_ANALYSIS
    ROOT_CAUSE_ANALYSIS --> REMEDIATION_PLANNING
    REMEDIATION_PLANNING --> SANDBOX_VALIDATION
    SANDBOX_VALIDATION --> AWAITING_HUMAN_APPROVAL
    AWAITING_HUMAN_APPROVAL --> APPROVED
    AWAITING_HUMAN_APPROVAL --> REJECTED
    AWAITING_HUMAN_APPROVAL --> AWAITING_HUMAN_APPROVAL : EDIT loop (Max 10)
    APPROVED --> SIMULATED_EXECUTION
    SIMULATED_EXECUTION --> VERIFICATION
    VERIFICATION --> RECOVERED
    VERIFICATION --> NOT_RECOVERED
    NOT_RECOVERED --> RETRYING : retries < max_retries
    NOT_RECOVERED --> ESCALATED : retries exhausted
    RETRYING --> REMEDIATION_PLANNING
    RECOVERED --> FINAL_REPORT
    FINAL_REPORT --> CLOSED
    ALERT_RECEIVED --> ESCALATED : Insufficient evidence
    SANDBOX_VALIDATION --> ESCALATED : Sandbox validation failed
    REJECTED --> ESCALATED : Human rejected proposal
```

### Complete State Registry

| Enum Member | Purpose |
|---|---|
| `ALERT_RECEIVED` | Alert ingested from JSON payload; metadata validated. |
| `INITIALIZE_INCIDENT` | Incident record created; historical incident memory queried. |
| `PARALLEL_INVESTIGATION` | Fan-out to logs, metrics, and deploy analysts via ThreadPoolExecutor. |
| `EVIDENCE_FUSION` | Cross-correlates findings; scores and eliminates hypotheses. |
| `ROOT_CAUSE_ANALYSIS` | Selects leading hypothesis above confidence threshold. |
| `REMEDIATION_PLANNING` | Generates concrete `RemediationProposal` with risk and blast radius. |
| `SANDBOX_VALIDATION` | Executes deterministic pattern and temporal causality checks. |
| `AWAITING_HUMAN_APPROVAL` | Suspends lifecycle; presents proposal for human review. |
| `APPROVED` | Human authorization granted; clears execution gate. |
| `REJECTED` | Human rejected proposal; leads to escalation. |
| `SIMULATED_EXECUTION` | Executes remediation command via MCP or simulated direct write. |
| `VERIFICATION` | Evaluates post-fix telemetry against recovery thresholds. |
| `RECOVERED` | Target metric dropped below recovery threshold. |
| `NOT_RECOVERED` | Target metric remains degraded; evaluates retry availability. |
| `RETRYING` | Increments retry counter; requests alternative action. |
| `ESCALATED` | Terminal state for unresolvable incidents or rejected actions. |
| `FINAL_REPORT` | Compiles comprehensive incident report or escalation brief. |
| `CLOSED` | Terminal state for successfully resolved and verified incidents. |

---

## 5. Entry Points & CLI Workflow

**File:** [`main.py`](file:///c:/PROJECTS/Incident%20Response/main.py)

The CLI entry point parses command-line flags and routes execution to the `IncidentOrchestrator`:

```powershell
# Automated Demo Execution (Auto-Approve)
python main.py --incident db_conn_leak --demo

# Interactive CLI Approval Prompt
python main.py --incident db_conn_leak

# Simulated Operator Edit Followed by Approval
python main.py --incident bad_deploy --demo-edit

# Operator Rejection Leading to Immediate Escalation
python main.py --incident memory_leak --demo-reject

# Fault Injection: Simulate a 6-Second Metrics Analyst Timeout
python main.py --incident db_conn_leak --inject-timeout --demo

# Enable External MCP Tool Mode (via stdio client)
python main.py --incident db_conn_leak --mcp --demo
```

### Supported Incident Scenario Mapping

[`main.py:33-40`](file:///c:/PROJECTS/Incident%20Response/main.py#L33-L40) defines the known incident directory mapping:
- `db_conn_leak` $\to$ `data/incidents/db_conn_leak`
- `db_conn_leak_repeat` $\to$ `data/incidents/db_conn_leak_repeat`
- `bad_deploy` $\to$ `data/incidents/bad_deploy`
- `memory_leak` $\to$ `data/incidents/memory_leak`
- `decoy_deploy` $\to$ `data/incidents/decoy_deploy`
- `retry_path` $\to$ `data/incidents/retry_path`

---

## 6. The Core Orchestrator

**File:** [`agents/orchestrator.py`](file:///c:/PROJECTS/Incident%20Response/agents/orchestrator.py)

The `IncidentOrchestrator` controls execution flow through a linear pipeline with an inner **bounded retry loop** surrounding remediation planning, sandbox validation, approval, execution, and verification.

### Key Pipeline Execution Steps
1. **Load Alert**: Ingests `alert.json` into an `AlertDetails` object.
2. **Initialize Incident**: Sets status to `ALERT_RECEIVED`, then `INITIALIZE_INCIDENT`.
3. **Memory Consultation**: Queries `MemoryStore.find_similar()` to retrieve prior resolutions for this incident signature.
4. **Parallel Investigation**: Dispatches logs, metrics, and deploy analysts via `investigation_coordinator.py`.
5. **Evidence Fusion**: Corroborates evidence and scores hypotheses. If evidence is inconclusive (< 0.40 confidence) or unknown, transitions directly to `ESCALATED`.
6. **Bounded Retry Loop** (Max retries = 1):
   - **Plan**: Generates a `RemediationProposal`.
   - **Sandbox**: Runs subprocess checks (`onset_check.py`, `pattern_check.py`). If checks fail, transitions to `ESCALATED`.
   - **Approval**: Halts at `AWAITING_HUMAN_APPROVAL`.
   - **Execution**: If `APPROVED`, transitions to `SIMULATED_EXECUTION` and calls `remediation_executor.py`.
   - **Verification**: Evaluates post-fix telemetry via `verifier.py`.
     - If `RECOVERED` $\to$ breaks out to report generation.
     - If `NOT_RECOVERED` and retries remain $\to$ transitions to `RETRYING` and loops back with alternative action.
     - If `NOT_RECOVERED` and retries exhausted $\to$ transitions to `ESCALATED`.
7. **Reporting & Closure**: Writes `report.md` (or `escalation_summary.md`), saves resolution to `memory.json`, and transitions to `CLOSED`.

---

## 7. Parallel Investigation Layer

**File:** [`agents/investigation_coordinator.py`](file:///c:/PROJECTS/Incident%20Response/agents/investigation_coordinator.py)

To minimize investigation latency, the coordinator dispatches the three analyst routines concurrently using `concurrent.futures.ThreadPoolExecutor(max_workers=3)`.

### Fault Isolation & Timeout Handling
- **Timeout Bound**: Each analyst has an execution budget of 5.0 seconds ([`investigation_coordinator.py:32`](file:///c:/PROJECTS/Incident%20Response/agents/investigation_coordinator.py#L32)).
- **Exception Isolation**: If an analyst raises an unhandled exception, it is caught and wrapped into an `AnalystExecutionResult(success=False, error=...)`. The remaining analysts continue uninterrupted.
- **Degraded Scoring**: If metrics collection fails or times out, the system penalizes hypothesis confidence by 15% (`confidence *= 0.85`), but proceeds using logs and deployment history.

---

## 8. The Three Investigation Analysts

Each analyst supports **dual-mode execution**: it queries the MCP evidence server if an MCP client is active, and falls back to local file parsing otherwise.

### 1. Log Analyst ([`agents/log_analyst.py`](file:///c:/PROJECTS/Incident%20Response/agents/log_analyst.py))
- **MCP Tool**: `search_logs(incident_id, query, limit)`
- **Local Fallback**: Scans `app.log` line-by-line for 5 known error patterns:
  - `connection pool exhausted`
  - `NullPointerException`
  - `OutOfMemoryError`
  - `timeout connecting`
  - `HikariPool`
- Extracts first-seen timestamp, last-seen timestamp, error count, and top signature.

### 2. Metrics Analyst ([`agents/metrics_analyst.py`](file:///c:/PROJECTS/Incident%20Response/agents/metrics_analyst.py))
- **MCP Tool**: `query_metrics(incident_id, metric, threshold)`
- **Local Fallback**: Evaluates `metrics.csv` against per-metric threshold ceilings:
  - `error_rate_pct` > 2.0%
  - `5xx_rate_pct` > 2.0%
  - `db_connections_active` > 9
  - `mem_used_pct` > 85.0%
  - `latency_p99_ms` > 500 ms
- Identifies earliest anomaly timestamp and peak values.

### 3. Deploy Analyst ([`agents/deploy_analyst.py`](file:///c:/PROJECTS/Incident%20Response/agents/deploy_analyst.py))
- **MCP Tool**: `get_deploy_history(incident_id, service, window_minutes)`
- **Deploy Window Difference**:
  - **Python Local Analyst**: Filters events within a tight **30-minute pre-alert window** ([`deploy_analyst.py:39`](file:///c:/PROJECTS/Incident%20Response/agents/deploy_analyst.py#L39)).
  - **TrueForge Evidence MCP Server**: Uses a default **240-minute window (4 hours)** ([`evidence_mcp_server.py:245`](file:///c:/PROJECTS/Incident%20Response/evidence_mcp_server.py#L245)).
  - *Design Rationale*: The MCP server window is widened so LLM agents can discover slow-accumulating issues (such as gradual memory leaks configured hours before failure), whereas the Python pipeline relies on focused 30-minute lookbacks for immediate crash signatures.

---

## 9. Evidence Fusion & Hypothesis Scoring

**File:** [`agents/evidence_fusion.py`](file:///c:/PROJECTS/Incident%20Response/agents/evidence_fusion.py)

`EvidenceFusion` corroborates evidence across analysts to score and rank root cause hypotheses.

### Diagnostic Hypothesis Templates
The Python pipeline defines templates exclusively for 3 incident types in `KNOWN_HYPOTHESIS_TEMPLATES` ([`evidence_fusion.py:35-95`](file:///c:/PROJECTS/Incident%20Response/agents/evidence_fusion.py#L35-L95)):
1. `db_conn_leak`: Config reduction (H1, 0.85), code leak (H2, 0.70), traffic spike (H3, 0.35), downstream timeout (H4, 0.30).
2. `bad_deploy`: Bad code deploy (H1, 0.85), config breakage (H2, 0.70), database failure (H3, 0.35).
3. `memory_leak`: Unbounded heap growth (H1, 0.85), memory regression deploy (H2, 0.70), traffic surge (H3, 0.30).

> [!IMPORTANT]
> For any scenario outside these three families (e.g., `decoy_deploy`, `retry_path`), `evidence_fusion.py` matches 0 hypotheses and records:
> `"Unknown incident scenario '<type>'; no diagnostic templates found."`
> The orchestrator immediately transitions to `ESCALATED` with **0% confidence**, safely avoiding unverified action proposals.

### Confidence Scores from Fresh Verified Runs

| Scenario | Incident ID | Service | Selected Hypothesis | Real Confidence | Action Proposed |
|---|---|---|---|:---:|---|
| `db_conn_leak` | `IR-001` | `registration-api` | Config change reduced connection pool | **98%** | `revert_config` (`CFG-204`) |
| `bad_deploy` | `IR-003` | `checkout-api` | Bad code deploy causing application crash/NPE | **98%** | `rollback_deploy` (`DEPLOY-087`) |
| `memory_leak` | `IR-004` | `notification-service` | Application memory leak (unbounded heap / GC overhead) | **88%** | `restart_service` (None) |
| `retry_path` | `IR-006` | `registration-api` | Inconclusive / No diagnostic templates | **0%** | `escalate_to_human` |

---

## 10. Deterministic Sandbox & Causality Windows

**Files:** [`sandbox/onset_check.py`](file:///c:/PROJECTS/Incident%20Response/sandbox/onset_check.py), [`state.py:48-93`](file:///c:/PROJECTS/Incident%20Response/state.py#L48-L93)

To prevent hallucinations and speculative fixes, remediation proposals are verified by out-of-process deterministic sandbox scripts before reaching human approvers.

### Onset Causality Windows
Temporal causality requires that a suspect configuration or deployment change occurred **before** error onset ($\Delta t \ge 0$), and within a heuristic window determined by `get_causality_window_seconds()` ([`state.py:65-81`](file:///c:/PROJECTS/Incident%20Response/state.py#L65-L81)):

| Incident & Change Type | Allowable Window | Reason |
|---|:---:|---|
| Code Deploy with Runtime Exceptions (`deploy` + NPE) | **300 s (5 min)** | Bad code causes immediate crashes on startup or rollover. |
| Config Changes with Connection Pools (`config_change` + Pool) | **900 s (15 min)** | Pool saturation manifests as connections slowly exhaust. |
| Config Changes with Gradual Memory Leaks (`config_change` + OOM) | **14,400 s (4 hr)** | Memory leaks take hours of sustained allocation to exceed heap limits. |
| Default Unclassified Window | **600 s (10 min)** | Standard baseline window for generic incidents. |

### Skipping Causality on Omitted `change_id`
In [`incident_intel_server.py:308-326`](file:///c:/PROJECTS/Incident%20Response/incident_intel_server.py#L308-L326), Check C evaluates temporal causality by finding the change matching `change_id` in `deploys.json`.
- When `change_id` is specified (mandatory for `revert_config` and `rollback_deploy`), temporal causality is strictly enforced.
- When `change_id` is omitted (standard for `restart_service` or `scale_down`), the temporal causality check is **automatically skipped** and noted as not applicable, allowing service restarts without an associated deploy event.

---

## 11. Remediation Planning & Action Rules

**File:** [`agents/remediation_planner.py`](file:///c:/PROJECTS/Incident%20Response/agents/remediation_planner.py)

Remediation proposals are constrained to an explicit allowlist of four deterministic actions:

| Action | Risk | Typical Target | Blast Radius | Change ID Required? |
|---|:---:|---|---|:---:|
| `revert_config` | Medium | `registration-api` | Brief connection reset (~2-5s transient) | **Yes** |
| `rollback_deploy` | High | `checkout-api` | Rolling pod rollover (~30-60s degraded capacity) | **Yes** |
| `restart_service` | Medium | `notification-service` | In-flight requests retry during graceful shutdown | No |
| `scale_down` | High | Any service | Reduced capacity; queue latency increases | No |

### Bounded Retry Action Switching
If an initial remediation fails verification, the planner avoids repeating the same failed action:
- `revert_config` $\to$ falls back to `restart_service`
- `rollback_deploy` $\to$ falls back to `restart_service`
- `restart_service` $\to$ falls back to `scale_down`

---

## 12. Approval Gates & Defense-in-Depth Layers

The system provides dual, isolated approval mechanisms depending on the execution path:

```
[PATH A: Python Pipeline Execution]
  1. Orchestrator Callback Gate (agents/orchestrator.py:168)
     - Suspends lifecycle in AWAITING_HUMAN_APPROVAL.
     - Demands explicit ApprovalDecision.APPROVED from injected callback or CLI.
  2. MCP Client Verification Gate (mcp_client/client.py:270)
     - Blocks any ACTION tool call unless state.approval_status.decision == "APPROVED".

[PATH B: TrueForge Agent Platform Execution]
  1. TrueForge Manifest Approval Gate (manifest.mcp_servers[2].require_approval_for_tools: ["apply_fix"])
     - The TrueForge runtime pauses turn execution upon calling apply_fix.
     - Emits tool.approval_required event; resumes only upon user allow/deny.
  2. Local Action Server Allowlist (apply_fix_server.py:38-52)
     - Hard checks action in ALLOWED_ACTIONS and target in ALLOWED_TARGETS.
  3. Loopback Bearer Authentication (apply_fix_server.py:55-75)
     - Requires Authorization: Bearer <ACTIONS_MCP_TOKEN> on all requests.
  4. Pre-Execution Intel Advisory (incident_intel_server.py:150-350)
     - Agent calls validate_proposal to detect mismatches or causality errors prior to proposing apply_fix.
```

---

## 13. Remediation Execution & Simulation Model

**Files:** [`apply_fix_server.py`](file:///c:/PROJECTS/Incident%20Response/apply_fix_server.py), [`data/incidents/*/outcomes.json`](file:///c:/PROJECTS/Incident%20Response/data/incidents/bad_deploy/outcomes.json)

Remediation actions do not modify production infrastructure. When `apply_fix` executes:
1. Validates `action` $\in$ `{"revert_config", "rollback_deploy", "restart_service", "scale_down"}`.
2. Validates `target` $\in$ `{"checkout-api", "registration-api", "notification-service"}`.
3. Generates a unique `operation_id` (UUID4).
4. Appends an audit record to `applied_fixes.jsonl`:
   ```json
   {
     "operation_id": "897f6048-118a-424f-811b-4a12248a47c7",
     "timestamp": "2026-11-22T10:31:38.418Z",
     "action": "rollback_deploy",
     "target": "checkout-api",
     "change_id": "DEPLOY-087",
     "reason": "Bad code deploy causing application crash/NPE",
     "status": "simulated_applied"
   }
   ```

### The Simulated Outcome Model (`outcomes.json`)
Each incident scenario contains an `outcomes.json` file defining deterministic telemetry responses:
```json
{
  "_comment": "SIMULATED outcome model for incident verification. Maps applied remediation actions to post-fix metric telemetry.",
  "service": "checkout-api",
  "metric": "5xx_rate_pct",
  "threshold": 2.0,
  "outcomes": [
    {
      "action": "rollback_deploy",
      "change_id": "DEPLOY-087",
      "post_fix_value": 0.35,
      "verdict": "recovered",
      "reasoning": "Rolling back DEPLOY-087 restored stable release; 5xx_rate_pct dropped to 0.35%."
    }
  ]
}
```

---

## 14. Post-Remediation Telemetry Verification

**Files:** [`agents/verifier.py`](file:///c:/PROJECTS/Incident%20Response/agents/verifier.py), [`incident_intel_server.py:440-498`](file:///c:/PROJECTS/Incident%20Response/incident_intel_server.py#L440-L498)

Following remediation execution, the verifier inspects post-fix telemetry against the recovery threshold:
- `RECOVERED`: Metric dropped below threshold (e.g., error rate 0.35% < 2.0%). Advances to `FINAL_REPORT` $\to$ `CLOSED`.
- `PARTIALLY_RECOVERED`: Metric improved but remains above safe thresholds (e.g., memory usage 75% vs 80% ceiling). Triggers retry.
- `STILL_FAILING`: Remediation had no effect. Triggers retry or escalation.

---

## 15. Incident Memory & Similarity Deduplication

**File:** [`memory/memory_store.py`](file:///c:/PROJECTS/Incident%20Response/memory/memory_store.py)

The memory system persists incident resolutions to prevent redundant investigation of recurring incidents.

### Similarity Algorithm
Matches incident signatures using a combined score:
$$\text{Score} = 0.70 \times \text{Jaccard}(Q_{\text{sig}}, R_{\text{sig}}) + 0.30 \times \text{Containment}(Q_{\text{tokens}}, R_{\text{tokens}})$$
- If $\text{Score} \ge 0.45$, the past resolution is recalled.
- Approver notes (e.g., *"Require rolling restart constraint"*) are surfaced in the approval checkpoint UI.
- Storing an existing `incident_id` updates the record in-place, preventing memory file bloat.

### Baseline Seed Records
To ensure tests and demos operate cleanly without cross-contaminating scenario IDs, [`memory/baseline_memory.json`](file:///c:/PROJECTS/Incident%20Response/memory/baseline_memory.json) contains synthetic historical records:
- `HIST-101`: Database connection pool exhaustion (`revert_config`)
- `HIST-102`: Memory leak on worker pool (`restart_service`)
- `HIST-103`: Bad deploy regression on gateway (`rollback_deploy`)

---

## 16. Markdown Incident Reporting

**File:** [`agents/report_writer.py`](file:///c:/PROJECTS/Incident%20Response/agents/report_writer.py)

The report writer generates persistent Markdown documentation in the incident directory:
1. **`report.md`**: Generated upon successful resolution (`CLOSED`). Details incident summary, complete timeline, evidence items, hypothesis rankings, sandbox validation output, approver decision notes, and post-fix health metrics.
2. **`escalation_summary.md`**: Generated upon `ESCALATED`. Summarizes failure reasons, gathered telemetry, partial hypotheses, and recommended manual actions for on-call engineers.

---

## 17. MCP Servers & Protocol Transport

The project operates three specialized Model Context Protocol (MCP) servers using Server-Sent Events (SSE) bound strictly to `127.0.0.1`:

| Server Name | Port | Transport | Auth Required | Tools Exposed |
|---|:---:|:---:|:---:|---|
| `incident-evidence` | `8791` | SSE | None (Read-only) | `search_logs`, `query_metrics`, `get_deploy_history` |
| `incident-actions` | `8792` | SSE | `Bearer <ACTIONS_MCP_TOKEN>` | `apply_fix` |
| `incident-intel` | `8793` | SSE | `Bearer <ACTIONS_MCP_TOKEN>` | `recall_similar_incidents`, `get_runbook`, `validate_proposal`, `verify_fix` |

---

## 18. Synthetic Incident Scenarios

The repository includes **6 fully specified incident scenarios** under `data/incidents/`:

| Scenario Directory | Incident ID | Target Service | Severity | Triggering Metric | Suspect Change | Expected Remediation |
|---|:---:|---|:---:|---|:---:|---|
| `db_conn_leak` | `IR-001` | `registration-api` | P1 | `error_rate_pct` (21.3%) | `CFG-204` | `revert_config` |
| `db_conn_leak_repeat` | `IR-002` | `registration-api` | P1 | `error_rate_pct` (21.3%) | `CFG-204` | `revert_config` (Recalls Memory) |
| `bad_deploy` | `IR-003` | `checkout-api` | P1 | `5xx_rate_pct` (15.2%) | `DEPLOY-087` | `rollback_deploy` |
| `memory_leak` | `IR-004` | `notification-service` | P2 | `mem_used_pct` (94.1%) | None (OOM) | `restart_service` |
| `decoy_deploy` | `IR-005` | `checkout-api` | P1 | `5xx_rate_pct` (24.6%) | `DEPLOY-092` | `rollback_deploy` (Live Demo Turn) |
| `retry_path` | `IR-006` | `registration-api` | P1 | `error_rate_pct` (22.4%) | `CFG-221` | Escalation (No Templates) |

---

## 19. Verification Test Suites

Automated unit and integration tests are executed via `python -m unittest discover -s tests -p "test_*.py"`.
**Total Test Count:** **60 tests, 0 failures**.

```
tests/
├── test_incident_agent.py   (28 Tests)
│   - Alert parsing, timeline event generation, state transition validation
│   - ThreadPoolExecutor parallel execution & exception isolation
│   - 5.0-second slow analyst timeout handling & degraded metrics penalty
│   - Onset calculation, temporal causality windows (300s, 900s, outside window)
│   - Evidence fusion hypothesis scoring & elimination
│   - Memory store similarity scoring, containment, and deduplication
│   - Orchestrator happy path, timeout recovery, demo-edit loop, demo-reject escalation
│   - Unknown incident scenario fallback to escalation
│
├── test_intel_mcp.py        (19 Tests)
│   - Runbook retrieval, path traversal protection, unknown runbook handling
│   - Historical memory recall, ambiguous service handling
│   - validate_proposal: valid db_conn_leak, valid bad_deploy, missing change_id,
│     inconsistent action, change_id not found, ambiguous service
│   - Causality window boundary heuristics (300s, 900s, 14400s, 600s)
│   - verify_fix: correct fix, wrong action, partial fix, missing outcomes, missing file
│
└── test_mcp_integration.py  (13 Tests)
    - Stdio MCP client connection and dynamic tool discovery
    - DynamicToolRegistry registration, lookup, and RBAC enforcement
    - JSON schema input validation and control character sanitization
    - Credential and token redaction in mcp_audit.jsonl
    - Approval gate enforcement on ACTION tools (blocked without APPROVED state)
    - Orchestrator end-to-end integration with active MCPClientManager
```

---

## 20. TrueForge SDK & Approval-Gate Testing

**Directory:** [`tests/approval/`](file:///c:/PROJECTS/Incident%20Response/tests/approval/)

A dedicated TypeScript test harness validates the autonomous TrueForge agent running at `http://127.0.0.1:8790`:

```powershell
# Auto-approve flow on decoy_deploy:
npx tsx tests/approval/check_gate.ts approve --scenario decoy_deploy --auto

# Reject flow on decoy_deploy (verifies line count unchanged & escalation emitted):
npx tsx tests/approval/check_gate.ts reject --scenario decoy_deploy

# Security gate bypass test (attempts direct tool invocation without approval):
npx tsx tests/approval/check_gate.ts no-bypass
```

---

## 21. End-to-End Walkthrough

When running `python main.py --incident db_conn_leak --demo --mcp`:

```
T+0.0s  CLI Entry: main.py parses arguments; initializes IncidentOrchestrator.
T+0.1s  MCP Setup: MCPClientManager connects via stdio to incident-evidence and incident-actions;
        registers 4 tools in DynamicToolRegistry.
T+0.2s  Init: Loads alert.json (IR-001, registration-api, error_rate 21.3%).
        MemoryStore matches HIST-101 ("revert_config on registration-api").
T+0.3s  Parallel Investigation:
        - logs: 129 HikariPool errors found.
        - metrics: error_rate peak 24.0%, active connections 10.
        - deploys: config_change CFG-204 at T-8min found in pre-alert window.
T+0.5s  Evidence Fusion:
        - H1 (Config change reduced pool) corroborated; onset check passes (delta 120s <= 900s).
        - Final confidence: 98%. Leading root cause selected.
T+0.6s  Remediation Planning: Generates proposal for revert_config on registration-api (CFG-204).
T+0.8s  Sandbox Validation: Subprocess pattern and onset checks return PASSED.
T+0.9s  Approval Gate: Pauses at AWAITING_HUMAN_APPROVAL. Demo callback returns APPROVED.
T+1.0s  Execution: remediation_executor invokes apply_fix over MCP.
        - Security checks 1-5 pass; record appended to applied_fixes.jsonl.
T+1.1s  Verification: verifier queries post-fix telemetry; metric dropped to 0.35% (threshold 2.0%).
        Verdict: RECOVERED.
T+1.2s  Closure: report.md written to data/incidents/db_conn_leak/; resolution saved to memory.json.
        Lifecycle status: CLOSED.
```

---

## 22. Design Decisions & System Trade-Offs

| Decision | Rationale & Trade-off |
|---|---|
| **Explicit 18-State Machine** | Eliminates ambiguous agent states and race conditions. *Trade-off:* Every valid state transition must be pre-declared in `ALLOWED_TRANSITIONS`. |
| **Simulated Execution Ledger** | Ensures operations remain purely simulated without altering real servers. *Trade-off:* Requires realistic synthetic telemetry models. |
| **Dual Investigation Windows** | The TrueForge evidence tool looks back 240 minutes; the Python deploy analyst uses 30 minutes and can miss slow-onset changes (known limitation, not a design choice). |
| **Deterministic Sandboxing** | Out-of-process subprocess checks prevent prompt-injection or hallucinated action approvals. |
| **Strict Action/Target Allowlists** | Even an authorized agent cannot execute arbitrary bash commands or modify unapproved microservices. |
| **Token-Based Signature Memory** | Fast, local Jaccard word-overlap matching without external vector database dependencies. |
| **Preloaded Tool Schemas** | Preloading schemas directly into the TrueForge manifest cuts 3-6 exploratory model calls per turn, protecting free-tier rate limits. |

---

## 23. Verification Log

Every assertion, file path, line range, and configuration parameter in this document was verified against the active codebase on 2026-11-22:

| Document Section | Repo Source File | Verified Lines / Attributes |
|---|---|---|
| **Section 1: Key Properties** | [`state.py`](file:///c:/PROJECTS/Incident%20Response/state.py) | L24-43 (18 states enum `IncidentStatus`) |
| | [`apply_fix_server.py`](file:///c:/PROJECTS/Incident%20Response/apply_fix_server.py) | L38-52 (allowlists), L55-75 (`BearerAuthMiddleware`) |
| **Section 2: Architecture** | [`agents/orchestrator.py`](file:///c:/PROJECTS/Incident%20Response/agents/orchestrator.py) | L168 (`_handle_approval_loop`), L230-260 (retry loop) |
| | [`mcp_client/client.py`](file:///c:/PROJECTS/Incident%20Response/mcp_client/client.py) | L270 (ACTION approval gate), L290-320 (audit log & redaction) |
| **Section 4: State Machine** | [`state.py`](file:///c:/PROJECTS/Incident%20Response/state.py) | L24-43 (18 states verified), L145-175 (`ALLOWED_TRANSITIONS`) |
| **Section 5: Entry Point** | [`main.py`](file:///c:/PROJECTS/Incident%20Response/main.py) | L33-40 (`INCIDENT_DIR_MAP` covering all 6 scenarios) |
| **Section 7: Investigation** | [`agents/investigation_coordinator.py`](file:///c:/PROJECTS/Incident%20Response/agents/investigation_coordinator.py) | L32 (`timeout_per_agent_s=5.0`), L53-75 (`ThreadPoolExecutor`) |
| **Section 8: Deploy Window** | [`agents/deploy_analyst.py`](file:///c:/PROJECTS/Incident%20Response/agents/deploy_analyst.py) | L39 (30-minute pre-alert window) |
| | [`evidence_mcp_server.py`](file:///c:/PROJECTS/Incident%20Response/evidence_mcp_server.py) | L245 (`window_minutes: int = 240`) |
| **Section 9: Confidence Scores** | Fresh runs of `main.py --demo` | 98% (`db_conn_leak`), 98% (`bad_deploy`), 88% (`memory_leak`), 0% (`retry_path`) |
| | [`agents/evidence_fusion.py`](file:///c:/PROJECTS/Incident%20Response/agents/evidence_fusion.py) | L35-95 (`KNOWN_HYPOTHESIS_TEMPLATES` only covers 3 families) |
| **Section 10: Causality Windows** | [`state.py`](file:///c:/PROJECTS/Incident%20Response/state.py) | L48-81 (`300s`, `900s`, `14400s`, `600s` heuristics) |
| | [`incident_intel_server.py`](file:///c:/PROJECTS/Incident%20Response/incident_intel_server.py) | L308-326 (omitting `change_id` skips causality check) |
| **Section 13: Simulated Outcomes** | [`data/incidents/*/outcomes.json`](file:///c:/PROJECTS/Incident%20Response/data/incidents/bad_deploy/outcomes.json) | L1-5 (`_comment`: "SIMULATED outcome model") |
| **Section 15: Memory Store** | [`memory/memory_store.py`](file:///c:/PROJECTS/Incident%20Response/memory/memory_store.py) | L65-98 (Jaccard + containment scoring formula) |
| | [`memory/baseline_memory.json`](file:///c:/PROJECTS/Incident%20Response/memory/baseline_memory.json) | Synthetic records `HIST-101`, `HIST-102`, `HIST-103` |
| **Section 17: MCP Servers** | [`start_mcp.sh`](file:///c:/PROJECTS/Incident%20Response/start_mcp.sh) | Ports 8791 (evidence), 8792 (actions), 8793 (intel) |
| **Section 18: Scenarios** | [`data/incidents/*/alert.json`](file:///c:/PROJECTS/Incident%20Response/data/incidents/db_conn_leak/alert.json) | Verified IDs `IR-001` through `IR-006` and services |
| **Section 19: Test Count** | `python -m unittest discover` | Exactly 60 tests (28 core + 19 intel + 13 integration) |
| **Section 20: TrueForge Agent** | `GET /api/v1/agents/{id}` | Model: `google-gemini/gemini-3-1-flash-lite`, port 8790 |

