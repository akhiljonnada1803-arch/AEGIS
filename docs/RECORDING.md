# Demo Video Recording Script (Target: 2:45 / Max: 3:00)

**Project:** AEGIS (Incident Response Agent + TrueForge)  
**Video Target Duration:** 2 minutes 45 seconds (Hard limit: 3 minutes 00 seconds)  
**Resolution:** 1920x1080 (1080p, 60fps)  
**Layout:** Dual-pane: PowerShell Terminal (Left) + TrueForge Web UI at `http://127.0.0.1:8790` (Right)  
**Audio:** Crisp narration matching the exact lines below.

---

## Recording Structure & Modular Clips Note

> [!IMPORTANT]
> **Modular Recording Note**: 
> - **Shot 2 (Memory Story)** is recorded separately as a dedicated terminal screencast running the local Python engine (`run_demo.ps1` option `[2]`), avoiding live LLM latency and rate limits.
> - **Shot 4 (Live TrueForge Approval)** is recorded in the TrueForge web browser interface demonstrating the real human-in-the-loop checkpoint.
> - **Shot 5 (Rejection & Escalation)** can be shown either live in TrueForge UI or via the automated reject harness (`check_gate.ts reject`).

---

## Scene-by-Scene Storyboard & Script

### Shot 1: The Problem & Clean Baseline (0:00 – 0:20 | 20s)
- **Screen**: PowerShell terminal showing `repo root`.
- **Command Executed**:
  ```powershell
  .\scripts\demo\run_demo.ps1
  # Select [1] Reset Demo State & Telemetry Hygiene
  ```
- **Visual**: Terminal displays actual output:
  ```text
  ====================================================================
    Incident Response Demo State Reset 
  ====================================================================
  ✅ [BACKUP] Backed up memory.json -> data\backups\memory_backup_20261122_180601.json
  ✅ [ARCHIVE] Archived 2 fixes to data\backups\applied_fixes_archive_20261122_180601.jsonl and reset applied_fixes.jsonl
  ✅ [RESTORE] Restored baseline_memory.json (3 synthetic seed records) -> memory.json
  ✅ [MOVED] Moved db_conn_leak/report.md -> data\backups\reports_20261122_180601\db_conn_leak\report.md
  ✅ [MOVED] Moved db_conn_leak_repeat/report.md -> data\backups\reports_20261122_180601\db_conn_leak_repeat\report.md
  
  [DONE] Demo state reset completed successfully.
  ```
- **Narration**:
  > *"When an on-call incident fires at 3 a.m., engineers lose 45 minutes digging through noisy logs and dashboards. We built an autonomous Incident Response Agent on TrueForge that investigates alerts across logs, metrics, and deploys, enforces deterministic guardrails, pauses for human approval, and verifies recovery. We start with a clean baseline: zero applied fixes and restored memory."*

---

### Shot 2: The Memory Story — Learning Past Human Decisions (0:20 – 0:50 | 30s)
*(Recorded separately as a clean terminal screencast; spliced into final video)*
- **Screen**: Split terminal view or full-screen terminal.
- **Command Executed**:
  ```powershell
  # Select [2] Python Memory Story: db_conn_leak -> db_conn_leak_repeat
  ```
- **Visual**:
  - **Run 1 (`db_conn_leak`)**:
    ```text
    ╔════════════════════════════════════════════════════════════════════════╗
    ║  🔴 APPROVAL CHECKPOINT — IR-001                                        ║
    ╠════════════════════════════════════════════════════════════════════════╣
    ║  Service:     registration-api                                         ║
    ║  Alert:       registration-api-error-rate-high                         ║
    ║  Root Cause:  Config change reduced connection pool (98% conf)         ║
    ║  Action:      revert_config (Risk: MEDIUM)                             ║
    ║  Change ID:   CFG-204                                                  ║
    ║  Description: Revert configuration change CFG-204 to restore previous  ║
    ║               service settings                                         ║
    ║  Blast:       Brief connection reset on target service (~2-5 seconds   ║
    ║               transient interruption)                                  ║
    ╠════════════════════════════════════════════════════════════════════════╣
    ║  [A]pprove   [E]dit   [R]eject                                         ║
    ╚════════════════════════════════════════════════════════════════════════╝
    
    [DEMO] Decision: APPROVE proposed remediation.
    
    =================================================================
      INCIDENT LIFECYCLE COMPLETED — Status: CLOSED
    =================================================================
    
    [OK] Final Incident Report written to data\incidents\db_conn_leak\report.md
    ```
  - **Run 2 (`db_conn_leak_repeat`)**:
    ```text
    ╔════════════════════════════════════════════════════════════════════════╗
    ║  🔴 APPROVAL CHECKPOINT — IR-002                                        ║
    ╠════════════════════════════════════════════════════════════════════════╣
    ║  Service:     registration-api                                         ║
    ║  Alert:       registration-api-error-rate-high                         ║
    ║  Root Cause:  Config change reduced connection pool (98% conf)         ║
    ║  Action:      revert_config (Risk: MEDIUM)                             ║
    ║  Change ID:   CFG-211                                                  ║
    ║  Description: Revert configuration change CFG-211 to restore previous  ║
    ║               service settings                                         ║
    ║  Blast:       Brief connection reset on target service (~2-5 seconds   ║
    ║               transient interruption)                                  ║
    ║  Memory:      Approver previously preferred: 'Approved with rolling    ║
    ║               restart constraint'                                      ║
    ╠════════════════════════════════════════════════════════════════════════╣
    ║  [A]pprove   [E]dit   [R]eject                                         ║
    ╚════════════════════════════════════════════════════════════════════════╝
    
    [DEMO] Decision: APPROVE proposed remediation.
    
    =================================================================
      INCIDENT LIFECYCLE COMPLETED — Status: CLOSED
    =================================================================
    
    [OK] Final Incident Report written to data\incidents\db_conn_leak_repeat\report.md
    
    ── TIMELINE & ACTIONS EXCERPT ──────────────────────────────────────
      [orchestrator] Memory recall: Matched historical incident IR-001 (revert_config)
    
    ── ACTIONS TAKEN & APPROVAL ────────────────────────────────────────
      Approver: Senior-Engineer (Decision: APPROVED)
      Decision Notes: Approved with rolling restart constraint
      Action Executed: revert_config on registration-api [CFG-211]
      Execution Status: simulated_applied (Operation: ff4ab064-764e-4f2f-bcf6-0ae3244f185c)
      Risk Level: MEDIUM
      Blast Radius: Brief connection reset on target service (~2-5 seconds transient interruption)
      Rollback Plan: Re-apply previous configuration if reversion causes unintended regressions
    
    ── VERIFICATION & HEALTH ───────────────────────────────────────────
      Verdict: RECOVERED
      Metric Checked: error_rate_pct = 0.35 (Threshold: 2.0)
      Details: error_rate_pct dropped to 0.35 (below recovery threshold of 2.0). Full recovery verified.
    ```
- **Narration**:
  > *"Experience accumulates through memory. On the first incident, the scripted approver approved a connection pool fix with a rolling restart note. When a repeat leak hits, the agent recalls the earlier approver preference, adapts its proposal, and verifies recovery."*

---

### Shot 3: Deterministic Guardrails — Advisory Proposal Validation (0:50 – 1:15 | 25s)
- **Screen**: Terminal demonstrating the guardrail sandbox engine.
- **Command Executed**:
  ```powershell
  # Select [3] Deterministic Guardrail Validation (Direct Scripted Call)
  ```
- **Visual**:
  - Direct execution of `validate_proposal` on an invalid action (`revert_config` on `CFG-218` for a NullPointerException).
  - Terminal displays actual JSON output with `"status": "failed"` and exact `failed_reasons`:
    ```json
    {
      "success": true,
      "status": "failed",
      "action": "revert_config",
      "target": "checkout-api",
      "change_id": "CFG-218",
      "derived_dominant_error": "NullPointerException",
      "derived_error_onset": "2026-11-20T17:12:35Z",
      "derived_change_time": "2026-11-20T15:50:00Z",
      "delta_seconds": 4955,
      "checks": {
        "change_id_check": {
          "passes": true,
          "change_id": "CFG-218",
          "timestamp": "2026-11-20T15:50:00Z"
        },
        "pattern_check": {
          "passes": false,
          "match_reason": "Dominant error matched pattern key: 'nullpointerexception'",
          "allowed_actions": [
            "rollback_deploy"
          ]
        },
        "onset_check": {
          "passes": false,
          "delta_seconds": 4955,
          "verdict": "Timing gap too large (4955s > 600s); change not causal"
        }
      },
      "summary": "Proposal failed guardrail checks: Pattern mismatch: action 'revert_config' is not sanctioned for dominant error 'NullPointerException'. Allowed actions: ['rollback_deploy']; Temporal mismatch: delta 4955s outside allowable causality window (600s). Change occurred at 2026-11-20T15:50:00Z, error onset at 2026-11-20T17:12:35Z.",
      "failed_reasons": [
        "Pattern mismatch: action 'revert_config' is not sanctioned for dominant error 'NullPointerException'. Allowed actions: ['rollback_deploy']",
        "Temporal mismatch: delta 4955s outside allowable causality window (600s). Change occurred at 2026-11-20T15:50:00Z, error onset at 2026-11-20T17:12:35Z."
      ],
      "warnings": []
    }
    
    validate_proposal returned status=failed (advisory); the human gate is the hard control
    ```
  - Highlight: the change preceded the first error by 4955 s (about 83 minutes), which violates the 600 s causality window.
  - Note: Deterministic validation is demonstrated here via direct `validate_proposal` call. In live turns, when `ENFORCE_VALIDATION=1` is set, `apply_fix` on port 8792 strictly requires a preceding `validate_proposal` check within 10 minutes, rejecting unvalidated fixes with a structured error. In tool responses, bare `time` is labeled `host_clock_recorded_at` to prevent timeline pollution.
  - *Enforcement Scope Note*: Server-side validation enforcement (`ENFORCE_VALIDATION=1`) ensures the agent cannot execute `apply_fix` without a preceding `validate_proposal` check. It prevents the model from skipping validation, but does not protect against an attacker with direct network/file access to the SSE server or holding bearer tokens executing calls outside TrueForge.
- **Narration**:
  > *"Before any remediation reaches a human, deterministic guardrails inspect the proposal. If an LLM considers an unrelated config change, our advisory temporal check detects that the change preceded the first error by 4955 s (about 83 minutes), outside the 600-second window, and returns a failed status with explicit pattern and temporal mismatch reasons."*

---

### Shot 4: Live TrueForge Turn & Web UI Approval Gate (1:15 – 2:05 | 50s)
- **Screen**: Split screen: Terminal on left triggering the alert; Browser on right open to TrueForge UI (`http://127.0.0.1:8790`).
- **Command Executed**:
  ```powershell
  # Select [5] Live TrueForge Turn: Decoy Deploy (Approve & Verify - 5-7 model calls, 8-9 tool calls, ~43-54k tokens; multi-stage turns ~10 calls, ~85k tokens)
  ```
- **Visual**:
  1. Terminal sends alert `IR-005` (`checkout-api` error rate spike).
  2. In the TrueForge browser UI, the turn initializes:
     - Preloaded MCP tools discover logs, metrics, deploys, and five tools on `incident-intel` (including `rank_root_causes`).
     - Agent investigates, identifies the decoy `CFG-218` but correctly singles out `DEPLOY-092` (v4.12.0) deployed 35 seconds before error onset.
     - Agent calls `rank_root_causes` and `validate_proposal` -> receives `status: "passed"`.
     - Agent writes the structured incident brief in chat (Summary, Timeline, Ranked Causes with confidence labels, Proposed Action, Risk & Impact from validate_proposal, Verdict).
  3. Turn enters **PAUSED** state:
     - The TrueForge Human Approval modal pops up on screen displaying:
       - Tool: `incident-actions:apply_fix`
       - Target: `checkout-api` | Action: `rollback_deploy` | Change ID: `DEPLOY-092`
  4. **The Human Interaction**: Hand moves mouse on screen; clicks **[Approve]** in the TrueForge UI.
  5. The turn resumes immediately:
     - `apply_fix` writes exactly 1 record to `applied_fixes.jsonl`.
     - Agent calls `verify_fix` -> metric drops from 24.8% to 0.32% (`recovered`).
     - Agent outputs a complete six-section final report and closes incident.
- **Narration**:
  > *"Now for the live TrueForge agent. On the right, an alert fires for checkout-api. The agent calls our evidence MCP tools in parallel, spots the real bad deploy while ignoring the decoy, and validates its proposal through the guardrail. At the critical remediation step, TrueForge halts execution. Production is protected behind compulsory Tool Approval. The operator reviews the evidence, clicks Approve in the web UI, and the fix is safely applied. The agent verifies that error rates dropped back to 0.32% and closes the incident."*

---

### Shot 5: Operator Rejection & Safe Escalation (2:05 – 2:30 | 25s)
- **Screen**: TrueForge Browser UI or Terminal showing the reject pathway.
- **Command Executed**:
  ```powershell
  # Select [6] Live TrueForge Turn: Operator Rejection & Escalation (or run command below)
  npx tsx tests/approval/check_gate.ts reject --auto --scenario decoy_deploy
  ```
- **Visual**:
  - Agent proposes `apply_fix`. Approval checkpoint pauses.
  - Operator selects **[Reject]** (or automated denial signal is delivered).
  - Terminal & UI show:
    - Zero records written to `applied_fixes.jsonl`.
    - Turn state transitions cleanly.
    - Agent does NOT retry or guess. It produces an **Incident Escalation Brief** for human on-call handover.
- **Narration**:
  > *"What if the operator rejects the fix? When the human clicks Deny, the agent respects the human decision. Zero lines are written to the action ledger, no unapproved actions are taken, and the agent drafts a structured escalation summary for senior engineers."*

---

### Shot 6: Actionable Report & Conclusion (2:30 – 2:45 | 15s)
- **Screen**: Full-screen display of the generated 1-page report (`docs/examples/sample_report_db_conn_leak.md`).
- **Visual**: Smooth scroll through the 1-page markdown report showing Incident Summary, Timeline, Root Cause Evidence, Verification Status, and Remaining Risks.
- **Narration**:
  > *"In under three minutes, what was once an hour of chaotic debugging becomes a verified resolution backed by a one-page report. This is the Incident Response Agent on TrueForge: autonomous investigation, deterministic guardrails, and absolute human control."*

---

## Production Checklist for Recording

1. [ ] **Pre-Record Reset**: Run `.\scripts\reset_demo_state.ps1`.
2. [ ] **Pacing Check**: Ensure at least 60 seconds have elapsed since any prior live TrueForge turn to avoid Gemini free-tier 429 rate limits.
3. [ ] **Browser Window Setup**: Open Chrome to `http://127.0.0.1:8790/agents/01m7wsht671qdme8d3sc9g0px0/sessions`, zoomed to 110% for legibility.
4. [ ] **Audio Level**: Test mic gain, zero background noise.
5. [ ] **Timer Validation**: Hard stop at 2 minutes 45 seconds.
