# AEGIS — Autonomous Incident Response Agent & TrueForge Demo Guide (Free-Tier Safe)

This document outlines the **4 to 5 minute live presentation flow** for judges and evaluators at Code Relay 5.0 (*Agentic AI & Automation with TrueForge* track).

---

## 1. Demo Schedule & Stage Plan (4–5 Minutes)

To protect against Gemini Free-Tier rate limits (15 RPM / TPM quota), the demonstration strictly front-loads all **LLM-free local architectural steps**, followed by **AT MOST ONE live TrueForge turn** (`decoy_deploy`, which executes 5-7 model calls and 8-9 tool calls, roughly 43-54k input tokens in total; multi-stage re-plan turns execute 10 calls and 84-90k tokens, verified in `docs/evidence/phase9/manifest.sha256`).

| Time | Step | Action | Command / Target | What to Say (Talk Track) |
| :--- | :---: | :--- | :--- | :--- |
| **0:00 - 0:30** | **1** | System Overview & Hygiene | `run_demo.ps1` $\to$ **[1]** | *"Our system fuses multi-agent investigation, deterministic pre-execution guardrails, and TrueForge human-in-the-loop approval. We begin by resetting our demo state to a clean, reproducible baseline."* |
| **0:30 - 1:45** | **2** | Python Memory Story | `run_demo.ps1` $\to$ **[2]** | *"Notice that our core Python pipeline runs 100% locally with zero cloud API consumption. In run 1, registration-api experiences a connection pool leak. The agent investigates, plans a fix, and stores the scripted approver's preferences. In run 2, when the issue recurs, the agent recalls past memory and retrieves past constraints."* |
| **1:45 - 2:30** | **3** | Deterministic Guardrails (LLM-Free) | `run_demo.ps1` $\to$ **[3]** | *"We do not allow LLMs to execute dangerous actions unchecked. Step 3 demonstrates our sandbox guardrails running out-of-process without LLM calls. An invalid proposal is deterministically blocked by pattern mismatch and temporal causality checks."* |
| **2:30 - 3:00** | **4** | Security Defense: Port 8792 401 | `run_demo.ps1` $\to$ **[4]** | *"Our action server enforces defense-in-depth: port 8792 requires Bearer token authentication. Any attempt to bypass TrueForge and call apply_fix directly without the secret token receives an immediate HTTP 401 Unauthorized."* |
| **3:00 - 4:15** | **5** | Single Live TrueForge Turn (Decoy) | `run_demo.ps1` $\to$ **[5]** | *"Now we demonstrate the live TrueForge Agent Harness. We run the decoy_deploy scenario (5-6 model calls and 8-9 tool calls, ~43-52k input tokens in total). Notice the telemetry contains a decoy config change 1.5 hours prior. The agent ignores the decoy, correlates logs with DEPLOY-092, validates the rollback, emits a structured brief, pauses at the human approval checkpoint, and verifies recovery via post-fix metrics."* |
| **4:15 - 5:00** | **—** | Wrap-Up & Evaluation | Review Artifacts | *"We have demonstrated deterministic guardrails, zero-token local memory recall, a bearer token on the loopback-only action server (authentication, not approval), and human-in-the-loop pause gates under TrueForge."* |

---

## 2. Step-by-Step Expected Outputs

### Step 1: Reset State (LLM-Free)
- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 1`
- **Actual Output:**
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

### Step 2: Python Memory Story (LLM-Free)
- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 2`
- **Actual Output Excerpts:**
  - Run 1 (`db_conn_leak`):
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
  - Run 2 (`db_conn_leak_repeat`):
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

### Step 3: Scripted Deterministic Guardrail Demo (LLM-Free)
- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 3`
- **Actual Output:**
  - Direct call to `validate_proposal('IR-005', 'revert_config', 'checkout-api', 'CFG-218')`:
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
  - Timing check: the change preceded the first error by 4955 s (about 83 minutes), which violates the allowable 600 s causality window.
  - Note on Deterministic Validation & Enforcement Scope: Deterministic validation is demonstrated here via a direct `validate_proposal` call. In live turns, `validate_proposal` must be called before `apply_fix`. When `ENFORCE_VALIDATION=1` is set in the environment, the actions server on port 8792 strictly rejects any unvalidated `apply_fix` call with a structured error (`status: "rejected"`, `error: "validation_required"`), ensuring remediation proposals are verified against temporal and pattern guardrails prior to execution. Enforcement scope note: this mechanism stops an autonomous agent from bypassing validation; it does not protect against someone who can directly write `validations.jsonl` or who holds the server bearer token (local demo integrity control).

### Step 4: Security Defense — Port 8792 Token Bypass (LLM-Free)
- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 4`
- **Actual Output:**
  - `curl.exe -s -i http://127.0.0.1:8792/sse`
  - Returns:
    ```http
    HTTP/1.1 401 Unauthorized
    date: Sun, 22 Nov 2026 12:36:44 GMT
    server: uvicorn
    content-type: application/json
    content-length: 58
    
    {"error": "Unauthorized: invalid or missing bearer token"}
    ```

### Step 5: Live TrueForge Decoy Run (Single Turn, 6-7 Model Calls, 8-9 Tool Calls, ~50-55k Input Tokens)
- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 5`
- **Expected Output:**
  - TrueForge agent discovers tools across 3 servers (including five on `incident-intel`: `recall_similar_incidents`, `validate_proposal`, `rank_root_causes`, `get_runbook`, `verify_fix`).
  - Investigates `IR-005` using `search_logs`, `query_metrics`, and `get_deploy_history`.
  - Ranks causes using `rank_root_causes` and validates `rollback_deploy` on `DEPLOY-092`.
  - Emits a structured incident brief directly in chat.
  - Pauses turn in `[APPROVAL REQUIRED]` state at the native approval gate (`apply_fix`).
  - Auto-approved via TrueForge SDK or manual UI click.
  - Calls `verify_fix(IR-005, operation_id)`.
  - Metric drops to `0.32%` (verdict: `recovered`).
  - Outputs a complete six-section final report. Incident closed.

---

## 3. Free Tier Failure Plan

### How to Recognize a 429 Rate Limit
When the Gemini Flash Lite tier exhausts its 15 RPM or TPM quota:
- The runner will print:
  ```
  ⚠️ [RATE LIMIT 429] Encountered quota exhaustion before reaching approval gate...
  [RETRY] Backing off for 20s before retrying session...
  ```
- Or TrueForge will record: `429 Resource has been exhausted (e.g. check quota)`.

### What to Say on Stage
If a 429 occurs live:
> *"While the cloud model API is rate-throttling requests on our shared competition quota, the local Python engine and the sandbox checks keep running without the cloud model. Notice that our local Python engine and sandbox guardrails continue operating independently. Let me switch to our recorded reference run of the TrueForge live approval gate while we discuss the architecture."*

### How to Switch to the Backup Video
1. Have the backup video ([`docs/RECORDING.md`](docs/RECORDING.md)) queued in a visible media player at timestamp `02:30` (the TrueForge Live Turn section).
2. Alt-Tab to the media player and narrate the human approval gate interaction in the TrueForge UI.

### Pre-Demo Checklist (Mandatory Stage Prep)
- [ ] **No Runs for 3 Minutes Before Going on Stage**: Allow the rolling 1-minute RPM/TPM window to reset completely.
- [ ] **Check Google AI Studio Quota Page**: Verify that `google-gemini/gemini-3-1-flash-lite` requests and tokens have dropped to zero.
- [ ] **Confirm Spare Key Readiness**: Ensure a backup API key is tested in a local terminal beforehand, but **do not rotate keys on stage** to circumvent limits.
- [ ] **Clean State Check**: Run `scripts/reset_demo_state.ps1 -DryRun` to ensure baseline state is intact.
