# Incident Response Agent

> [!NOTE]
> Autonomous on-call first responder built for the **Code Relay 5.0** hackathon. All telemetry, logs, metrics, deploys, and execution actions are **simulated**. No real cloud or production infrastructure is altered.

An automated incident response system that investigates alerts, queries multi-source telemetry in parallel, isolates root causes with deterministic temporal and pattern guardrails, recalls past incident resolutions, and enforces mandatory human approval before taking remediation action.

---

## Architecture Overview

```mermaid
flowchart TD
    subgraph TF_RUNTIME["TrueForge Agent Platform (Port 8790)"]
        TF_AGENT["TrueForge Agent Manifest\n(google-gemini/gemini-3-1-flash-lite)"]
        TF_GATE["Runtime Approval Gate\n(require_approval_for_tools: apply_fix)"]
        TF_PRELOAD["Preloaded Tool Schemas\n(Zero exploratory list_tools roundtrips)"]
    end

    subgraph MCP_TIER["Model Context Protocol Servers (SSE on 127.0.0.1)"]
        S1["incident-evidence :8791\nsearch_logs, query_metrics, get_deploy_history"]
        S2["incident-actions :8792\napply_fix (Bearer token auth required)"]
        S3["incident-intel :8793\nrecall, runbook, validate_proposal, verify_fix"]
    end

    subgraph PY_PIPELINE["Deterministic Python Pipeline (CLI & Tests)"]
        PY_ORC["IncidentOrchestrator\n(agents/orchestrator.py)"]
        PY_COORD["InvestigationCoordinator\n(ThreadPoolExecutor)"]
        PY_FUSION["EvidenceFusion\n(Hypothesis Scoring)"]
        PY_MEM["MemoryStore\n(memory/baseline_memory.json)"]
        PY_GATE["Orchestrator Callback & MCP Client Gate"]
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

---

## Infrastructure: 3 MCP Servers + TrueForge Runtime

The system operates across four local loopback services:
- **Port 8790**: TrueForge Agent Platform runtime (`@truefoundry/trueforge`).
- **Port 8791**: `incident-evidence` MCP Server (SSE, read-only telemetry tools).
- **Port 8792**: `incident-actions` MCP Server (SSE, Bearer token auth, `apply_fix`).
- **Port 8793**: `incident-intel` MCP Server (SSE, Bearer token auth, memory recall, runbooks, `validate_proposal`, `verify_fix`).

---

## Safety Model: Defense-in-Depth per Path

Remediation safety is enforced by strict, isolated controls depending on the execution path. In both paths, every remediation (rollback, restart, scale-down, config change) goes through one tool, `apply_fix`. TrueForge pauses for a human decision; rejecting leaves the ledger untouched and the agent escalates. `validate_proposal` is advisory; the human gate is the hard control.

| Defense Layer | Python Pipeline Path | TrueForge Platform Path |
|---|---|---|
| **Human Approval Gate** | Lifecycle pauses at `AWAITING_HUMAN_APPROVAL`; requires explicit callback approval ([`agents/orchestrator.py:168`](file:///c:/PROJECTS/Incident%20Response/agents/orchestrator.py#L168)). | TrueForge suspends turn with `tool.approval_required`; resumes only upon human `allow` or `deny`. Rejecting leaves ledger untouched and agent escalates. |
| **Tool Execution Gate** | `MCPClientManager` blocks `apply_fix` unless `state.approval_status.decision == APPROVED` ([`mcp_client/client.py:270`](file:///c:/PROJECTS/Incident%20Response/mcp_client/client.py#L270)). | Server enforces `Authorization: Bearer <ACTIONS_MCP_TOKEN>` header on loopback-only action server ([`apply_fix_server.py:55-75`](file:///c:/PROJECTS/Incident%20Response/apply_fix_server.py#L55-L75)). |
| **Deterministic Guardrails** | Subprocess checks (`onset_check.py`, `pattern_check.py`) evaluate proposals. | Advisory tool `validate_proposal` on port 8793 evaluates temporal causality and error patterns before the LLM calls `apply_fix`. The human gate is the hard control. |
| **Action & Target Allowlists** | Hard-coded action and target validation in `remediation_planner.py`. | Server-side allowlist in `apply_fix_server.py` rejects unlisted targets or commands. |

---

## Prerequisites

- **Python**: $\ge 3.10$ (`pip install -r requirements.txt`)
- **Node.js**: $\ge 22.14$ (for TrueForge SDK and TypeScript test harness)
- **WSL / Linux** (optional): Recommended for background daemon persistence with `start_mcp.sh`.
- **TrueForge Platform**: Installed locally via `npx @truefoundry/trueforge`.

---

## Cold-Boot Quickstart

A fresh repository clone must initialize its demo state and loopback tokens before running:

```powershell
# 1. Reset demo state to clean baseline (restores baseline_memory.json, clears applied_fixes.jsonl)
powershell -ExecutionPolicy Bypass -File scripts\reset_demo_state.ps1

# 2. Configure environment tokens from template
Copy-Item .env.example .env
# Edit .env and supply secret tokens for ACTIONS_MCP_TOKEN and INTEL_MCP_TOKEN

# 3. Boot all services (3 MCP servers on 8791, 8792, 8793 + TrueForge on 8790)
powershell -ExecutionPolicy Bypass -File start_all.ps1

# 4. Run local Python demo pipeline (LLM-free, deterministic execution)
python main.py --incident db_conn_leak --demo
```

### Demonstration Guide

For the ordered live presentation sequence, free-tier rate limit failure plans, and spoken talk tracks, refer to **[`docs/DEMO.md`](file:///c:/PROJECTS/Incident%20Response/docs/DEMO.md)**. Interactive demo execution:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1
```

---

## Running Verification Tests

The repository includes a comprehensive 60-test automated suite covering orchestrator logic, intelligence tools, and MCP client RBAC:

```bash
# Run all 60 Python unit & integration tests
python -m unittest discover -s tests -p "test_*.py"

# Run automated TrueForge approval gate tests (requires running TrueForge on :8790)
npx tsx tests/approval/check_gate.ts approve --auto --scenario decoy_deploy
npx tsx tests/approval/check_gate.ts reject --auto --scenario decoy_deploy
npx tsx tests/approval/check_gate.ts no-bypass --auto --scenario decoy_deploy
```

---

## Known Limitations

1. **Simulation Model**: All remediation actions append to `applied_fixes.jsonl`; `verify_fix` reads a scripted simulated outcome model in `data/incidents/*/outcomes.json`.
2. **Diagnostic Templates**: The Python pipeline diagnostic engine (`evidence_fusion.py`) only defines hypothesis templates for three scenario families (`db_conn_leak`, `bad_deploy`, and `memory_leak`) and escalates on other incident families (for example `decoy_deploy`, `retry_path`).
3. **Investigation Windows**: The TrueForge evidence tool looks back 240 minutes; the Python deploy analyst uses 30 minutes and can miss slow-onset changes (known limitation, not a design choice).
4. **Loopback Binding**: MCP servers and TrueForge bind strictly to `127.0.0.1` and are not intended for unauthenticated public network exposure.
5. **Free-Tier Model Quotas & Calls**: The TrueForge agent runs on `google-gemini/gemini-3-1-flash-lite`. A live turn takes about 6-7 model calls and 8 tool calls, roughly 35-50k input tokens in total (varies by run). Demo scripts enforce a 60-second cooldown between live turns.
