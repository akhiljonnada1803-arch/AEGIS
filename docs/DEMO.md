# Incident Response Agent & TrueForge Demo Guide (Free-Tier Safe)

This document outlines the **4 to 5 minute live presentation flow** for judges and evaluators at Code Relay 5.0 (*Agentic AI & Automation with TrueForge* track).

---

## 1. Demo Schedule & Stage Plan (4–5 Minutes)

To protect against Gemini Free-Tier rate limits (15 RPM / TPM quota), the demonstration strictly front-loads all **LLM-free local architectural steps**, followed by **AT MOST ONE live TrueForge turn** (`decoy_deploy`, which executes only 8 model calls).

| Time | Step | Action | Command / Target | What to Say (Talk Track) |
| :--- | :---: | :--- | :--- | :--- |
| **0:00 - 0:30** | **1** | System Overview & Hygiene | `run_demo.ps1` $\to$ **[1]** | *"Our system fuses multi-agent investigation, deterministic pre-execution guardrails, and TrueForge human-in-the-loop approval. We begin by resetting our demo state to a clean, reproducible baseline."* |
| **0:30 - 1:45** | **2** | Python Memory Acceleration | `run_demo.ps1` $\to$ **[2]** | *"Notice that our core Python pipeline runs 100% locally with zero cloud API consumption. In run 1, registration-api experiences a connection pool leak. The agent investigates, plans a fix, and stores approver preferences. In run 2, when the issue recurs, the agent instantly recalls past memory and retrieves past constraints."* |
| **1:45 - 2:30** | **3** | Deterministic Guardrails (LLM-Free) | `run_demo.ps1` $\to$ **[3]** | *"We do not allow LLMs to execute dangerous actions unchecked. Step 3 demonstrates our sandbox guardrails running out-of-process without LLM calls. An invalid proposal is deterministically blocked by pattern mismatch and temporal causality checks."* |
| **2:30 - 3:00** | **4** | Security Defense: Port 8792 401 | `run_demo.ps1` $\to$ **[4]** | *"Our action server enforces defense-in-depth: port 8792 requires Bearer token authentication. Any attempt to bypass TrueForge and call apply_fix directly without the secret token receives an immediate HTTP 401 Unauthorized."* |
| **3:00 - 4:15** | **5** | Single Live TrueForge Turn (Decoy) | `run_demo.ps1` $\to$ **[5]** | *"Now we demonstrate the live TrueForge Agent Harness. We run the decoy_deploy scenario (optimized at 8 model calls). Notice the telemetry contains a decoy config change 1.5 hours prior. The agent ignores the decoy, correlates logs with DEPLOY-092, validates the rollback, pauses at the human approval checkpoint, and verifies recovery via post-fix metrics."* |
| **4:15 - 5:00** | **—** | Wrap-Up & Evaluation | Review Artifacts | *"We have proven deterministic guardrails, zero-token local acceleration, defense-in-depth token security, and real human-in-the-loop pause gates under TrueForge."* |

---

## 2. Step-by-Step Expected Outputs

### Step 1: Reset State (LLM-Free)
- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 1`
- **Expected Output:**
  - `memory.json` backed up and reset to 3 synthetic seed records (`HIST-101`, `HIST-102`, `HIST-103`).
  - `applied_fixes.jsonl` backed up and cleared to 0 lines.
  - Previous reports moved to `data/backups/`.

### Step 2: Python Memory Story (LLM-Free)
- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 2`
- **Expected Output:**
  - Run 1 (`db_conn_leak`): Parallel investigation (logs, metrics, deploys). Identifies `CFG-204`. Proposes `revert_config`. Verified `RECOVERED` (error rate drops to 0.35%).
  - Run 2 (`db_conn_leak_repeat`): Memory engine matches historical incident `HIST-101` and retrieves past operator note: *"Approved with rolling restart constraint"*.

### Step 3: Scripted Deterministic Guardrail Demo (LLM-Free)
- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 3`
- **Expected Output:**
  - Direct call to `validate_proposal` for `revert_config` on `CFG-218` (incident `IR-005`):
  - Returns: `status: "failed"`
  - `failed_reasons`:
    1. *"Pattern mismatch: action 'revert_config' is not sanctioned for dominant error 'NullPointerException'. Allowed actions: ['rollback_deploy']"*
    2. *"Temporal mismatch: delta 4955s outside allowable causality window (600s)."*

### Step 4: Security Defense — Port 8792 Token Bypass (LLM-Free)
- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 4`
- **Expected Output:**
  - `curl.exe -s -i http://127.0.0.1:8792/sse`
  - Returns `HTTP/1.1 401 Unauthorized` with body: `{"error": "Unauthorized: invalid or missing bearer token"}`.

### Step 5: Live TrueForge Decoy Run (Single Turn, 8 Model Calls)
- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 5`
- **Expected Output:**
  - TrueForge agent discovers tools on `incident-evidence`, `incident-intel`, and `incident-actions`.
  - Investigates `IR-005`. Validates `rollback_deploy` on `DEPLOY-092`.
  - Pauses turn in `[APPROVAL REQUIRED]` state.
  - Auto-approved via TrueForge SDK.
  - Calls `verify_fix(IR-005, operation_id)`.
  - Metric drops to `0.32%` (verdict: `recovered`). Incident closed.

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
> *"While the cloud model API is rate-throttling requests on our shared competition quota, our local architecture guarantees complete deterministic safety. Notice that our local Python engine and sandbox guardrails continue operating independently. Let me switch to our recorded reference run of the TrueForge live approval gate while we discuss the architecture."*

### How to Switch to the Backup Video
1. Have the backup video ([`docs/RECORDING.md`](file:///c:/PROJECTS/Incident%20Response/docs/RECORDING.md)) queued in a visible media player at timestamp `02:30` (the TrueForge Live Turn section).
2. Alt-Tab to the media player and narrate the human approval gate interaction in the TrueForge UI.

### Pre-Demo Checklist (Mandatory Stage Prep)
- [ ] **No Runs for 3 Minutes Before Going on Stage**: Allow the rolling 1-minute RPM/TPM window to reset completely.
- [ ] **Check Google AI Studio Quota Page**: Verify that `google-gemini/gemini-3-1-flash-lite` requests and tokens have dropped to zero.
- [ ] **Confirm Spare Key Readiness**: Ensure a backup API key is tested in a local terminal beforehand, but **do not rotate keys on stage** to circumvent limits.
- [ ] **Clean State Check**: Run `scripts/reset_demo_state.ps1 -DryRun` to ensure baseline state is intact.
