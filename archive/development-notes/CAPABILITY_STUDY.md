# AEGIS — TrueForge Capability Feasibility Study (Phase 9a)

**Project:** AEGIS (Incident Response Agent + TrueForge)  
**Date:** 2026-11-22  
**Status:** Feasibility Report Only (Zero live turns executed, zero manifest modifications, no AppData/embedded DB access)

---

## 0. Setup and Baseline Checks

### A. Official Brief Authority
The official hackathon brief has been recorded verbatim in [`docs/BRIEF.md`](docs/BRIEF.md). As instructed, `docs/BRIEF.md` holds primary authority over `docs/PRD.md` wherever discrepancies arise.

### B. Commit & Codebase State Verification
1. **Recent Git History (`git log --oneline -n 12`)**:
   ```
   36fa592 fix(reproducibility): dynamic agent ID lookup, token placeholder guards in start scripts, and clean PowerShell commands
   ce0d0f7 docs: README links, diagram accuracy and TrueForge setup
   10e21eb feat: add live incident runner UI and apply audit fixes for proposal validation, bearer auth, and mock metadata
   a3cae7c demo: clean cold/warm memory story, untruncated panel, blast radius in report
   a00e17c docs: capture real demo evidence and correct expected output
   c8cb598 docs: factual wording cleanup and claims register
   bbadd40 Incident Response Agent: Python pipeline + TrueForge agent with MCP guardrails
   ```
   *Verification:* Commit `a3cae7c` (`demo: clean cold/warm memory story, untruncated panel, blast radius in report`) is confirmed present in git history.

2. **Blast Radius / Risk Level Code Citation**:
   - **File & Line**: [`agents/report_writer.py:83-93`](agents/report_writer.py)
   - **Git Blame Output**:
     ```
     a3cae7ca (J Akhil 2026-11-22 18:32:50 +0530 83)   prop = state.approval_status.edited_action or state.proposed_remediation
     a3cae7ca (J Akhil 2026-11-22 18:32:50 +0530 84)   risk_val = prop.risk.upper() if (prop and getattr(prop, "risk", None)) else "not recorded"
     a3cae7ca (J Akhil 2026-11-22 18:32:50 +0530 85)   blast_val = prop.blast_radius if (prop and getattr(prop, "blast_radius", None)) else "not recorded"
     a3cae7ca (J Akhil 2026-11-22 18:32:50 +0530 86)   rb_val = prop.rollback_plan if (prop and getattr(prop, "rollback_plan", None)) else None
     ...
     a3cae7ca (J Akhil 2026-11-22 18:32:50 +0530 91)   lines.append(f"  Risk Level: {risk_val}")
     a3cae7ca (J Akhil 2026-11-22 18:32:50 +0530 92)   lines.append(f"  Blast Radius: {blast_val}")
     a3cae7ca (J Akhil 2026-11-22 18:32:50 +0530 93)   lines.append(f"  Rollback Plan: {rb_str}")
     ```
   - **Date Added**: Sun Nov 22 2026 18:32:50 +0530 in commit `a3cae7ca`.

3. **Scenario Similarity Scores vs Baseline Seeds**:
   Tested using the exact `MemoryStore._compute_similarity()` algorithm against `memory/baseline_memory.json` (threshold = 0.45):
   ```
   Total baseline seeds: 3
   Seed HIST-001: svc=tls-ingress, fix=renew_certificate, sig='tls_cert_expired tls-ingress handshake_failures'
   Seed HIST-002: svc=search-indexer, fix=prune_disk_volume, sig='disk_space_exhaustion search-indexer root_disk_full'
   Seed HIST-003: svc=auth-broker, fix=sync_jwks_cache, sig='jwt_signature_mismatch auth-broker token_verification_rejects'

   Scenario             | Alert ID | Service                | HIST-001 | HIST-002 | HIST-003 | Max Score | Recalled?
   -----------------------------------------------------------------------------------------------------------------
   bad_deploy           | IR-003   | checkout-api           |   0.0000 |   0.0000 |   0.0000 |    0.0000 | NO (cold)
   db_conn_leak         | IR-001   | registration-api       |   0.0000 |   0.0000 |   0.0000 |    0.0000 | NO (cold)
   db_conn_leak_repeat  | IR-002   | registration-api       |   0.0000 |   0.0419 |   0.0000 |    0.0419 | NO (cold)
   decoy_deploy         | IR-005   | checkout-api           |   0.0000 |   0.0000 |   0.0000 |    0.0000 | NO (cold)
   memory_leak          | IR-004   | notification-service   |   0.0000 |   0.0000 |   0.0000 |    0.0000 | NO (cold)
   retry_path           | IR-006   | registration-api       |   0.0000 |   0.0000 |   0.0000 |    0.0000 | NO (cold)
   ```
   *Cold Run Finding:* `db_conn_leak` scores **0.0000** against all baseline seeds. The cold run exhibits **NO memory recall line**, cleanly confirming a cold baseline.

---

## 1. Native Memory (`config.memory`)

### Technical Implementation & Endpoints
- **Agent Manifest Flag**: `manifest.config.memory.enabled: boolean` (default: `false`).
- **Provider Catalog**: `GET /api/v1/catalogs/memory-providers` returns:
  ```json
  { "data": [ { "type": "zep" } ] }
  ```
  TrueForge's native memory backend is **Zep Memory** (`ZepMemoryProviderAuth`).
- **Configuration Endpoint**: `GET /api/v1/settings/memory-providers` returns `404 Not Found` locally, indicating no memory provider has been configured or connected.
- **Scope**: User-scoped and agent-scoped long-term conversational memory graphs.
- **Entry Lifecycle**:
  - *Writes*: Extracted automatically by Zep from conversational turns (user messages and assistant responses). There is no native `/api/v1/memory` CRUD endpoint in TrueForge to inject custom key-value records directly.
  - *Reads*: TrueForge queries Zep during turn initialization and injects relevant memory context into the model's system prompt prior to turn generation.
  - *Persistence*: Persisted in Zep Cloud/Server across independent sessions.
  - *Clearing*: TrueForge provides no public REST endpoint to clear individual memories; memory deletion must be executed via Zep's management API.
- **Applicability to Approver Decisions**:
  - Native Zep memory extracts conversational facts and summaries (e.g. "User prefers rolling restarts").
  - However, it **cannot** deterministically enforce a structured schema like our Python `MemoryStore` (`approver_edit`, `effective_fix`, `change_id`, strict Jaccard token containment). It operates as unstructured semantic context.
- **Model-Call Cost**: Adds token overhead on turn prompt injection (typically 500–2,000 extra input tokens per turn), plus background provider extraction latency.

---

## 2. Dynamic Sub-Agents (`config.dynamic_sub_agents`)

### Technical Implementation & Endpoints
- **Agent Manifest Flag**: `manifest.config.dynamic_sub_agents.enabled: boolean` (default: `true`).
- **OpenAPI Event Schemas**:
  - `thread.created` (`ThreadCreatedEvent`): Generated when an agent spawns a dynamic sub-agent thread. Contains `parent: { type: "agent", id: ... }`, `thread_id`, and `agent_info`.
  - `thread.done` (`ThreadDoneEvent`): Generated when the sub-agent completes execution.
- **How Spawning Works**:
  The parent orchestrator invokes a built-in system tool (e.g., `spawn_agent` or dynamic subagent delegation) instructing the sub-agent with a task prompt.
- **Tool Scoping & Inheritance**:
  - Sub-agents inherit or are granted a slice of the parent agent's registered tools.
  - **Tool Approval Gate Gating**: TrueForge's runtime checks tool approval policy on the tool itself (`require_approval_for_tools: ["apply_fix"]`). The `tool.approval_required` event specifically carries `thread_id: string`. If a sub-agent invokes `apply_fix`, the turn pauses on that thread awaiting human approval.
- **Parallelism & Return Values**:
  TrueForge manages sub-agent threads asynchronously. Results return as a synthesis back into the parent thread.
- **Impact on Model Calls per Turn**:
  - In our current single-agent architecture, a turn requires **6–7 model calls** (`decoy_deploy`) or **9 model calls** (`retry_path`).
  - Spawning 3 parallel analyst sub-agents (Logs, Metrics, Deploys) plus 1 Planner sub-agent would require:
    - 1 parent dispatch call.
    - $3 \times 2 = 6$ analyst turns (investigate + report).
    - 2 planner turns (synthesize + propose fix).
    - 2 verification/closing turns.
    - **Total: 11–13 model calls per incident turn.**
- **Risk Assessment**:
  The Google Gemini Free-Tier limit is **15 Requests Per Minute (RPM)**. 12 rapid model calls during a single 30–45 second incident investigation risks hitting **HTTP 429 (ResourceExhausted)**.

---

## 3. Sandboxed Code (`config.sandbox`)

### Technical Implementation & Endpoints
- **Agent Manifest Flag**: `manifest.config.sandbox: { enabled: true, file_downloads: true, environment_name: "..." }`.
- **Sandbox Provider**: `GET /api/v1/catalogs/sandbox-providers` returns:
  ```json
  {
    "data": [
      {
        "type": "daytona",
        "exec_timeout_ms": 60000,
        "auto_stop_interval_in_minutes": 5,
        "auto_archive_interval_in_minutes": 60,
        "auto_delete_interval_in_minutes": 7200
      }
    ]
  }
  ```
  TrueForge's official sandbox provider is **Daytona**.
- **Configuration Endpoint**: `GET /api/v1/settings/sandbox-providers` returns `404 Not Found` locally. No Daytona instance or API token is configured in this local environment.
- **Environment Management**:
  - Environments are registered via `POST /api/v1/sandbox-environments` using `SandboxEnvironmentManifest` (`image`, `resources`, `environment_variables`, `networking`).
  - Code execution tools allow the model to execute shell commands and Python scripts within the provisioned Daytona container.
- **Running `onset_check.py` and `pattern_check.py` in Sandbox**:
  - *Feasibility*: If a Daytona sandbox environment is active, the agent could upload/write `onset_check.py` and `pattern_check.py` to the sandbox filesystem and execute them via Python subprocess.
  - *Current Status*: Because Daytona is unconfigured locally, running sandbox tools directly in TrueForge will fail closed unless a live Daytona provider key is provisioned. Currently, these guardrail scripts run deterministically as local subprocesses on the `incident-intel:8793` MCP server via the `validate_proposal` tool.

---

## 4. Context Engineering (`config.context_management`)

### Technical Implementation & OpenAPI Definitions
- **Agent Manifest Flags**:
  ```json
  "context_management": {
    "compaction": { "enabled": true },
    "large_tool_response": { "enabled": true }
  }
  ```
- **Compaction Mechanics (`CompactionConfig`)**:
  - *Trigger*: Explicit `trigger: { type: "input_tokens", value: <threshold> }`.
  - *Default Threshold*: **Uses 80% of the model context length** when omitted, or **50,000 tokens** if unknown (from OpenAPI schema description).
  - *Events*: Emits `thread.context_compaction_started` $\rightarrow$ LLM summarizes previous messages $\rightarrow$ `thread.context_compaction_finished`.
  - *Agent View*: Earlier conversation messages are replaced with a single summarized context block; recent messages are preserved intact.
- **Large Tool Response Mechanics (`LargeToolResponseConfig`)**:
  - *Description*: *"Offload oversized tool responses to a sandbox file. Default: true."*
  - *Prerequisite*: Requires an active sandbox environment (`config.sandbox.enabled: true`).
  - *Trigger Condition*: When tool output exceeds maximum inline token limits (~20,000–50,000 tokens). The runtime intercepts the output, writes it to a sandbox file, and supplies the model with a file pointer instead of raw text.
- **Live Agent Reality**:
  Because our simulated evidence MCP tools (`search_logs`, `query_metrics`, `get_deploy_history`) return pre-aggregated JSON payloads (< 2 KB, ~400 tokens), neither compaction nor large tool response offloading has ever been triggered in existing TrueForge sessions.

---

## 5. Skills

### Technical Implementation & Endpoints
- **API Endpoints**:
  - `GET /api/v1/catalogs/skills`: Returns catalog of Git-based skills (e.g. Anthropic skills from `https://github.com/anthropics/skills`).
  - `GET /api/v1/skills`: Currently returns `{"data": []}` (0 configured skills).
- **Skill Manifest Structure (`SkillManifest`)**:
  Supports `GitSkill` (`url`, `path`, `ref`) or `TrueFoundryRegistrySkill`.
- **Sandbox Requirement**:
  Per the OpenAPI specification: *"Give the agent a sandbox. Required for skills and Code Mode."* TrueForge native skills are executed inside a sandbox container.
- **Runbooks vs TrueForge Skills**:
  Our runbooks (`SKILL_bad_deploy.md`, `SKILL_db_conn_leak.md`, `SKILL_memory_leak.md`) are Markdown documents served over MCP via the `get_runbook` tool on `incident-intel:8793`. They are not currently packaged as TrueForge native Git skills.

---

## 6. Audit of Existing Sessions Only

### Analysis of Session `01m81es16bv5dfan2sv1fscgj8` (Turn `01m81es175f76xrmvmptjq7r15`)

#### Raw Final Agent Message Output:
```markdown
The incident **IR-005** (`checkout-api` high 5xx error rate) has been resolved.

### Investigation Summary
*   **Symptom:** `checkout-api` 5xx error rate peaked at 24.8% (threshold 2.0%) starting at 17:13:00Z.
*   **Root Cause:** A `NullPointerException` (NPE) was triggered immediately following the deployment of version `v4.12.0` (`DEPLOY-092`) at 17:12:00Z. The error rate spike and latency increase (p99 peaked at 540ms) were directly correlated with the deployment.
*   **Validation:** Deterministic validation passed (`rollback_deploy` is the appropriate remediation for a confirmed bad deployment).

### Remediation
*   **Action:** Executed `rollback_deploy` on `checkout-api` for `DEPLOY-092`.
*   **Status:** Successfully applied and verified.

### Verification
*   **Post-Fix Metric:** The 5xx error rate dropped from 24.8% to 0.32%, well within the 2.0% threshold.
*   **Outcome:** Recovered.

The incident is now closed.
```

#### Findings vs Brief Requirements:
1. **Ranked Causes**: **MISSING**. Contains only a single identified root cause. Does not list or rank multiple candidate causes with percentage confidence scores.
2. **Eliminated Hypotheses**: **MISSING**. Does not state why decoy config `CFG-218` or connection leaks were rejected.
3. **Timeline Table**: **MISSING**. Contains high-level bullets rather than a timestamped sequence.
4. **Action & Blast Radius**: **PARTIALLY PRESENT**. Names `rollback_deploy`, but completely omits Risk Level, Blast Radius, and Rollback Plan.

---

## 7. Requirements Gap Analysis

| Brief / PRD Section | Requirement | Current TrueForge Path Status | Gap Description |
|---|---|---|---|
| **Brief: Sub-Agents** | 4 sub-agents: Log analyst, metrics analyst, deploy analyst, planner | **NOT EXERCISED** | TrueForge runs a single orchestrator that directly invokes MCP tools sequentially. |
| **Brief: Memory** | Stores past incident signatures & fixes that worked | **NOT EXERCISED (NATIVE)** | TrueForge manifest has `"memory": {"enabled": false}`. Memory recall is only exercised via MCP tool `recall_similar_incidents` (Python `MemoryStore`). |
| **Brief: Context Eng** | Compaction & large tool results handle thousands of lines | **NOT EXERCISED** | Configured in manifest, but inactive because evidence tools return concise pre-aggregated data. |
| **Brief: Sandboxed Code** | Python scripts parse logs & check proposed fix | **PARTIALLY SATISFIED (via MCP)** | Guardrail scripts (`onset_check.py`, `pattern_check.py`) run as server-side subprocesses inside `incident-intel`, not inside a TrueForge Daytona sandbox. |
| **Brief: Report** | Ranked causes with confidence, timeline, blast radius | **PARTIALLY SATISFIED** | Final message includes cause, action, and verification, but lacks ranked causes table, confidence %, and blast radius. |
| **Brief: Failure Drills** | Metrics timeout fallback, wrong hypothesis re-plan, rejection escalation | **1 OF 3 EXERCISED** | Rejection $\rightarrow$ Escalation is verified live (`01m81dyx09h8j9gv0vypgdpwt6`). Timeout fallback and re-planning exist only in Python unit tests. |
| **PRD Sec 10** | At least 4 of 6 capabilities including MCP | **UNKNOWN COUNT** | Brief lists 5 capabilities (omits MCP). Live TrueForge exercises Tool Approval + MCP. |
| **PRD Sec 22** | One-page report readable in under 2 minutes | **MET (PYTHON) / PARTIAL (TF)** | Python path generates complete Markdown report; TrueForge final message is concise but missing blast radius. |

---

## 8. Comparison: `docs/BRIEF.md` vs `docs/PRD.md`

### PRD Requirements Not in the Brief:
1. **Model Context Protocol (MCP)**: Explicitly mandated as a core capability in PRD Sec 10; completely omitted from the brief's capability map.
2. **Deterministic State Machine Spine**: PRD Sec 14 mandates an 18-state discrete state machine; brief only describes general sequential steps.
3. **Specific Scenario Set**: PRD details 6 synthetic scenarios (IR-001 through IR-006); brief refers generically to "synthetic alert".
4. **Bearer Token Authentication**: PRD Sec 8 mandates Bearer token HTTP security on the actions server; brief does not mention transport authentication.
5. **Agent Card PDF**: PRD Sec 20 requires a 1-page PDF export (`AgentCard_<TeamName>.pdf`); brief mentions only the final report.

### Brief Items Omitted from the PRD:
1. **Specific Sub-Agent Roster**: Brief explicitly dictates 4 named sub-agents: *"Log analyst, metrics analyst, deploy-history analyst and a remediation planner"*. PRD Sec 10 described generic parallel investigation.
2. **Three Explicit Failure Drills**: Brief explicitly codifies the 3 failure drills (metrics timeout, top hypothesis wrong, approval rejected).
3. **One-Click Approval/Rejection in Report**: Brief specifies that the final report contains a "one-click approve or reject" mechanism.
4. **Blast Radius in Report**: Brief explicitly mandates that the proposed action and its blast radius appear in the final report.

---

## 9. TrueForge Approval Card Analysis

### What the TrueForge UI Displays:
- **Event**: `tool.approval_required` with `tool_calls: [{ "name": "apply_fix", "arguments": "..." }]`.
- **UI Component**: Rendered by `aui-tool-approval-bar` in the frontend bundle.
- **Content Rendered**: The UI card inspects `tool_calls` and renders:
  1. Header: *"Tool Approval Required for `apply_fix`"*.
  2. JSON Parameter View: Displays the parsed `arguments` dictionary (`target`, `change_id`, `action`, `reason`).
  3. Action Buttons: **Approve** (`allow`) and **Deny** (`deny`).
- **Preceding Assistant Message**:
  In current live sessions, the preceding `model.message` has `content: ""` (empty) because the model generates tool calls directly. As a result, the area above the card has no text bubble.
- **Feasibility of Displaying Risk, Blast Radius & Ranked Causes**:
  1. *Inside the Card*: By adding `risk`, `blast_radius`, and `rollback_plan` as optional parameters to the `apply_fix` MCP tool schema, TrueForge will automatically display them inside the approval card's parameter list.
  2. *Above the Card*: By instructing the model prompt to output a structured markdown briefing *before* calling `apply_fix`, the model will populate `model.message.content`, rendering an explanation bubble directly above the approval card.

---

## 10. Blast Radius Data Source & Integration Design

### Source in Python Pipeline:
In `agents/remediation_planner.py:ACTION_SPECIFICATIONS`:
```python
ACTION_SPECIFICATIONS = {
    "revert_config": {
        "risk": "medium",
        "blast_radius": "Brief connection reset on target service (~2-5 seconds transient interruption)",
        "rollback_plan": ["Re-apply previous configuration if reversion causes unintended regressions"]
    },
    "rollback_deploy": {
        "risk": "medium",
        "blast_radius": "Brief routing glitch during pod replacement (< 3 seconds)",
        "rollback_plan": ["Re-deploy previous release image", "Verify deployment health"]
    },
    ...
}
```

### Minimal-Change Integration via `validate_proposal`:
- `validate_proposal` on `incident-intel:8793` already accepts `(incident_id, action, target, change_id)`.
- It can easily look up `ACTION_SPECIFICATIONS[action]` and return:
  ```json
  {
    "status": "passed",
    "risk": "medium",
    "blast_radius": "Brief routing glitch during pod replacement (< 3 seconds)",
    "rollback_plan": "Re-deploy previous release image"
  }
  ```
- The TrueForge agent can then copy these fields into its `apply_fix` arguments and report.

---

## 11. Exposing Ranked Hypotheses as an MCP Tool

### Design:
- Expose a new tool on `incident-intel:8793`: `rank_hypotheses(incident_id, logs_summary, metrics_summary, deploy_summary)`.
- Reuses `agents/evidence_fusion.py` diagnostic logic.
- Returns structured JSON:
  ```json
  {
    "ranked_hypotheses": [
      { "cause": "Bad code deploy introduced error spike", "confidence": 0.98, "evidence": "DEPLOY-092 immediately preceded errors" },
      { "cause": "Config change reduced connection pool", "confidence": 0.15, "evidence": "No config changes detected" }
    ],
    "eliminated_hypotheses": [
      { "cause": "Database connection pool exhaustion", "reason": "Connection active count stayed below 20%" }
    ]
  }
  ```
- **Handling Unsupported Families (`decoy_deploy`, `retry_path`)**:
  - `decoy_deploy` matches the `bad_deploy` template (detects code deploy DEPLOY-092 and eliminates decoy CFG-218).
  - `retry_path` has no matching template; returns `confidence: 0.35`, flags `unmatched_family`, and advises human escalation.

---

## 12. Failure Drill Design for TrueForge

### Design: "Tool Fails Once, Then Succeeds"
1. In `evidence_mcp_server.py`, add a transient failure simulation flag:
   `query_metrics(incident_id, simulate_timeout=False)`.
2. On the first invocation with `simulate_timeout=True`, the server raises `McpError("Metrics backend timeout: connection reset after 5000ms")`.
3. The TrueForge agent receives an MCP error response:
   ```json
   { "error": "Metrics backend timeout: connection reset after 5000ms" }
   ```
4. Instructions guide the model: *"If query_metrics returns a timeout error, proceed with log analysis only, reduce confidence by 15%, and state the degradation in your report."*

### Existing Session Evidence of Error Handling:
In Session `01m81dyx09h8j9gv0vypgdpwt6`, the user rejected `apply_fix`:
```json
{ "error": [{"type": "text", "text": "{\"error\":\"User denied tool call: no-bypass test cleanup\"}"}] }
```
The agent handled this error cleanly, aborted further remediation, and generated an escalation report.

---

## 13. Sub-Agent Model-Call Cost Model & 15 RPM Free-Tier Constraint

### Turn Model-Call Calculation:
- **Baseline (Single Agent)**: 6–7 calls (`decoy_deploy`) or 9 calls (`retry_path`).
- **With 4 Sub-Agents (3 Analysts + 1 Planner)**:
  1. Parent dispatcher call: 1 call.
  2. Log Analyst thread: 2 calls (query logs + report).
  3. Metrics Analyst thread: 2 calls (query metrics + report).
  4. Deploy Analyst thread: 2 calls (query deploys + report).
  5. Planner thread: 2 calls (validate + propose).
  6. Parent approval & post-fix verification: 2 calls.
  - **Estimated Total: 11–13 model calls per incident turn.**

### 15 RPM Free-Tier Analysis:
- TrueForge turn execution is rapid; tool calls return in 100–300 ms.
- 12 calls executed in under 30 seconds reaches an effective rate of **~24 RPM**, exceeding Gemini's 15 RPM limit.
- **Risk**: High risk of `429 Too Many Requests`.
- **Mitigation Recommendation**:
  Instead of 4 autonomous LLM sub-agent threads, use **1 LLM Planner** that dispatches parallel queries via MCP, or insert artificial 4-second delays between sub-agent turn dispatches.

---

## 14. Synthesis & Recommendations

### Capability Matrix (Brief 5 vs TrueForge Reality)

| Capability | How to Enable | Evidence / Source | Model-Call Impact | Risks (15 RPM & Approval) | Recommendation |
|---|---|---|---|---|---|
| **1. Tool Approval** | `require_approval_for_tools: ["apply_fix"]` | `apply_fix_server.py`, `01m81es16bv5dfan2sv1fscgj8` | 0 extra calls (pauses turn) | Low risk. Gating is rock-solid and verified. | **KEEP (Core)** |
| **2. Sandboxed Code** | `config.sandbox.enabled: true` | `openapi.json: DaytonaSandboxProviderAuth` | +2 calls per turn | Daytona unconfigured locally; local execution will fail without Daytona key. | **DEFER NATIVE; USE MCP SUBPROCESS** |
| **3. Memory** | `config.memory.enabled: true` | `openapi.json: ZepMemoryProviderAuth` | +1–2 calls (extraction overhead) | Zep unconfigured locally; does not enforce strict structured constraints. | **USE MCP `recall_similar_incidents`** |
| **4. Context Eng** | `config.context_management.compaction` | `openapi.json: CompactionConfig` | 0 extra calls until 50k tokens | Inactive on small payloads (<2k tokens). | **KEEP ENABLED (Dormant)** |
| **5. Sub-Agents** | `config.dynamic_sub_agents.enabled: true` | `openapi.json: DynamicSubAgentsConfig` | +4–6 calls per turn | Dangerously close to 15 RPM quota limit. | **SELECTIVE (Max 1 sub-agent)** |

---

### Ranked Build Order (Targeting $\ge 4$ of 5 Brief Capabilities with Least Risk)

To satisfy the brief while guaranteeing 100% demo stability under Gemini Free-Tier limits:

1. **Step 1: Enriched Tool Approval Card & Pre-Approval Briefing** (Capability: Tool Approval)
   - Add `risk`, `blast_radius`, `rollback_plan` to `apply_fix` schema and `validate_proposal` response.
   - Update prompt instructions to emit a structured briefing before calling `apply_fix`.
   - *Risk:* Zero rate-limit risk.
2. **Step 2: Ranked Causes & Failure Drill on TrueForge** (Capability: Failure Drills & Reporting)
   - Expose `rank_hypotheses` on `incident-intel`.
   - Add transient failure flag to `evidence_mcp_server.py` to demonstrate metrics timeout fallback live.
   - *Risk:* Adds 1 model call per turn.
3. **Step 3: Sandboxed Guardrail Verification via Code Mode / Daytona** (Capability: Sandboxed Code)
   - Configure Daytona sandbox provider if credentials are provided, or run sandbox checks via MCP.
   - *Risk:* Dependent on Daytona external service.
4. **Step 4: Controlled Sub-Agent Delegation** (Capability: Sub-Agents)
   - Enable 1 dedicated Investigation Analyst sub-agent (rather than 4) to stay comfortably under 10 calls per turn.
   - *Risk:* 15 RPM rate limiting if not paced.

---

### List of Unknowns & Gaps
1. **Daytona Cloud Access**: Unknown if Daytona sandbox credentials will be available during evaluation.
2. **Zep Memory Credentials**: Unknown if external Zep provider credentials can be connected to local TrueForge.
3. **Exact Judge Scoring Weights**: Whether judges strictly penalize using MCP as a capability replacement when TrueForge native providers (Zep/Daytona) are unconfigured locally.

### Stop Conditions & Restore Plan
- **Stop Condition**: Any live test that returns `HTTP 429 (ResourceExhausted)` or breaks the 60-test unit suite immediately stops implementation.
- **Restore Plan**: Pre-modification agent manifest is saved in `config/trueforge/agent_manifest.json` and backed up in `data/backups/agent_manifest_backup_phase9a.json`. Re-running `python scripts/dev/update_agent_manifest.py` restores the working baseline immediately.

