# AEGIS — Phase 14: Unified TrueForge Execution Plan Under Gemini Free-Tier 5 RPM

**Date:** `2026-12-12`  
**Branch:** `competition/code-relay-5-ready`  
**Mode:** **READ-ONLY PLANNING** — zero Gemini API requests, zero TrueForge sessions, zero code/config/evidence changes.

---

## 1. Actual Request Flow (Model vs. Local / Deterministic)

| Stage | Operation | Gemini API Call? | Local / Deterministic? |
|---|---|---:|---:|
| 1 | Incident intake (`POST /api/incidents/trigger` / session create) | No | Yes (FastAPI + SQLite) |
| 2 | Parent plans & spawns dynamic sub-agents (`create_sub_agent`) | **Yes (`1`)** | Spawns TrueForge dynamic threads |
| 3 | Each sub-agent selects MCP tool (`log`, `metrics`, `deploy`) | **Yes (`3 × 1 = 3`)** | — |
| 4 | Evidence MCP execution (`search_logs`, `query_metrics`, `get_deploy_history` on `:8791`) | No | Yes (local Python SSE MCP) |
| 5 | Each sub-agent formats hand-back summary (`thread.done`) | **Yes (`3 × 1 = 3`)** | — |
| 6 | Deferred tool listing (`list_tools` on `deferred-tools`) | **Yes (`1`)** | Local `DeferredTool.js` lookup |
| 7 | Deferred schema fetch (`get_tool_info` batched) | **Yes (`1`)** | Local `DeferredTool.js` lookup |
| 8 | Deferred invocation (`call_tool` → `recall_similar_incidents`, `rank_root_causes`, `validate_proposal`) | **Yes (`1` batched)** | Intel MCP `:8793` execution is local |
| 9 | Pre-approval gate (`apply_fix` invocation) | **Yes (`1`)** | `tool.approval_required` pause is local |
| 10 | Human approval / rejection (`POST /api/approvals/{id}/decision`) | No | Yes (HMAC-SHA256 + SQLite WAL) |
| 11 | Simulated remediation (`apply_fix` on `:8792`) | No | Yes (Gateway → Actions MCP) |
| 12 | TrueForge pause closeout (`user.tool_approval` `deny`) + `verify_fix` follow-up | **Yes (`1–2`)** | `verify_fix` MCP execution is local |
| 13 | Final report generation | **Yes (`1`)** | Audit chain persistence is local |

*(Note: TrueForge executes each LLM tool-selection step as a Gemini request; the MCP server tool executions themselves are strictly local and cost **0** Gemini requests.)*

---

## 2. Request Budget Table (`IR-003` / `bad_deploy`)

| Operation | Expected Model Requests | Retry Allowance | Estimated Duration (at `5 RPM`, `~13s`/req) |
|---|---:|---:|---:|
| Parent spawns 3 dynamic sub-agents (sequential) | `1` | `1` | `~15s` |
| `log-analyst` (tool call + hand-back) | `2` | `1` | `~30s` |
| `metrics-analyst` (tool call + hand-back) | `2` | `1` | `~30s` |
| `deploy-analyst` (tool call + hand-back) | `2` | `1` | `~30s` |
| Deferred Tools: `list_tools` | `1` | `0` | `~13s` |
| Deferred Tools: `get_tool_info` (batched) | `1` | `0` | `~13s` |
| Deferred Tools: `call_tool` (`rank_root_causes` + `validate_proposal`) | `1` | `1` | `~15s` |
| Pre-approval `apply_fix` pause | `1` | `1` | `~15s` |
| Post-approval `deny` closeout + `verify_fix` + summary | `2` | `1` | `~30s` |
| **TOTAL (Min / Typical / Worst Bounded)** | **`13` min / `15–16` typical** | **`+7` worst** | **`~3m 10s` min / `4.5–6m` typical / `8–10m` worst** |

- **Comparison with Phase 4 (`01m9mngxnc8z239vsgya7bn63j`, no sub-agents):** Phase 4 needed **5 model calls** (`49s`) — right at the `5 RPM` ceiling with zero margin. Adding 3 dynamic sub-agents adds **+8 minimum requests**, guaranteeing `HTTP 429` if unpaced.

---

## 3. Concurrency & Rate-Limit Analysis

- **Do 3 sub-agents execute simultaneously?** Yes, if spawned in one parallel batch (as observed in Dec 4 `01m9120y4ckrk17prdv0a10spf`, where all 3 called Gemini in `< 1s` and triggered `HTTP 429` `limit: 5`).
- **Does each sub-agent call Gemini independently?** Yes (at least 2 calls per sub-agent).
- **Can requests exceed `5 RPM`?** **Guaranteed** without sequential delegation and inter-turn pacing.
- **Existing rate-limit handling (`gateway/services/trueforge_adapter.py:319-395`):**
  - `_poll_with_rate_limit_resume` honors `Retry-After` + bounded exponential backoff + jitter (`2.0s`–`64.0s`), `max_rl_retries=18`, checks `self.timeout_s`, fails fast on daily quota (`tokens per day`), and **strictly aborts automatic retry once `apply_fix` has been invoked**.
  - **Gap:** TrueForge itself does **not** globally rate-limit outbound Gemini calls across sibling sub-agent threads.

---

## 4. Safe Pacing & Abort Policy

- **Request spacing (external / sequential):** `>= 13–15s` between turns to stay under `5 RPM`.
- **Backoff:** Exponential + jitter capped at `64s` (honoring `Retry-After`).
- **Max retries:** `<= 6` total `429` retries per demo run (tighter than adapter default `18` for live stage safety).
- **Session timeout:** `600s` (`10 min`) hard ceiling for a paced free-tier run.
- **Safe abort conditions:**
  1. Never auto-retry `apply_fix` or any action that may have begun executing.
  2. Fail fast on daily quota exhaustion or consecutive `Headers Timeout Error` (`>= 2`).
  3. On abort, Gateway transitions the incident to `ESCALATED` with zero ledger mutations (`applied_fixes.jsonl` unchanged).
- **Approval gate:** Strictly preserved (`require_approval_for_tools: ["apply_fix"]`, HMAC-SHA256, single-use SQLite WAL).

---

## 5. Recommended Demo Procedure (`IR-003` / `bad_deploy`)

1. **Sequential delegation only** (`log-analyst` → wait `thread.done` → `metrics-analyst` → wait `thread.done` → `deploy-analyst` → wait `thread.done`). Do **not** fan out 3 parallel `create_sub_agent` calls on a `5 RPM` key.
2. **Batch Deferred Tools calls** (`get_tool_info` for `rank_root_causes` + `validate_proposal` in one call; `call_tool` batched in one call) to save 2–4 requests.
3. **Human approval pause:** Wait for explicit click/rejection; never bypass.
4. **If `429` hits during live judging:** Immediately switch to the **hosted Python reference pipeline** (zero `429`, ~`5.4s` median active time) and walk judges through the verified archived transcripts (`01m9mngxnc8z239vsgya7bn63j`, `01m913sanjtwef29x422qc0qba`, `01m8yhgv1q14eeevkrdwkpbqg6`).

---

## 6. Final Feasibility Verdict

- **For a 3-minute live pitch on free-tier `5 RPM` Gemini:** **NOT FEASIBLE** — even at theoretical minimum (`13` requests × `13s` = `~2m 50s`), there is zero headroom for human approval, narration, or a single `429`/timeout.
- **For an offline recorded run (paced `13–15s`/req, `~5–8 min`):** **FEASIBLE with bounded retries**, provided sub-agents run **sequentially** (1 at a time) rather than in parallel.
- **Recommended primary live-pitch path:** Hosted **Python reference pipeline** + verified TrueForge evidence package (`4/6` demonstrated).
