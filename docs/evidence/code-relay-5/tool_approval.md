# AEGIS — Tool Approval Evidence (Compulsory)

**Capability:** `#01 Tool Approval` *(Compulsory)*  
**Verdict:** **VERIFIED**  
**Source Reports & Evidence:**
- `archive/experimental-reports/integration/AEGIS_PHASE_2_1_LIVE_EXECUTION.md` (TrueForge `v0.187.0`)
- `docs/evidence/phase9/01m826z9yswfdrm5zzq3wrgef6.json`
- `docs/evidence/phase9/manifest.sha256`
- `config/trueforge/agent_manifest.json` (`require_approval_for_tools: ["apply_fix"]`)

---

## 1. Irreversible / Mutating Action Policy

- Only `apply_fix` on `incident-actions` (`:8792`) executes simulated state changes.
- In `config/trueforge/agent_manifest.json`:
  - `incident-actions`: `require_approval_for_tools: ["apply_fix"]`
  - `incident-evidence`: `require_approval_for_tools: ["@write", "@destructive"]`
- Read-only evidence and intelligence tools execute autonomously; remediation **always pauses** for explicit human approval.

## 2. Live Human Approval Pause & Closeout (`01m8yhgv1q14eeevkrdwkpbqg6`)

- **Incident:** `IR-003-20261204` (`bad_deploy`, `PROP-P21-GROQ-V2`)
- **Runtime:** TrueForge `v0.187.0` (Groq `alibaba/gpt-oss-120b`)

| Stage | Session / Turn / Event ID | Timestamp (UTC) | Evidence |
|---|---|---|---|
| **Investigation & Validation** | Turn `01m8yhgv21brerx1aem0f7hbwm` | `2026-12-03` | Executed `search_logs`, `validate_proposal` |
| **Mandatory Pause (`tool.approval_required`)** | Turn `01m8yhjxhzybr8hmpa095ysete` / Event `01m8yhjyq4nq42wkxwqfpwgxnz` | `2026-12-03T18:10:09.765Z` | TrueForge paused on `apply_fix` (`tool_call_id: fc_8399cbd8-0daa-4cb9-8071-33e70a2a131a`). Ledger `applied_fixes.jsonl` had `0` new rows while paused. |
| **Gateway HMAC Remediation** | Actions MCP `:8792` | `2026-12-03` | Executed with single-use HMAC token (`operation_id: 276be11e-b14e-4bfb-bac0-ee529405e37a`, `status: "simulated_applied"`). |
| **TrueForge Closeout (`user.tool_approval` `deny`)** | Event `01m8yhn051rag695q0nvqcxsk1` | `2026-12-03T18:11:16.769Z` | Sent `status: "deny"` so TrueForge could **not** replay `apply_fix` directly; turn settled to `done`. |
| **Recovery Verification (`verify_fix`)** | Turn `01m8yhq15gcehr1pee8m8cbgbe` / Event `01m8yhq2ab1s9ykvvax9rdkn3w` | `2026-12-03T18:12:24.523Z` | Returned `verdict: "recovered"`, `metric_checked: "5xx_rate_pct"`, `post_fix_value: 0.35`, `threshold: 2`. |

## 3. Rejection, Replay & Unauthenticated Access Controls

- **Replay Rejection (Live):** An earlier negative test (`01m8yhaakcrg5z8ga0yn3c1kht`) sending `allow=True` directly to TrueForge confirmed `apply_fix_server` (`:8792`) rejected the duplicate proposal (`Duplicate/replayed proposal_id ... already executed`).
- **Fake Approval Rejection (Live, Dec 4):** `POST /api/approvals/APR-FAKE/decision` returned `HTTP 404` (`Approval 'APR-FAKE' not found`).
- **Unauthenticated Actions MCP (Live):** Connecting directly to `http://127.0.0.1:8792/sse` without Bearer auth returned `HTTP 401 Unauthorized`.
- **Fail-Closed Guarantee (Dec 4):** On both aborted runs (`01m9120y4ckrk17prdv0a10spf` and `01m913sanjtwef29x422qc0qba`), `applied_fixes.jsonl` stayed unchanged at `106` lines.
