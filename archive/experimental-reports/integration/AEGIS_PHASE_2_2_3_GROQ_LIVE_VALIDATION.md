# AEGIS Phase 2.2.3 — Groq-Powered Live E2E Validation Report

## 1. Executive Summary

This phase migrated the live TrueForge `incident-orchestrator` runtime (`http://localhost:8790`) from `google-gemini/gemini-3-6-flash` to the already-registered Groq provider **`alibaba` (`alibaba/gpt-oss-120b`)** while keeping `google-gemini` preserved untouched, keeping dynamic specialist sub-agents enabled (`dynamic_sub_agents.enabled: true`), keeping deferred MCP tool loading on `incident-intel` (`preload: false`), keeping Windows `sandbox.enabled: false`, and keeping `require_approval_for_tools: ["apply_fix"]` enforced across both TrueForge and Gateway HMAC gates.

**Overall Live E2E Outcome: PARTIAL / BLOCKED AT EXTERNAL GROQ QUOTA**

- Live Groq inference via TrueForge executed multi-turn investigations across `bad_deploy` scenarios, including sequential dynamic specialist sub-agents (`log-analyst`, `metrics-analyst`, `deploy-analyst`), deferred `incident-intel` tool discovery (`list_tools` / `get_tool_info`), historical recall (`recall_similar_incidents`), deterministic root-cause ranking (`rank_root_causes` -> `Bad code deploy causing application crash/NPE`, `0.98`), guardrail validation (`validate_proposal` -> `status="passed"` on `rollback_deploy`, `checkout-api`, `DEPLOY-087`), and rate-limit recovery/escalation without unintended side effects (`applied_fixes.jsonl` stayed at `106` lines throughout).
- Complete E2E settlement through `AWAITING_HUMAN_APPROVAL` -> explicit Gateway HMAC approval -> `apply_fix` -> `verify_fix` (`VERIFIED_RECOVERED`) -> memory write-back **could not complete** because the configured Groq organization tier (`org_01kvqn71b7e498n0h61f1bzgn1`, `service_tier: on_demand`) imposes an **`8,000 TPM`** (tokens per minute) ceiling and subsequently hit its **`200,000 TPD`** (tokens per day) limit (`Limit 200000, Used 197508, Requested 6108. Please try again in 26m2.111999999s`) on `openai/gpt-oss-120b`.

---

## 2. Environment & Provider Configuration (Observed & Redacted)

| Component | Endpoint / Identifier | Observed State |
| :--- | :--- | :--- |
| TrueForge Runtime | `http://localhost:8790` | Live (`@truefoundry/trueforge`) |
| Registered Groq Provider | `alibaba` (`type: alibaba`, `base_url: https://api.groq.com/openai/v1`) | Credentials present & redacted (`gpt-oss-120b`, `qwen3-8-27b`) |
| Preserved Gemini Provider | `google-gemini` (`base_url: https://generativelanguage.googleapis.com/v1beta`) | Preserved untouched (`4` models registered) |
| Orchestrator Agent | `incident-orchestrator` (`01m8jwxb5s1fsgd7pbyp11kfbq`) | Synced via `scripts/dev/update_agent_manifest.py` (`HTTP 200`) |
| Active Model Spec | `{"type": "fixed", "name": "alibaba/gpt-oss-120b", "params": {}}` | `reasoning_effort` omitted cleanly |
| Evidence MCP (SSE) | `http://127.0.0.1:8791` (`incident-evidence`, `preload: true`) | Live; unauthenticated `/sse` -> `HTTP 401` |
| Actions MCP (SSE) | `http://127.0.0.1:8792` (`incident-actions`, `preload: true`, `require_approval_for_tools: ["apply_fix"]`) | Live; unauthenticated `/sse` -> `HTTP 401` |
| Incident Intel MCP (SSE) | `http://127.0.0.1:8793` (`incident-intel`, `preload: false`) | Live; unauthenticated `/sse` -> `HTTP 401` |
| AEGIS Gateway | `http://127.0.0.1:8088` | `orchestrator_mode: "trueforge"`, `execution_mode: "simulated"` |

### Gateway Preflight Health & Security Observations
- `GET /api/health/live` -> `HTTP 200`, `status: "ok"`.
- Operator login (`POST /api/auth/login`) + CSRF cookie `aegis_csrf` -> `HTTP 200`.
- `GET /api/health` -> `orchestrator_mode: "trueforge"`, `execution_mode: "simulated"`, with `orchestrator`, `evidence_mcp`, `metrics_mcp`, `actions_mcp`, `intel_mcp`, `trueforge`, `memorystore`, `gateway_db`, and `auth_db` all `"live"`. `approvals_db` reported `"unavailable"` (`gateway: "degraded"`) because `applied_fixes.approvals.db` is created lazily when an approval is consumed.
- `GET /api/security/status` -> `encryption_algorithm: "AES-256-GCM"`, `approval_signing_configured: true`, `key_separation_valid: true`, `privacy_gateway: "active"`, `enforce_validation: true`.
- Pre-run `applied_fixes.jsonl` baseline line count: `106`.

---

## 3. Code & Manifest Changes Implemented

1. **`config/trueforge/agent_manifest.json`** (synced to TrueForge agent `01m8jwxb5s1fsgd7pbyp11kfbq`):
   - Set `manifest.model` to `{"type": "fixed", "name": "alibaba/gpt-oss-120b", "params": {}}`.
   - Disabled interactive UI/question tools (`ask_user_questions: {"enabled": false}`, `generative_ui: {"enabled": false}`) so headless Gateway runs cannot pause on `ask_user_question` instead of `tool.approval_required`.
   - Tightened orchestrator `instructions` (`~2.5 KB`, preserving `UNTRUSTED DATA` prompt-injection guardrail, sequential dynamic sub-agent delegation, deferred `incident-intel` discovery, `validate_proposal`, direct `apply_fix` invocation, and `verify_fix` recovery/re-plan rules).
   - Preserved `dynamic_sub_agents: {"enabled": true}`, `context_management` (`compaction`, `large_tool_response`), `sandbox: {"enabled": false, "file_downloads": false}`, and `require_approval_for_tools: ["apply_fix"]`.
2. **`gateway/services/trueforge_adapter.py`**:
   - Added `_resolve_tool_call_name` to unwrap TrueForge deferred `call_tool` envelopes (`arguments.tool_name`) inside `_extract_tool_names`, `_extract_investigation_artifacts`, and `_extract_verify_fix_result`.
   - Added bounded rate-limit recovery via `_poll_with_rate_limit_resume` shared by `start_incident_turn` and `run_verification_followup_turn`, with window-clearing backoff (`52.0s–64.0s`), `timeout_s=900.0`, and `max_rl_retries=18`.
   - Enforced safety invariants: retries strictly abort if `apply_fix` was already called, never blindly replay `user.tool_approval`, and fail fast on daily quota exhaustion via `_is_daily_quota_error` (`tokens per day` / `(tpd)` / multi-minute waits).
3. **`gateway/app.py` & `agents/report_writer.py`**:
   - Extracted shared `_escalate_worker_exception` used by both `worker` and `worker_trueforge` outer exception handlers so escalated TrueForge incidents retain `last_stage`, `escalation_reason`, `errors`, and structured `report_text`.
   - Fixed `write_escalation_summary` in `agents/report_writer.py` to iterate `state.timeline` (`ev.status`, `ev.timestamp`, `ev.event_description`) instead of the nonexistent `state.timeline_events` attribute.
4. **`tests/test_trueforge_bridge.py`**:
   - Added regression tests covering escalation brief preservation (`test_trueforge_aborted_turn_populates_escalation_report`), `429` retry-after / TPD quota detection (`test_rate_limit_retry_after_parsing_and_no_blind_apply_retry`), and deferred `call_tool` envelope unwrapping (`test_deferred_call_tool_envelope_unwrapping`).

---

## 4. Live Groq Execution Traces (`bad_deploy`)

| Incident ID | TrueForge Session / Turns | Key Live Observations | Outcome | `applied_fixes.jsonl` |
| :--- | :--- | :--- | :--- | :--- |
| `IR-003-f8fa2208457244bd` | `01m912srcfphksc2mggh95cfek` (`3` turns) | Exercised dynamic `log-analyst` thread, `list_tools`, and `trueforge.turn.rate_limit_backoff` (`26.12s`); each parent turn cost `~3,789–4,264` input tokens against `8,000 TPM`. | Escalated on `8,000 TPM` `429` with populated `report_text`. | `106 -> 106` |
| `IR-003-3bcdd132f2a14284` | `01m9131yccjxewxqxnbpfzrn81` (`2` turns) | Paused on `ask_user_question` instead of `tool.approval_required` -> led to disabling `ask_user_questions` & `generative_ui`. | Escalated cleanly (`no tool.approval_required event found`). | `106 -> 106` |
| `IR-003-973ffab16b7540db` | `01m9135yva23t9df1t7k5c34ma` (`11` turns, `450.73s`) | Ran `log-analyst` (`8f54acac...`), `query_metrics`, `get_deploy_history`, deferred `incident-intel` `list_tools` + `get_tool_info`, `recall_similar_incidents`, `rank_root_causes`, `get_runbook`, `get_tool_info("validate_proposal")`. Context reached `6,622` input tokens (`Requested 7504`). | Escalated on `8,000 TPM` `429`. | `106 -> 106` |
| `IR-003-d635fc53b66d4d22` | `01m913sanjtwef29x422qc0qba` (`8` turns, `438.52s`) | Sequentially spawned all `3` evidence sub-agents (`log-analyst` `00134ae7...`, `metrics-analyst` `201b4846...`, `deploy-analyst` `8cd093b3...`), ran deferred `recall_similar_incidents`, `rank_root_causes` (`Bad code deploy causing application crash/NPE`, `0.98`), and `validate_proposal` (`PROP-IR-003-d635fc53b66d4d22-1`, `rollback_deploy`, `checkout-api`, `DEPLOY-087`, `status="passed"`). Turn `01m9146jexx8zzj4bnfwkpxdn2` output pre-approval markdown text without an `apply_fix` tool call (`status="done"`). | Escalated cleanly without mutation -> led to hardening manifest Step 5 (`apply_fix` call required). | `106 -> 106` |
| `IR-003-d6a9b06da03047bc` | `01m9148r62xvb3nk4w93mcaz70` (`15` turns, `843.89s`) | Executed telemetry investigation + deferred `incident-intel` listing, then hit malformed empty `recall_similar_incidents` / `deferred-tools` retries under repeated rate-limit pauses until Groq rejected with daily quota `Limit 200000, Used 197508, Requested 6108`. | Escalated on Groq TPD `429` exhaustion (`26m2s` reset). | `106 -> 106` |

---

## 5. Verification Results (Post-Final Edit)

- **Targeted Suite (`test_trueforge_bridge.py`, `test_intel_mcp.py`, `test_adversarial_security.py`)**: `52 passed in 29.01s` (`ENFORCE_VALIDATION=1`).
- **Full Repository Suite (`pytest tests -q`)**: `275 passed, 3 skipped, 57 subtests passed in 152.77s` (`ENFORCE_VALIDATION=1`).
- **Secret Hygiene Scan (non-test code/config/docs)**: `0` matches (`SECRET_SCAN_HITS: []`).

---

## 6. Explicit Acceptance Verdict Table

| Criterion | Verdict | Basis |
| :--- | :--- | :--- |
| Groq `alibaba` provider used without duplicating credentials/provider and keeping `google-gemini` intact | **PASS** | Verified via `GET /api/v1/settings/model-providers` & `update_agent_manifest.py --verify-only` |
| TrueForge agent updated to `alibaba/gpt-oss-120b` with dynamic sub-agents, deferred `incident-intel`, compaction, `apply_fix` approval gate, and `sandbox: false` | **PASS** | Verified via `GET /api/v1/agents/01m8jwxb5s1fsgd7pbyp11kfbq` (`HTTP 200`) |
| Preflight dependency checks and unauthenticated MCP rejection (`HTTP 401` on `:8791–:8793`) | **PASS** | Observed `401` on all three MCP `/sse` endpoints and live Gateway health/security status |
| Live sequential specialist sub-agents, deferred MCP tool discovery, `rank_root_causes`, and `validate_proposal` on Groq | **PASS** | Observed in `IR-003-d635fc53b66d4d22` (`0.98` confidence, `DEPLOY-087`, `validate_proposal` `passed`) |
| Bounded `429` handling & preserved escalation reports without unintended writes | **PASS** | Verified across all 5 live runs (`applied_fixes.jsonl` stayed at `106`) and unit tests |
| Live E2E pause at `AWAITING_HUMAN_APPROVAL`, explicit Gateway HMAC approval, simulated fix application, `verify_fix` (`VERIFIED_RECOVERED`), and memory write-back | **FAIL / NOT VERIFIED** | Blocked before `apply_fix` approval pause by Groq `on_demand` tier limits (`8,000 TPM` and `200,000 TPD` exhaustion on `IR-003-d6a9b06da03047bc`) |
| Automated unit, Intel MCP, adversarial security, and full backend test suites | **PASS** | `52 passed` (targeted) and `275 passed, 3 skipped, 57 subtests passed` (full) after final edits |

---

## 7. Next Action Required to Complete Unverified E2E Gate

To finish the live approval pause, HMAC-signed remediation, and `verify_fix` recovery steps without weakening sub-agents or deferred MCP loading:
1. Either wait for the Groq `200,000 TPD` quota window reset (`~26m`) on a higher-TPM tier / Dev Tier, **or** configure an `on_demand` / higher-TPM provider/tier (`>= 30,000 TPM`) in TrueForge without exceeding the single-call token budget.
2. Re-trigger `POST /api/incidents/trigger` with `{"scenario": "bad_deploy", "auto_replan": true}`, approve the paused `apply_fix` proposal via `POST /api/approvals/{apr_id}/decision`, and capture the post-approval `verify_fix` (`VERIFIED_RECOVERED`) and memory write-back events.
