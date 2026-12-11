# AEGIS — Phase 2.1: Live TrueForge Execution Closure

**Branch:** `feat/trueforge-approval-bridge`  
**Base Commit (`HEAD`):** `0976cf5` (`feat: harden AEGIS approval, persistence, and recovery`)  
**Verdict:** **PASS WITH LIMITATIONS** *(Complete live unmocked TrueForge `v0.187.0` + Groq `openai/gpt-oss-120b` + Bearer MCP investigation, validation, approval pause, HMAC-authorized `apply_fix`, `user.tool_approval` closeout/resumption, and `verify_fix` `VERIFIED_RECOVERED` executed end-to-end; default registered `incident-orchestrator` kept on `google-gemini/gemini-3-6-flash`, and Groq free-tier `8,000` TPM required inter-turn pacing).*

---

## 1. Provider Readiness & Diagnostic Timeline

### A. Original Gemini Provider (`google-gemini` — Preserved Untouched)
- `google-gemini` remains configured in TrueForge SQLite DB (`GET /api/v1/settings/model-providers`).
- Single-shot live probes verified authentication and outbound TLS worked, while all 4 models returned upstream unavailability/quota errors:
  - `google-gemini/gemini-3-1-pro-preview`: `HTTP 429` Free-Tier quota limit `0` (`Please retry in 14h19m18s`)
  - `google-gemini/gemini-3-6-flash` (configured on `incident-orchestrator`), `gemini-3-7-flash`, `gemini-3-8-flash`: `HTTP 503` high demand

### B. User-Authorized Groq Integration (`alibaba` Driver -> `https://api.groq.com/openai/v1`)
- User authorized testing with a supplied Groq API key (stored exclusively inside TrueForge's local SQLite provider DB; never written to source, `.env`, logs, or docs).
- Available active tool/reasoning models verified on Groq: `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b` (`131,072` context; `8,000` TPM / `1,000` RPD rate limits on this org tier).
- **Compatibility Finding Solved:** Using `type: "custom"` caused TrueForge (`VercelAILLM.mjs`) to replay `reasoning_content` onto `role: assistant` messages in multi-turn tool loops, causing Groq HTTP `400` (`property 'reasoning_content' is unsupported`). Configuring Groq under TrueForge's `type: "alibaba"` provider (`base_url: "https://api.groq.com/openai/v1"`) with `reasoning_efforts` omitted triggers `VercelAILLM.mjs:453` to strip `thinkingBlocks` replay cleanly while `@ai-sdk/alibaba` posts standard `/chat/completions` requests without extra fields.

---

## 2. Code Fix Identified During Live Execution

- **Live TrueForge MCP `result`-Envelope Bug Fixed ([trueforge_adapter.py](file:///c:/PROJECTS/Incident%20Response/gateway/services/trueforge_adapter.py#L286-L310)):**  
  Live TrueForge `v0.187.0` wraps MCP `tool.response.content` JSON inside `{"result": {"success": true, ...}}`. Added `result`-dict unwrapping in `TrueForgeAdapter._unwrap_tool_response_json` and added unit regression test `test_unwrap_tool_response_json_handles_trueforge_result_envelope` in [test_trueforge_bridge.py](file:///c:/PROJECTS/Incident%20Response/tests/test_trueforge_bridge.py).

---

## 3. Agent & Live Read-Only Investigation Evidence

- **Registered Agent Preserved:** `incident-orchestrator` (`id: 01m8jwxb5s1fsgd7pbyp11kfbq`) remained untouched (`google-gemini/gemini-3-6-flash`), with zero duplicate agents created.
- **Minimal Live Inference:**
  - `groq/gpt-oss-120b` (`01m8ygnt5ghvq9ve8yevsqxaq1` / `01m8ygnt6jrbe7k52t2msjfdf8`) -> `done`, `"OK"` (`1152 in / 21 out`).
  - `groq/qwen3-8-27b` (`01m8ygnv46grnfk7d5t1qqxy3y` / `01m8ygnv4jtht0zg9kjv72c9zx`) -> `done`, `"OK"` (`1514 in / 48 out`).
- **Live 4-Tool Read-Only MCP Investigation (`bad_deploy`, `alibaba/gpt-oss-120b`):**
  - Session `01m8yh1zvp2bkp7wqd6rqy7bww`, Turn `01m8yh1zws4cw0r774rm8fa171`, Status `done`, Total tokens `8,810`.
  - Executed real Bearer-authenticated MCP tools: `search_logs` (`23` `NullPointerException`s), `query_metrics` (`5xx_rate_pct` peak `15.8`), `get_deploy_history` (`DEPLOY-087`), `rank_root_causes` (`leading_confidence: 0.98`).
  - Validated cleanly by `TrueForgeAdapter._validate_readonly_events` (`summary_len: 512`).

---

## 4. Live E2E Approval, Remediation & Recovery Evidence (Unmocked)

Executed via isolated temp ledgers (`$env:TEMP\aegis_p23`, `ENFORCE_VALIDATION=1`, `ENFORCE_APPROVAL=1`, `PRODUCTION_MODE=1`) against live TrueForge `:8790` + MCP servers `:8791`–`:8793` using an inline orchestrator AgentSpec (`alibaba/gpt-oss-120b` + `incident-orchestrator`'s MCP config with `require_approval_for_tools: ["apply_fix"]`), paced `65s` between turns for Groq's `8,000` TPM window:

- **Test Incident:** `IR-003-20261204` (`bad_deploy` scenario, `PROP-P21-GROQ-V2`)
- **Turn 1 (`01m8yhgv21brerx1aem0f7hbwm` in Session `01m8yhgv1q14eeevkrdwkpbqg6`):** `done` (`6,027` tokens). Real tool calls executed: `search_logs`, `validate_proposal`.
- **Approval Pause (`Turn 2: 01m8yhjxhzybr8hmpa095ysete`):** `paused` (`2,491` tokens) on `apply_fix` (`tool_call_id: fc_8399cbd8-0daa-4cb9-8071-33e70a2a131a`, `thread_id: main`). Verified `applied_fixes.jsonl` had `0` new records while paused.
- **Controlled Remediation (`Actions MCP :8792`):** Minted single-use Gateway HMAC token (`APR-IR-003-20261204-PROP-P21-GROQ-V2`) -> `TrueForgeAdapter.execute_approved_fix_via_mcp` returned `status="simulated_applied"`, `operation_id="276be11e-b14e-4bfb-bac0-ee529405e37a"` (`1548.69ms`).
  - *(Note: An earlier negative test `01m8yhaakcrg5z8ga0yn3c1kht` where `allow=True` was sent to TrueForge verified that `apply_fix_server` `:8792` strictly rejected TrueForge's unauthenticated/duplicate `apply_fix` replay: `Duplicate/replayed proposal_id 'PROP-P21-GROQ-1' already executed.`)*
- **TrueForge Pause Closeout / Resumption (`submit_tool_approval`):** Sent `user.tool_approval` with snake_case `tool_call_id` + `thread_id` and `allow=False, reason="Executed via Gateway-authorized Actions MCP operation_id=276be11e-b14e-4bfb-bac0-ee529405e37a"` (matching `gateway/app.py:1929`). Turn `01m8yhjxhzybr8hmpa095ysete` settled cleanly to `done`.
- **Recovery Verification (`Turn 3: 01m8yhq15gcehr1pee8m8cbgbe`):** `TrueForgeAdapter.run_verification_followup_turn` executed `verify_fix` on `:8793` (`3128.08ms`), returning **`VERIFIED_RECOVERED`** (`verdict="recovered"`, `metric_checked="5xx_rate_pct"`, `post_fix_value=0.35`, `threshold=2.0`).

---

## 5. Verification After Final Code Edit

- `python -m py_compile gateway/services/trueforge_adapter.py tests/test_trueforge_bridge.py` -> **exit 0**
- `$env:ENFORCE_VALIDATION="1"; python -m pytest tests -q` -> **269 passed, 2 skipped, 57 subtests passed in 110.23s (`exit 0`)**
  - Skipped: Windows POSIX permission check (`test_backup_recovery.py:481`) and `AEGIS_RUN_LIVE_TRUEFORGE_B3`-gated test (`test_trueforge_readonly_spike.py:440`).
- Temporary TrueForge and MCP processes were cleanly stopped via `start_all.ps1 -Stop` after testing.

---

## 6. Remaining Limitations & Verdict

1. Default registered `incident-orchestrator` (`01m8jwxb5s1fsgd7pbyp11kfbq`) remains pointed at `google-gemini/gemini-3-6-flash` (preserved intact); full live E2E used an inline AgentSpec with the same MCP servers and `alibaba/gpt-oss-120b`.
2. Groq free/on-demand org tier enforces `8,000` TPM, requiring multi-turn pacing (`~65s`) unless upgraded or swapped to a higher-TPM model/tier.
3. Temporary provider entry `alibaba` (pointing to `https://api.groq.com/openai/v1` in local TrueForge SQLite DB) remains alongside untouched `google-gemini` unless the user asks to switch `incident-orchestrator` or remove it.

**Final Verdict:** **PASS WITH LIMITATIONS** — Unmocked live TrueForge + Groq agent investigation, validation, `tool.approval_required` pause, HMAC-authorized Actions MCP remediation, snake_case `submit_tool_approval` resumption, and `verify_fix` `VERIFIED_RECOVERED` have all been demonstrated end-to-end alongside `269 passed` regression tests under `ENFORCE_VALIDATION=1`.
