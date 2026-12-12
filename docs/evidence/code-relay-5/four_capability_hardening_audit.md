# AEGIS — Code Relay 5.0: Four-Capability Hardening Audit

**Date:** `2026-12-12`  
**Mode:** **AUDIT ONLY** — no application code, configuration, tests, frozen evidence, or Git history modified.  
**Baseline:** `4 / 6` demonstrated capabilities on TrueForge **`v0.188.0`**; Phase 4 session `01m9mngxnc8z239vsgya7bn63j` verified; `55 passed, 2 subtests passed` regression baseline.  
**Scope:** `#01 Tool Approval`, `#02 Dynamic Sub-Agents`, `#04 Context Engineering (Deferred Tools)`, `#05 MCP Tools & Skills`.

---

## Executive Summary & Priority Matrix

| Priority | Count | Summary |
|---|---:|---|
| **P0** | **1** | Default repo manifest (`config/trueforge/agent_manifest.json`) still pins `alibaba/gpt-oss-120b`, which fails native Deferred Tools routing (`list_tools` wrapped in `call_tool`). |
| **P1** | **5** | (1) Unpinned `npx @truefoundry/trueforge` in `start_all.ps1`; (2) `state.py:223` allows optional `action_payload_hash` omission; (3) `trueforge_adapter.py` lacks explicit `thread.created`/`thread.done` aggregation & retry deduplication; (4) no CI manifest guard enforcing `incident-intel: preload: false, preload_tools: []`; (5) `state.py:201` lacks future `issued_at` check. |
| **P2** | **5** | (1) `compaction` / `large_tool_response` unexercised live; (2) `get_tool_output_schema` unexercised live; (3) native TrueForge `skill` table has `0` rows (document or register natively); (4) `SKILL_*.md` integrity contract test; (5) Windows MCP SSE graceful-shutdown / port-cleanup test. |

---

## 1. Capability #01 — Tool Approval Audit

### Verified Strengths
- **HMAC-SHA256 & constant-time comparison:** `state.py:125-230` (`issue_approval_token`, `verify_approval_token`) uses `hmac.compare_digest` for signature verification (line `188`) and `action_payload_hash` verification (line `224`).
- **Atomic cross-process single-use consumption:** `storage/approval_store.py:51-92` (`SQLiteApprovalStore.consume_approval`) uses SQLite WAL + `BEGIN IMMEDIATE` with `PRIMARY KEY (approval_id)` and `UNIQUE (proposal_id)` constraints.
- **Explicit rejection verified live (Phase 4):** `01m9mnjdzytw6p7ma8v712kzzj` (`tool.approval_required`) → `01m9mnm2qx8b9hmm0cz76den1f` (`user.tool_approval` `deny`, `HTTP 201`) → `01m9mnm2r7y7fgje7s34a8tgkg` (blocked) → `applied_fixes.jsonl` unchanged (`161` → `161`).
- **Existing tests (`tests/test_approval_bridge.py`, `tests/test_validation_enforcement.py`):** 16 tests covering allow/deny bridging, proposal/incident mismatch, expiry, replay, concurrent single-use replay, missing secret fail-closed, stale/missing validation records.

### Gaps & Weaknesses
| ID | Priority | Finding | Location | Recommended Fix |
|---|---|---|---|---|
| **TA-1** | **P1** | `action_payload_hash` check is skipped when **both** token and expected hashes are empty (`if tok_hash or exp_hash:`). Safe for legacy compatibility, weaker in strict production mode. | `state.py:221-228` | Require non-empty `action_payload_hash` when `PRODUCTION_MODE=1` / `ENFORCE_VALIDATION=1`. |
| **TA-2** | **P1** | Expiration check validates `expires_at` (`time.time() > exp`) but does not reject tokens with future `issued_at` (`issued_at > now + skew`) or non-numeric `issued_at`. | `state.py:200-202` | Add bounded clock-skew validation on `issued_at` (e.g., reject `issued_at > now + 30`). |
| **TA-3** | **P2** | No automated test verifying Gateway-level UI reject → TrueForge `user.tool_approval` `deny` across a simulated Gateway restart. | `tests/test_approval_bridge.py` | Add isolated restart + explicit reject integration test. |

---

## 2. Capability #02 — Dynamic Sub-Agents Audit

### Verified Strengths
- `dynamic_sub_agents.enabled: true` preserved on `incident-orchestrator` (`01m8jwxb5s1fsgd7pbyp11kfbq`) and `config/trueforge/agent_manifest.json`.
- Historical `v0.188.0` evidence (`01m913sanjtwef29x422qc0qba`, `2026-12-04`) verified all 3 genuine `type: "dynamic"` sub-agent threads (`log-analyst`, `metrics-analyst`, `deploy-analyst`) completed `status: "done"` and fed `rank_root_causes` (`0.98`) + `validate_proposal` (`passed`).

### Gaps & Weaknesses
| ID | Priority | Finding | Location | Recommended Fix |
|---|---|---|---|---|
| **SA-1** | **P1** | `TrueForgeAdapter._poll_with_rate_limit_resume` tracks flattened tool names (`_extract_tool_names`) but does not explicitly track per-thread `thread.created` / `thread.done` status, retry deduplication (e.g. `deploy-analyst` failed once then succeeded in `01m913sanjtwef29x422qc0qba`), or per-sub-agent timeouts. | `gateway/services/trueforge_adapter.py:319-395` | Add a small read-only helper summarizing unique sub-agent outcomes (deduped by role, keeping final `done` state and recording transient errors). |
| **SA-2** | **P2** | Reproducibility gap: sub-agents were **not** re-run in Phase 4 (`google-gemini/gemini-3-6-flash` ran direct single-agent calls to fit within Gemini's free-tier `5 RPM`). | Phase 4 evidence | Run a paced sequential sub-agent smoke check on a higher-RPM tier before final live demo. |
| **SA-3** | **P2** | Missing unit tests in `tests/test_trueforge_bridge.py` for partial sub-agent failure, retried sub-agent deduplication, and provenance preservation. | `tests/test_trueforge_bridge.py` | Add mocked event-stream fixtures modeled on `01m913sanjtwef29x422qc0qba`. |

---

## 3. Capability #04 — Context Engineering (Deferred Tools) Audit

### Verified Strengths
- TrueForge `v0.188.0` `DeferredTool.js:47-325` cleanly registers `list_tools`, `get_tool_info`, `get_tool_output_schema`, and `call_tool` on `deferred-tools` (`LocalToolMCP`).
- Phase 4 live run (`01m9mngxnc8z239vsgya7bn63j`, `google-gemini/gemini-3-6-flash`) executed the complete native lifecycle (`list_tools` → `get_tool_info` ×3 → `call_tool` ×3) with `tool_definitions` fixed at **`1,121` tokens** (`-19.8%` vs Dec 4's `1,398`).

### Implemented vs Live-Demonstrated Distinction
- **Demonstrated live:** `list_tools`, `get_tool_info`, `call_tool`, selective schema loading (`1,121` tokens).
- **Implemented in runtime/manifest, NOT demonstrated live:** `get_tool_output_schema`, `compaction` (`0` DB events), `large_tool_response` (`1` DB mention).

### Gaps & Weaknesses
| ID | Priority | Finding | Location | Recommended Fix |
|---|---|---|---|---|
| **CE-1** | **P0** | Default repo manifest still specifies **`alibaba/gpt-oss-120b`**, which failed Phase 1 & Phase 2 by wrapping `list_tools` inside `call_tool` (and `qwen3-8-27b` hallucinated `call_search_tool`). | `config/trueforge/agent_manifest.json:7` | Switch default model to a Phase 3/4-verified model (`google-gemini/gemini-3-6-flash` or `google-gemini/gemini-3-7-flash` when available), or explicitly document provider choice. |
| **CE-2** | **P1** | No automated test prevents accidental regression of `incident-intel.preload` back to `true` or non-empty `preload_tools`. | `tests/` | Add a lightweight manifest assertion test checking `preload is False` and `preload_tools == []` for `incident-intel`. |
| **CE-3** | **P2** | `compaction` and `large_tool_response` remain unexercised live (`0` compaction events in `db.sqlite`). | Runtime evidence | Optional: add one bounded `raw_window=true` stress run with an explicit `input_tokens` compaction trigger for demo completeness. |
| **CE-4** | **P2** | `get_tool_output_schema` implemented in `DeferredTool.js:239-284` but never called in live logs. | `DeferredTool.js` | Document clearly as implemented-only (do not claim live demonstration). |

---

## 4. Capability #05 — MCP Tools & Skills Audit

### Verified Strengths
- All 3 MCP servers enforce constant-time Bearer authentication via shared `BearerAuthMiddleware` (`mcp_http_common.py:29` using `hmac.compare_digest`), verified live with `HTTP 401` on unauthenticated `/sse`.
- `tests/test_mcp_security.py` verifies SSE + Streamable HTTP auth, production-mode consistency, and launcher token isolation.
- Runbooks (`runbooks/SKILL_*.md`) are mapped through an explicit allowlist in `incident_intel_server.py:73-105` and served via `get_runbook` (line `804`).
- **Explicit honesty note:** MCP `get_runbook` retrieval is **not** native TrueForge skill registration (`0` rows in TrueForge SQLite `skill` table).

### Gaps & Weaknesses
| ID | Priority | Finding | Location | Recommended Fix |
|---|---|---|---|---|
| **MCP-1** | **P1** | `start_all.ps1` launches TrueForge with unpinned `npx --yes @truefoundry/trueforge`, which can drift away from verified `v0.188.0`. | `start_all.ps1:170` | Pin to `@truefoundry/trueforge@0.188.0` (matching `Dockerfile.trueforge`) or prefer the cached `0.188.0` CLI entrypoint. |
| **MCP-2** | **P2** | No contract test checks that every file mapped in `incident_intel_server.py:73-105` exists under `runbooks/`, parses as UTF-8, and passes secret scanning. | `tests/test_intel_mcp.py` | Add a fast offline runbook allowlist integrity test. |
| **MCP-3** | **P2** | TrueForge's native `skill` table is empty (`0` rows); judges expecting native skill registration may ask why runbooks are MCP-served. | TrueForge DB / docs | Keep the explicit caveat in submission docs (or optionally evaluate native `skill` registration in a Linux/container runtime). |
| **MCP-4** | **P2** | No automated Windows test verifying graceful MCP SSE shutdown leaves ports `8791–8793` unbound. | `start_mcp_servers.ps1` | Add an opt-in smoke check for start/stop port release. |

---

## 5. Prioritized Implementation Plan (Not Yet Applied)

1. **Wave 1 — P0 / Reproducibility Lock (lowest risk, highest impact):**
   - `CE-1`: Update `config/trueforge/agent_manifest.json` default model to `google-gemini/gemini-3-6-flash` (with user approval).
   - `CE-2`: Add manifest regression test locking `incident-intel: preload: false, preload_tools: []` and `require_approval_for_tools: ["apply_fix"]`.
   - `MCP-1`: Pin `start_all.ps1` TrueForge launch to `0.188.0`.
2. **Wave 2 — P1 / Security & Adapter Hardening:**
   - `TA-1`: Enforce mandatory non-empty `action_payload_hash` when `PRODUCTION_MODE=1` / `ENFORCE_VALIDATION=1`.
   - `TA-2`: Add `issued_at` future-timestamp skew check in `verify_approval_token`.
   - `SA-1`: Add read-only sub-agent thread summary/deduplication helper in `TrueForgeAdapter`.
3. **Wave 3 — P2 / Test Completeness & Demo Polish:**
   - `TA-3`, `SA-3`, `MCP-2`: Add isolated regression tests (restart+reject, retried sub-agent event fixtures, `SKILL_*.md` allowlist integrity).
   - `CE-3` (optional): Capture one bounded `compaction` / `large_tool_response` live event if desired.
   - `SA-2` (optional): Run one paced sub-agent smoke check on a higher-RPM provider tier.

---

## 6. Repository State Confirmed

- No application code, configuration, tests, or frozen evidence files (`final_capability_matrix.md`, `reproducibility_report.md`, `evidence_manifest.sha256`) were modified during Phase 7.
- All pre-existing working-tree modifications and untracked files remain intact.
- Zero commits, pushes, deployments, or secrets exposed.
