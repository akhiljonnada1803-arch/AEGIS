# AEGIS — Code Relay 5.0 TrueForge Capability Matrix

**Audit Date:** `2026-12-12`  
**Evaluation Scope:** Mandatory TrueForge requirement (minimum **4 of 6** core capabilities, with **01 Tool Approval** compulsory).  
**Score (Evidence-Backed):** **4 / 6 VERIFIED** (across live TrueForge runtime runs `v0.187.0`–`v0.188.0`).  
**Sanitization Note:** No API keys, tokens, credentials, local usernames, or organization IDs are included in this package. All remediation actions referenced are **simulated**.

| # | TrueForge Capability | Verdict | Primary Session / Evidence | Notes & Limitations |
|---|---|---|---|---|
| **01** | **Tool Approval** *(Compulsory)* | **VERIFIED** | `01m8yhgv1q14eeevkrdwkpbqg6` (Phase 2.1, `v0.187.0`), Phase 9 (`docs/evidence/phase9/`) | Live `tool.approval_required` pause on `apply_fix`, `user.tool_approval` `deny` closeout, unauthenticated MCP `HTTP 401`, and replay rejection on Actions MCP. See [tool_approval.md](tool_approval.md). |
| **02** | **Sub-Agents** *(Dynamic)* | **VERIFIED** | `01m913sanjtwef29x422qc0qba` & `01m9120y4ckrk17prdv0a10spf` (Dec 4, `v0.188.0`) | Genuine `type: "dynamic"` `create_sub_agent` threads (`log-analyst`, `metrics-analyst`, `deploy-analyst`) all completed `status: "done"` in `01m913sanjtwef29x422qc0qba`, returned findings to `main`, and fed `rank_root_causes` (`0.98`) + `validate_proposal` (`passed`). Stopped before `apply_fix`. See [subagent_execution.md](subagent_execution.md). |
| **03** | **Memory** *(Native TrueForge)* | **NOT VERIFIED** | Local runtime DB check (`memory_ingest_cursor`: `0` rows) | Native TrueForge memory in the inspected local package (`v0.185.1`) requires external `zep` provider + `TRUEFOUNDRY_MEMORY_API_KEY`. Python `MemoryStore` and `incident-intel` MCP recall are **not** counted as native TrueForge memory. |
| **04** | **Context Engineering** *(Deferred Tools)* | **VERIFIED** | `01m9120y4ckrk17prdv0a10spf` & `01m913sanjtwef29x422qc0qba` (Dec 4, `v0.188.0`) | TrueForge native Deferred Tools (`list_tools` -> `get_tool_info` -> `call_tool`) lazily loaded `incident-intel` schemas on demand while keeping `tool_definitions` constant at `1,398` tokens. `compaction` itself was not triggered live. See [context_engineering.md](context_engineering.md). |
| **05** | **MCP Tools & Skills** | **VERIFIED** | Phase 9, Phase 2.1, Dec 4 runs | All three Bearer-authenticated SSE MCP servers (`incident-evidence :8791`, `incident-actions :8792`, `incident-intel :8793`) verified live. Unauthenticated `/sse` probes returned `HTTP 401`. Runbook `SKILL_bad_deploy.md` verified in Phase 9. See [mcp_integration.md](mcp_integration.md). |
| **06** | **Sandboxed Code Execution** | **NOT VERIFIED** | `config/trueforge/agent_manifest.json` (`sandbox.enabled: false`) | Disabled on Windows (`win32` unsupported). |

## Important Honest Disclosure

1. **Cross-Session Evidence:** No single uninterrupted turn yet demonstrated all 4 verified capabilities (`01`, `02`, `04`, `05`) end-to-end inside one session because of external free-tier rate limits (`HTTP 429`: Gemini `5 RPM`, Groq `8,000 TPM`).
2. **Runtime Version Spread:** Phase 2.1 executed on TrueForge `v0.187.0`; December 4 runs (`01m9120y4ckrk17prdv0a10spf` and `01m913sanjtwef29x422qc0qba`) executed on `v0.188.0`; workspace SDK is `v0.185.0`; current local npx cache inspected is `v0.185.1`.
3. **Simulated Remediation:** All `apply_fix` and `verify_fix` operations run against synthetic telemetry and state models — not production infrastructure.

## Source Locations Referenced

- `archive/experimental-reports/integration/AEGIS_PHASE_2_1_LIVE_EXECUTION.md`
- `archive/experimental-reports/integration/AEGIS_PHASE_2_2_2_LIVE_VALIDATION.md`
- `archive/experimental-reports/integration/AEGIS_PHASE_2_2_3_GROQ_LIVE_VALIDATION.md`
- `docs/evidence/phase9/01m826z9yswfdrm5zzq3wrgef6.json`
- `docs/evidence/phase9/manifest.sha256`
- `config/trueforge/agent_manifest.json`
