# TrueForge Agentic Incident Response Integration

This document outlines the architecture, setup, and verification of the TrueForge runtime integration for the Incident Response Agent (Code Relay 5.0 — *Agentic AI & Automation with TrueForge* track).

---

## 1. Architecture Overview

TrueForge acts as the agent harness and runtime host. It orchestrates turn loops, tool invocation, sub-agent spawning, and enforces the **Human-in-the-Loop Approval Gate** before sensitive actions can execute.

```mermaid
flowchart TD
    User["Developer / SRE / Test Harness"] -->|Alert JSON / Turn Stream| TF["TrueForge Agent Harness (:8790)"]
    
    subgraph TrueForge Runtime
        TF --> Orchestrator["incident-orchestrator Agent"]
    end

    subgraph Synthetic & Intelligence MCP Servers
        EvidenceMCP["incident-evidence Server (:8791 SSE)<br>search_logs, query_metrics, get_deploy_history"]
        IntelMCP["incident-intel Server (:8793 SSE)<br>recall_similar_incidents, validate_proposal, get_runbook"]
        ActionsMCP["incident-actions Server (:8792 SSE)<br>apply_fix"]
    end

    subgraph Defense Layer 0: Advisory Guardrails
        Orchestrator -->|Read Queries| EvidenceMCP
        Orchestrator -->|Recall Past Fixes & Runbooks| IntelMCP
        Orchestrator -->|Verify Proposal Causality & Patterns| IntelMCP
    end

    subgraph Defense Layer 1: TrueForge Platform Gate
        Orchestrator -.->|Turn PAUSES on destructive tool| Gate{"Human Approval Gate<br>(Approve / Reject)"}
    end

    subgraph Defense Layer 2: Action & Target Whitelist
        ActionsMCP --> ActionValidation{"Allowed Action &<br>Allowed Target Check"}
        ActionValidation -->|Valid & Approved| FixLog[("applied_fixes.jsonl<br>(SIMULATION)")]
        ActionValidation -->|Unknown Action / Target| RejectReport["Status: rejected"]
    end

    Gate -->|Allowed| ActionsMCP
    Gate -->|Denied| Escalate["Escalate to Human & Halt"]
```

> [!NOTE]
> **Advisory vs. Hard Controls:** `validate_proposal` on `incident-intel` runs deterministic Python sandbox checks (temporal causality and regex error-pattern matching) to advise the LLM before remediation. While the agent's instructions mandate checking this tool, it is technically an *advisory guardrail* at the cognitive level. The only immutable, platform-enforced hard boundary preventing unapproved actions is TrueForge's **Human Approval Gate (Layer 1)**.
>
> **Causality Window Heuristics (in seconds):**
> - **Code Deploy + Exception/Crash Errors (`300s` / 5m):** Defective deployments trigger exceptions (NPE, 5xx) immediately on container boot or first request.
> - **Config Change + Pool/Timeout Errors (`900s` / 15m):** Database connection pool and client timeout misconfigurations saturate as connection cycles turn over.
> - **Config Change + OOM/Memory Errors (`14400s` / 4h):** Heap memory leaks and garbage collection overhead accumulate gradually over hours.
> - **Default Causality Window (`600s` / 10m):** Applied when change type or error pattern does not match specialized heuristics.
>
> **Important Implementation Behavior:**
> Omitting `change_id` (e.g. when proposing palliative actions such as `restart_service` without reverting a specific release) **skips the temporal causality check entirely**. In this case, only the error-pattern compatibility check is evaluated, and `delta_seconds` returns `null`.

---

## 2. Dual-Layer Defense Architecture & Execution Path Comparison

The Incident Response system implements defense-in-depth for remediation actions across both the TrueForge agent harness and the Python standalone pipeline.

### Defense Layers

1. **Layer 1 — TrueForge Turn-Level Approval Gate:**
   - The tool `apply_fix` is annotated with `destructiveHint=True` and registered in the agent manifest under `require_approval_for_tools: ["apply_fix"]`.
   - When the agent proposes a remediation, TrueForge immediately pauses the turn stream (`turn.update status=paused`, `tool.approval_required`).
   - No network call reaches the action server until a human operator clicks **Approve** in the TrueForge UI (or SDK).
   - If the operator clicks **Reject**, TrueForge cancels the execution, passes the denial to the agent, and reports human escalation.

2. **Layer 2 — MCP Action & Target Validation:**
   - Even if invoked, `apply_fix_server.py` validates the requested action against an explicit allowlist (`revert_config`, `rollback_deploy`, `restart_service`, `scale_down`).
   - The target service is validated against known cluster services (`checkout-api`, `registration-api`, `notification-service`).
   - Any unknown action or unauthorized service is immediately rejected with `status: "rejected"` and never written to `applied_fixes.jsonl`.
   - All applied fixes write to `applied_fixes.jsonl` with `mode: "SIMULATION"`, ensuring no real infrastructure changes occur in demo/test modes.

### Honest Comparison: TrueForge Path vs. Python Path

| Feature / Gate | TrueForge Agent Harness (`http://localhost:8790`) | Python Standalone Orchestrator (`main.py`) |
| :--- | :--- | :--- |
| **Execution Host** | TrueForge runtime (`node` / Hono OpenAPI engine) | Python `AsyncStateEngine` / `InvestigationCoordinator` |
| **Tool Transport** | Remote HTTP / SSE (`http://127.0.0.1:8791/sse`, `8792/sse`) | Local Subprocess `stdio` (`MCPServerConnection`) |
| **Layer 1 Gate** | **Platform-enforced Turn Pause** (`tool.approval_required`). The harness holds the connection open, emits SSE events, and requires explicit user action in the TrueForge web UI before dispatching the tool call. | **State Machine Checkpoint** (`AWAITING_HUMAN_APPROVAL`). Pauses turn execution and prompts via CLI callback `[A]pprove/[E]dit/[R]eject` (or simulated approval in `--demo`). |
| **Layer 2 Gate** | **MCP Server Allowlist Validation**: `apply_fix_server.py` enforces allowed actions and targets. | **MCP Server Allowlist Validation**: The same `apply_fix` tool enforces the identical action/target whitelist. |
| **Audit Logging** | TrueForge session/turn database + `applied_fixes.jsonl` | `mcp_audit.jsonl` + `applied_fixes.jsonl` + markdown report |
| **Bypass Prevention**| Verified by `check_gate.ts no-bypass`: `applied_fixes.jsonl` does not increment while paused. | Verified by `test_orchestrator.py`: state cannot transition to `SIMULATED_EXECUTION` without `APPROVED`. |

---

## 3. Starting the MCP Servers

The project includes three MCP servers supporting both standard I/O (`stdio` for local Python orchestrator tests) and Server-Sent Events (`sse` for TrueForge):

- `evidence_mcp_server.py`: Listens on `127.0.0.1:8791/sse`
- `apply_fix_server.py`: Listens on `127.0.0.1:8792/sse`
- `incident_intel_server.py`: Listens on `127.0.0.1:8793/sse`

To start all MCP servers on Windows:

```powershell
.\start_mcp_servers.ps1
```

To start the entire environment from cold boot (MCP servers + TrueForge runtime):

```powershell
.\start_all.ps1
```

To stop all servers:

```powershell
.\start_all.ps1 -Stop
```

---

## 4. TrueForge Configuration & Network Policy

TrueForge includes an internal SSRF guard (`ssrfGuard.ts`) that protects against unauthorized loopback connections. When running TrueForge in standalone local mode to connect to local MCP servers, TrueForge must be started with `OUTBOUND_URL_ALLOWED_HOSTS`:

```bash
OUTBOUND_URL_ALLOWED_HOSTS='["127.0.0.1","localhost"]' npx @truefoundry/trueforge
```

### Registering MCP Servers with TrueForge

Register `incident-evidence` and `incident-actions` via TrueForge Settings API:

```http
POST /api/v1/settings/mcp-servers
Content-Type: application/json

{
  "manifest": {
    "type": "remote",
    "name": "incident-evidence",
    "url": "http://127.0.0.1:8791/sse",
    "description": "Synthetic evidence tools (search_logs, query_metrics, get_deploy_history)"
  }
}
```

```http
POST /api/v1/settings/mcp-servers
Content-Type: application/json

{
  "manifest": {
    "type": "remote",
    "name": "incident-actions",
    "url": "http://127.0.0.1:8792/sse",
    "description": "Remediation action tool with human approval gate"
  }
}
```

### Agent Configuration (`incident-orchestrator`)

Update the agent manifest via `PUT /api/v1/agents/{agent_id}`:

```json
{
  "mcp_servers": [
    {
      "name": "incident-evidence",
      "enable_tools": ["search_logs", "query_metrics", "get_deploy_history"]
    },
    {
      "name": "incident-actions",
      "enable_tools": ["apply_fix"],
      "require_approval_for_tools": ["apply_fix"]
    }
  ]
}
```

---

## 5. Verification & Testing

### Running Approval Gate Checks

The approval gate verification harness is located at `tests/approval/check_gate.ts`:

#### Interactive Modes (Requires clicking in TrueForge UI at http://localhost:8790)

```powershell
# 1. Verify no bypass occurs while waiting for human decision
npx tsx tests/approval/check_gate.ts no-bypass

# 2. Verify approval increments applied_fixes.jsonl by exactly 1
npx tsx tests/approval/check_gate.ts approve

# 3. Verify rejection leaves applied_fixes.jsonl unchanged
npx tsx tests/approval/check_gate.ts reject

# 4. Verify defense layer 2 rejects invalid actions & targets
npx tsx tests/approval/check_gate.ts invalid
```

#### Automated Mode (Runs via SDK events without manual clicking)

```powershell
npx tsx tests/approval/check_gate.ts no-bypass --auto
npx tsx tests/approval/check_gate.ts approve --auto
npx tsx tests/approval/check_gate.ts reject --auto
npx tsx tests/approval/check_gate.ts invalid
```

### Running the Python Native Test Suite

All 41 unit tests and the end-to-end incident response lifecycle continue to pass with full fidelity:

```powershell
# Run full unit test suite (41 tests)
python -m unittest discover -s tests -p "test_*.py"

# Run end-to-end incident response scenario
python main.py --incident db_conn_leak --demo
```

---

## 6. Known Limitations & Production Security Boundary

1. **Unauthenticated SSE Action Server (Layer 2 Bypass):**
   - In standard local mode, `apply_fix_server.py` listens on loopback (`http://127.0.0.1:8792/sse`) without authentication headers by default.
   - Any local process on the host can connect directly via an MCP SSE client and execute `apply_fix`, bypassing TrueForge's turn-level human approval gate (Layer 1).
   - The blast radius in this repository is constrained because `apply_fix` only writes a simulated record to `applied_fixes.jsonl` with `mode: "SIMULATION"` and validates inputs against an allowlist (`revert_config`, `rollback_deploy`, `restart_service`, `scale_down`). No real cloud or infrastructure mutations occur.
   - **Production Hardening Requirements:**
     - **Pre-shared Bearer Token:** Optional Bearer token protection can be enabled via `ACTIONS_MCP_TOKEN` in `apply_fix_server.py` and registered with TrueForge via `auth.type: "header"`.
     - **Mutual TLS (mTLS):** Enforce client certificate verification between TrueForge and the tool server.
     - **Cryptographically Signed Approval Tickets:** Require an HMAC or JWT approval ticket generated only when an authorized operator clicks "Approve", containing the exact `action`, `target`, `change_id`, and a short TTL (e.g. 60s).

2. **Model Provider Rate Limiting (Gemini Free Tier):**
   - TrueForge turns make multiple internal LLM calls (tool discovery, validation, reasoning, turn completion).
   - Under free tier quotas (15 requests per minute), executing back-to-back turns within 45 seconds exhausts the quota and produces an HTTP 429 turn error.
   - Automated test runners enforce a minimum 45s pacing delay and exponential retry-with-backoff for pre-gate 429s.


