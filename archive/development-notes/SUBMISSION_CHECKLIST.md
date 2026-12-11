# Submission Readiness Checklist & PRD Compliance Matrix

**Project:** Incident Response Agent + TrueForge  
**Hackathon Track:** Code Relay 5.0 — Web2 Track: Agentic AI & Automation  
**Reference Document:** [docs/PRD.md](docs/PRD.md)  
**Date:** 2026-11-22  

---

## 1. Hackathon Deliverables & Tier Requirements

| Item / Deliverable | PRD Requirement & Citation | How Project Meets It | Evidence & References | Status |
|---|---|---|---|---|
| **Submission Tiers** | Sec 3: *"supports both submission tiers: Blueprint (deck + Agent Card) and Prototype (adds a working agent, a repo and a demo video of at most 3 minutes)."* | Project implements the full **Prototype** tier: working agent, git repo, video script, deck outline. | Git commit `bbadd40`, [README.md](README.md), [docs/RECORDING.md](docs/RECORDING.md) | **Met** |
| **Pitch Deck PDF** | Sec 20: *"max 10 slides, max 10 MB, official template"* | Structure and content mapped directly from PRD into [docs/PROJECT_EXPLANATION.md](docs/PROJECT_EXPLANATION.md). PDF authoring requires user slide generation using official template. | [docs/PROJECT_EXPLANATION.md](docs/PROJECT_EXPLANATION.md) | **Partial** (Content ready; official PDF export pending) |
| **Agent Card PDF** | Sec 20: *"one page, official template, named AgentCard_<TeamName>.pdf"* | Core agent specifications, tools, safety boundaries documented in [README.md](README.md). Needs export into official 1-page template. | [README.md](README.md) | **Partial** (Specification ready; official PDF export pending) |
| **Demo Video** | Sec 20: *"max 3 minutes, one live approval and the final report"* | Complete 2:45 video script authored with exact timestamped shots, narration lines, UI approval, guardrail rejection, and memory story. | [docs/RECORDING.md](docs/RECORDING.md) | **Met** (Script ready for recording) |
| **GitHub Repo** | Sec 20: *"and a GitHub repo"* | Clean git repository initialized, 0 ledger pollution, 68 unit tests passing, clean git log. Pushing to remote pending user approval. | Git log `bbadd40`, [README.md](README.md) | **Partial** (Committed locally; remote push unapproved) |
| **Privacy & Keys** | Sec 20: *"Synthetic or anonymized data only, with no committed keys"* | All data synthetic. Zero API keys in git (`.env` and backups in `.gitignore`). Automated secret scanner verified 0 leaks in staged objects. | [.gitignore](.gitignore), [scripts/dev/scan_staged_secrets.py](scripts/dev/scan_staged_secrets.py) | **Met** |

---

## 2. The 6 TrueForge Core Capabilities Audit

> **Audit Rule:** A capability that is only enabled in the manifest and never used in a live run counts as **NOT used**.

| # | TrueForge Capability (PRD Sec 10) | Manifest Configuration (`GET /api/v1/agents/{id}`) | Exercised in Live Run Transcript? | Live Run Evidence | Status |
|---|---|---|---|---|---|
| **1** | **Tool Approval (compulsory)** | `"require_approval_for_tools": ["apply_fix"]` on server `incident-actions` | **YES** | Turn `01m81es175f76xrmvmptjq7r15` emitted `tool.approval_required` (event `01m81es910v1h6j4d4fqc26v9v`), paused turn until `user.tool_approval` status `allow`. Turn `01m81efmupb0pvdz7k8b093y4k` received status `deny`, halted remediation, and produced escalation report. | **Met** (Fully exercised in approve and reject paths) |
| **2** | **Sub-Agents** | `"dynamic_sub_agents": { "enabled": true }` | **NO** | In all live TrueForge turns (`01m81es175f76xrmvmptjq7r15`, `01m81efmupb0pvdz7k8b093y4k`), all tool calls are executed sequentially by the single orchestrator agent in the `main` thread. No dynamic sub-agents are spawned. *(Sub-agent architecture exists only in local Python pipeline via `investigation_coordinator.py`).* | **Not used** (Enabled in manifest, but never exercised by LLM) |
| **3** | **Memory** | `"memory": { "enabled": false }` | **PARTIAL** (Read-only MCP tool, native False) | LLM invokes MCP tool `recall_similar_incidents` on `incident-intel`, reading baseline synthetic records (`baseline_memory.json`). TrueForge's native agent memory is disabled (`false`), and the agent has no write tool to update memory on repeat incidents. | **Partial** (Read-only via MCP; native TrueForge memory disabled, cannot learn on repeat runs) |
| **4** | **Context Engineering** | `"context_management": { "compaction": { "enabled": true }, "large_tool_response": { "enabled": true } }` | **NO** | MCP server summarizes logs into counts/patterns before returning to model. Total input tokens per turn remain under 8,500 tokens. Compaction and large tool truncation events never fire in turn transcripts. | **Not used** (Enabled in manifest, but context threshold never reached) |
| **5** | **Sandboxed Code Execution** | `"sandbox": { "enabled": true, "file_downloads": true }` | **NO** | TrueForge LLM never executes Python scripts in the TrueForge sandbox container. Instead, it delegates deterministic validation to the `validate_proposal` MCP tool, which runs sandbox logic on the host server. *(Sandbox scripts `sandbox/onset_check.py` and `pattern_check.py` run directly only in Python pipeline).* | **Not used** (Enabled in manifest, but code execution is delegated to host MCP tool) |
| **6** | **MCP Tools and Skills** | 3 registered MCP servers with `"preload": true`: `incident-evidence`, `incident-intel` (5 tools including `rank_root_causes`), `incident-actions` | **YES** | Live turns execute tools across all 3 servers: `search_logs`, `query_metrics`, `get_deploy_history`, `recall_similar_incidents`, `get_runbook`, `rank_root_causes`, `validate_proposal`, `apply_fix`, and `verify_fix`. | **Met** (Extensively exercised across all runs) |

**Capability Summary:**
- **TrueForge Live Agent**: Exercises **2 capabilities** in live runs today: **Tool Approval** (compulsory gate) and **MCP Tools** (integration layer across 3 servers). The other 3 capabilities (`Sub-Agents`, `Context Engineering`, `Sandboxed Code Execution`) are enabled in the manifest configuration but not exercised during live single-turn executions, while native `Memory` is disabled in the manifest.
- **Python Reference Pipeline**: Maintained separately as a deterministic reference engine and offline test fallback, implementing thread-pooled analysts, file-based memory store, and direct sandbox script evaluation. Python features are distinct and not counted as TrueForge capabilities.

---

## 3. Hard Functional & Workflow Requirements Matrix

| ID | PRD Section | Requirement Description | Implementation in Project | Evidence & Verification | Status |
|---|---|---|---|---|---|
| **G-1** | Sec 3 | *"Complete a real job of 5+ steps across 2+ tools or data sources, from alert to final report."* | 8 distinct steps: Ingest alert -> search logs -> query metrics -> inspect deploys -> recall memory -> consult runbook -> validate proposal -> pause for approval -> apply fix -> verify recovery -> report. | Turn `01m81es175f76xrmvmptjq7r15` event log (8 tool calls, 3 MCP servers) | **Met** |
| **G-2** | Sec 3 | *"Plan, act, and recover from at least one failure without human help."* | Python pipeline recovers from metrics tool timeout (`inject_timeout=True`), falls back to logs/deploys, adjusts confidence, and resolves incident. | `test_e2e_orchestrator_with_inject_timeout` in [tests/test_incident_agent.py](tests/test_incident_agent.py) | **Met** (Python path) |
| **G-3** | Sec 3 | *"Pause for human approval before every irreversible action."* | Compulsory Tool Approval enforced on `apply_fix`. Unapproved execution is impossible. | [tests/approval/check_gate.ts](tests/approval/check_gate.ts), [apply_fix_server.py](apply_fix_server.py) | **Met** |
| **G-4** | Sec 3 | *"End with a report that can be read and acted on in under 2 minutes."* | Structured Markdown report with Timeline, Root Cause, Remediation, Verification, Remaining Risks. | [docs/examples/sample_report_db_conn_leak.md](docs/examples/sample_report_db_conn_leak.md) | **Met** |
| **G-5** | Sec 3 | *"Improve on repeat incidents through memory."* | Python pipeline writes resolution and operator edits to `memory.json`. On repeat run (`db_conn_leak_repeat`), matches history and uses preferred fix. | [memory/memory_store.py](memory/memory_store.py), `python main.py --incident db_conn_leak_repeat --demo` | **Met** (Python path only; see Sec 4) |
| **FR-1** | Sec 8 | Alert input and details recording | Ingests `alert.json` schema (`incident_id`, `service`, `metric`, `value`, `threshold`, `triggered_at`). | [data/incidents/bad_deploy/alert.json](data/incidents/bad_deploy/alert.json), [state.py](state.py) | **Met** |
| **FR-2** | Sec 8 | Investigation plan and sub-agent assignment | Python coordinator dispatches to `log_analyst`, `metrics_analyst`, `deploy_analyst`. | [agents/investigation_coordinator.py](agents/investigation_coordinator.py) | **Met** |
| **FR-3** | Sec 8 | Structured sub-agent returns | Analysts return `AnalystExecutionResult` with findings, confidence, and anomalies. | [state.py](state.py) | **Met** |
| **FR-4** | Sec 8 | Sandboxed log processing (summaries only) | Python sandbox script and MCP server count patterns via regex, returning counts rather than raw text. | [sandbox/pattern_check.py](sandbox/pattern_check.py), [evidence_mcp_server.py](evidence_mcp_server.py) | **Met** |
| **FR-5** | Sec 8 | Ranked candidate causes (at least two) | Python `evidence_fusion.py` outputs ranked list of hypotheses with confidence scores. | [agents/evidence_fusion.py](agents/evidence_fusion.py) | **Met** |
| **FR-6** | Sec 8 | Fix proposal with blast radius and effect | Remediation planner assigns risk level, blast radius, and expected recovery metrics. | [agents/remediation_planner.py](agents/remediation_planner.py) | **Met** |
| **FR-7** | Sec 8 | Mandatory pause before irreversible actions | Applied to `revert_config`, `rollback_deploy`, `restart_service`, `scale_down`. | [apply_fix_server.py](apply_fix_server.py), [tests/approval/check_gate.ts](tests/approval/check_gate.ts) | **Met** |
| **FR-8** | Sec 8 | Approval card with Approve, Edit, Reject options | Python CLI provides `[A]pprove [E]dit [R]eject` prompt; TrueForge UI provides Approve/Deny buttons; `check_gate.ts` automates decisions. | [agents/orchestrator.py](agents/orchestrator.py), [tests/approval/check_gate.ts](tests/approval/check_gate.ts) | **Met** |
| **FR-9** | Sec 8 | Post-fix recovery verification | Verifier tests telemetry metrics after fix application against simulated recovery models. | [agents/verifier.py](agents/verifier.py), [incident_intel_server.py](incident_intel_server.py) | **Met** |
| **FR-10** | Sec 8 | Re-planning on verification failure | If verification fails, agent tries next candidate cause up to bounded retry limit. | `test_failed_verification_retry` in [tests/test_incident_agent.py](tests/test_incident_agent.py) | **Met** (Python path) |
| **FR-11** | Sec 8 | Rejection leads to safe escalation without action | Rejection writes 0 records to `applied_fixes.jsonl` and outputs structured escalation brief. | [docs/examples/sample_escalation_retry_path.md](docs/examples/sample_escalation_retry_path.md), [tests/approval/check_gate.ts](tests/approval/check_gate.ts) | **Met** |
| **FR-12** | Sec 8 | Tool failure fallback & confidence penalty | Metrics failure causes log-only fallback and reduces confidence (0.98 -> 0.83). | `test_06_tool_failure_fallback_and_degradation` in [tests/test_mcp_integration.py](tests/test_mcp_integration.py) | **Met** |
| **FR-13** | Sec 8 | One-page report readable in under 2 minutes | Generates concise, structured markdown report with key sections and bulleted evidence. | [docs/examples/sample_report_db_conn_leak.md](docs/examples/sample_report_db_conn_leak.md) | **Met** |
| **FR-14** | Sec 8 | Stores signatures & effective fixes for later runs | Python memory store writes to disk; repeat scenario matches signature and recovers operator constraint. | [memory/memory_store.py](memory/memory_store.py) | **Met** (Python path) |
| **FR-15** | Sec 8 | Custom runbook Skills per incident type | 3 Markdown runbooks loaded dynamically: `SKILL_bad_deploy.md`, `SKILL_db_conn_leak.md`, `SKILL_memory_leak.md`. | [runbooks/](runbooks/), [incident_intel_server.py](incident_intel_server.py) | **Met** |
| **FR-16** | Sec 8 | Transparent execution steps and tool results | Turn events streamed in TrueForge; detailed timeline in Python reports. | Turn events API `/api/v1/sessions/{id}/turns/{id}/events` | **Met** |

---

## 4. Differentiators (Addendum Sec 22) Compliance

| ID | Differentiator | PRD Requirement | Project Implementation | Status |
|---|---|---|---|---|
| **D-1** | **Hypothesis Elimination** | Lists 3-4 candidate causes; sandbox scripts confirm or eliminate each; report shows eliminated causes with evidence numbers. | `validate_proposal` calculates onset timestamp delta and pattern match. In TrueForge turn `01m81es175f76xrmvmptjq7r15`, decoy `CFG-218` is eliminated because the change preceded errors by +4955s (exceeding 600s threshold). | **Met** |
| **D-2** | **Memory of Human Decisions** | Stores past incidents and what the approver approved/edited/rejected. Repeat incident proposes human's preferred fix. Demo shows first run and repeat run side by side. | Local Python demo (`db_conn_leak` vs `db_conn_leak_repeat`) demonstrates this. In TrueForge path, memory is read-only baseline only. | **Partial** (Demonstrated in Python demo, not TrueForge agent) |
| **D-3** | **Relatable Domain Story** | University registration portal failing during peak course registration period. | Scenarios `db_conn_leak` and `retry_path` use `registration-api` with peak course registration context and HikariPool exhaustion. | **Met** |
| **D-4** | **Evaluation Scoreboard** | Agent runs against 8-10 labeled synthetic incidents and reports scoreboard. | PRD states: *"Could (cut first if time is short)"*. Automated test suite has 6 scenarios and 68 unit tests, plus an 8-run live soak harness (`run_soak.py`), but no dedicated 10-incident scoreboard visualizer script. | **Not met** (Explicitly designated as cut first in PRD) |
|---|---|---|---|---|
| **D-5** | **Server Validation Enforcement** | Server strictly refuses unvalidated mutations. | When `ENFORCE_VALIDATION=1`, `apply_fix` verifies prior proposal check in `validations.jsonl` within 10m before executing; refuses with structured error if unvalidated. | [apply_fix_server.py](apply_fix_server.py), [tests/test_validation_enforcement.py](tests/test_validation_enforcement.py) | **Met** |

---

## 5. Rubric Mapping & Criteria Status (Sec 25)

| Criterion | PRD Reference | Project Compliance Evidence | Status |
|---|---|---|:---:|
| **Agent Design Depth** | Sec 9, 10, 22, 23 | Multi-layered architecture (parallel analysts in Python, deterministic guardrails via MCP, 3 MCP servers, runbooks). | **Partial** (TrueForge path uses single agent + MCP tools rather than dynamic sub-agents) |
| **Problem & Agent Fit** | Sec 2, 7, 24 | High-impact on-call triage workflow; replaces 30-60 min manual digging with structured actionable report. | **Met** |
| **Safety & Failure Design** | Sec 11, 12, 24 | Compulsory tool approval, 401 Bearer tokens on action server, deterministic temporal/pattern guardrails, safe escalation on reject. | **Met** |
| **Architecture & Feasibility** | Sec 9, 16, 19, 22 | Free-tier model (`gemini-3-1-flash-lite`), standard MCP SSE/stdio protocols, clean git repo with 68 passing tests. | **Met** |
| **Report & UX** | Sec 11, 14 | Concise 1-page report, clear TrueForge approval banner, clean timeline. | **Met** |
| **Clarity** | Sec 25 | Unified facts across PRD, README, DEMO, and Project Explanation. | **Met** |

