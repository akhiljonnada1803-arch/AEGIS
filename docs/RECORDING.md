# Backup Video Recording Shot List

This document provides the exact **shot list and storyboard** for recording a high-definition backup video of the Incident Response System demonstration. If cloud rate limits (HTTP 429) strike during a live evaluation, this video serves as the verifiable fallback.

---

## Video Specifications
- **Target Duration**: 3 minutes 30 seconds
- **Resolution**: 1920x1080 (1080p, 60fps)
- **Audio**: Clear microphone voiceover following the talk track in `docs/DEMO.md`
- **Layout**: Split screen or clean terminal on left (PowerShell), TrueForge browser UI on right (`http://localhost:8790`)

---

## Shot List & Sequence

### Shot 1: Demo State Reset (0:00 - 0:25)
- **Visual**: PowerShell terminal running `run_demo.ps1` option `[1]`.
- **Action**: Script backs up `memory.json`, clears `applied_fixes.jsonl`, and restores 3 synthetic seed records.
- **Narrative**: *"We begin with a clean slate: applied_fixes.jsonl is reset to 0 lines, and baseline memory is restored."*

### Shot 2: Python Memory Story (0:25 - 1:15)
- **Visual**: Terminal executing option `[2]`.
- **Action**:
  - Run 1 (`db_conn_leak`): Parallel analysts investigate HikariPool errors and `CFG-204`. Orchestrator proposes `revert_config`, verifies recovery (0.35%), and stores operator preferences.
  - Run 2 (`db_conn_leak_repeat`): Memory engine immediately matches historical incident `HIST-101` and retrieves the note: *"Approved with rolling restart constraint"*.
- **Narrative**: *"Our local engine runs without cloud LLM calls, accelerating triage when recurring incidents match past signatures."*

### Shot 3: Scripted Deterministic Guardrails (1:15 - 1:45)
- **Visual**: Terminal executing option `[3]`.
- **Action**: Direct execution of `validate_proposal` on an invalid action (`revert_config` on `CFG-218` for NullPointerException).
- **Result Displayed**: Structured JSON showing `status: "failed"` with explicit reasons: pattern mismatch and 4955s > 600s temporal gap.
- **Narrative**: *"Deterministic guardrails block hallucinations before proposals reach human approvers."*

### Shot 4: Security Defense — 401 Bypass Prevention (1:45 - 2:05)
- **Visual**: Terminal executing option `[4]`.
- **Action**: `curl.exe -s -i http://127.0.0.1:8792/sse`.
- **Result Displayed**: `HTTP/1.1 401 Unauthorized` with `{"error": "Unauthorized: invalid or missing bearer token"}`.
- **Narrative**: *"Action servers enforce pre-shared Bearer tokens, blocking unauthorized executions."*

### Shot 5: Live TrueForge Turn & Web UI Approval (2:05 - 2:50)
- **Visual**: Browser window at `http://localhost:8790/sessions/<session_id>` next to terminal running `decoy_deploy`.
- **Action**:
  - Agent discovers tools on `incident-evidence`, `incident-intel`, and `incident-actions`.
  - Investigates `IR-005`, correctly bypasses decoy `CFG-218`, and targets `DEPLOY-092`.
  - Turn pauses in TrueForge UI: approval banner appears displaying `apply_fix` arguments.
  - Operator clicks **[Approve]** in the TrueForge UI (or SDK confirms auto-approval).
- **Narrative**: *"In the TrueForge Agent Harness, the agent ignores the decoy and pauses at the human approval checkpoint."*

### Shot 6: Post-Fix Verification & Resolution (2:50 - 3:10)
- **Visual**: Terminal & TrueForge turn events stream.
- **Action**: Agent executes `verify_fix(IR-005, operation_id)`. Telemetry shows `5xx_rate_pct` drops to `0.32%` (`recovered`). Incident closes.
- **Narrative**: *"Post-remediation verification confirms metric recovery against simulated outcome models before closing."*

### Shot 7: Operator Rejection & Safe Escalation (3:10 - 3:30)
- **Visual**: Terminal running reject mode (`check_gate.ts reject`).
- **Action**: Operator rejects tool call. Agent produces escalation brief, logs 0 mutations, and never retries.
- **Narrative**: *"When rejected, the agent immediately halts mutation and escalates to senior engineering."*

