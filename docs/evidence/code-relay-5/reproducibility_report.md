# AEGIS — Code Relay 5.0 Deferred Tools Reproducibility Report

**Date:** `2026-12-12T08:11Z`–`08:13Z`  
**Branch:** `main` (existing worktree changes preserved untouched; no commits, pushes, or deployments)  
**Target Capability:** `#04 Context Engineering` (Deferred Tools)  
**Final Verdict:** **`PARTIAL`** — Configuration restored and verified on live TrueForge `v0.188.0` (`tool_definitions` dropped `1,398` → `1,121` tokens), but execution did not complete the full `list_tools` → `get_tool_info` → `call_tool` → `apply_fix` sequence due to `gpt-oss-120b` mis-wrapping `list_tools` inside `call_tool` and Groq `8,000 TPM` `HTTP 429` rate limits.

---

## 1. Runtime & Environment Verified

| Component | Verified Value |
|---|---|
| **TrueForge Runtime** | **`v0.188.0`** (standalone, launched from cached `dist/cli.js` on `http://localhost:8790`) |
| **Pinned `Dockerfile.trueforge` (`HEAD`)** | `TRUEFORGE_VERSION=0.188.0` (exact match) |
| **Workspace SDK** | `@truefoundry/trueforge-sdk` `v0.185.0` |
| **Other Local npx Cache** | `v0.185.1` (not used) |
| **Existing Agent Updated (No Duplicate Created)** | `incident-orchestrator` (`id: 01m8jwxb5s1fsgd7pbyp11kfbq`, `model: alibaba/gpt-oss-120b`) |
| **MCP Servers (Authenticated SSE)** | `incident-evidence :8791`, `incident-actions :8792`, `incident-intel :8793` (all `auth_status: authenticated`, `production_mode: true`, `encryption_at_rest: true`) |
| **Dynamic Sub-Agents** | `dynamic_sub_agents.enabled: true` (preserved) |
| **Approval Gate** | `incident-actions.require_approval_for_tools: ["apply_fix"]` (preserved) |

---

## 2. Minimal Configuration Change Applied

Per TrueForge `v0.188.0` `agentSpec.js:43-54` (*"A non-empty `preload_tools` list implies `preload: false`"*), both fields were updated on `incident-intel` only:

- **`config/trueforge/agent_manifest.json`** (and synced via `PUT /api/v1/agents/01m8jwxb5s1fsgd7pbyp11kfbq`):
  - `incident-intel`: `preload: true` → **`preload: false`**
  - `incident-intel`: `preload_tools: [...]` → **`preload_tools: []`**
- `incident-evidence`, `incident-actions`, `dynamic_sub_agents`, `model`, `instructions`, and `require_approval_for_tools: ["apply_fix"]` were left intact.

---

## 3. Live Experiment Results

- **Session ID:** `01m9mmxgpa0ngvnkwdb9a10gty`
- **Synthetic Incident ID:** `IR-003-CR5-DEFERRED-03` (agent fell back to scenario template `IR-003` after `IR-003-CR5-DEFERRED-03` returned `Incident not found`)
- **Turns Executed:**
  - `01m9mmxgpjkh0ebgatr3pcaej0` — `error` (`11` events, Groq `429` TPM `8,000`)
  - `01m9mmyg67rv6afmwj0qg3hy6s` — `error` (`5` events, Groq `429` TPM `8,000`)
  - `01m9mmzak2rbfzbt2ny9tj6nwm` — `error` (`5` events, Groq `429` TPM `8,000`)
  - `01m9mn03bsqmz47k5mbbs68mph` — `error` (`5` events, Groq `429` TPM `8,000`)
- **`applied_fixes.jsonl` Line Count:** `161` → **`161`** (zero mutations)
- **Explicit Rejection Test:** **Not reached** (`apply_fix` was never called because all 4 turns hit Groq `429` TPM limits)

### Key Event Sequence & Token Counts

| Timestamp (UTC) | Event ID | Type | `tool_definitions` Tokens | `input_tokens` | Observed Action |
|---|---|---|---:|---:|---|
| `08:11:39.157Z` | `01m9mmxgrnpkppwg8fzf1bg4vk` | `mcp.initialize` | — | — | Connected all 3 SSE MCP servers |
| `08:11:40.407Z` | `01m9mmxgrrcbpagb5hgqncfpd4` | `model.message` | **`1,121`** | `2,422` | `call_tool(incident-evidence:search_logs, IR-003-CR5-DEFERRED-03)` |
| `08:11:42.520Z` | `01m9mmxjqvf7ckzfg9bjad4d3k` | `model.message` | **`1,121`** | `2,617` | `call_tool(incident-evidence:search_logs, IR-003)` → `23` `NullPointerException`s |
| `08:11:47.817Z` | `01m9mmxm256adhbghz4m0t764t` | `model.message` | **`1,121`** | `2,754` | Model wrapped `list_tools` inside `call_tool(incident-intel, list_tools)` → rejected by MCP |
| `08:12:12.717Z` | `01m9mmyg7hc7kn3nvay99f0t8n` | `model.message` | **`1,121`** | `2,858` | Model wrapped `list_tools` inside `call_tool(deferred-tools, list_tools)` → server not found |
| `08:12:39.821Z` | `01m9mmzam4n88jk64cc3snevpr` | `model.message` | **`1,121`** | `2,960` | `call_tool(incident-evidence:get_deploy_history, IR-003)` → `DEPLOY-087` |
| `08:13:05.847Z` | `01m9mn03nkdzfcaf0vxt1ahjkj` | `model.message` | **`1,121`** | `3,350` | Model repeated `call_tool(incident-intel, list_tools)` → rejected; turn hit Groq `429` |

*(No API keys, tokens, credentials, local usernames, or Groq organization IDs are included in this report.)*

---

## 4. Comparison With December 4 `v0.188.0` Evidence

| Metric | Dec 4 `01m913sanjtwef29x422qc0qba` (`v0.188.0`) | Dec 12 `01m9mmxgpa0ngvnkwdb9a10gty` (`v0.188.0`) |
|---|---|---|
| **`tool_definitions` Tokens** | `1,398` (constant) | **`1,121`** (constant, `-277` tokens / `-19.8%`) |
| **`list_tools` → `get_tool_info`** | **Succeeded** (top-level system tool) | **Failed** (`gpt-oss-120b` wrapped `list_tools` inside `call_tool`) |
| **Deferred `call_tool` on `incident-intel`** | **Succeeded** (`recall_similar_incidents`, `rank_root_causes`, `validate_proposal`) | **Not reached** (blocked by `429` + tool-wrapping error) |
| **Approval Pause / Explicit Reject** | Not reached (stopped before `apply_fix`) | Not reached (stopped on `429`) |
| **Ledger Mutations** | `0` | `0` (`161` → `161`) |

---

## 5. Regression Tests Executed

Command:
```text
python -m pytest -q tests/test_trueforge_bridge.py tests/test_intel_mcp.py tests/test_mcp_security.py tests/test_approval_bridge.py tests/test_validation_enforcement.py
```
Result: **`55 passed, 2 subtests passed in 13.06s` (`exit 0`)**.

---

## 6. Final Verdict

- **Context Engineering (Deferred Tools) Current-Runtime Reproducibility:** **`PARTIAL`**
  - Configuration restored (`incident-intel: preload: false`, `preload_tools: []`) on both repo manifest and live `v0.188.0` agent.
  - Measurable token reduction verified (`tool_definitions`: `1,398` → `1,121`).
  - Full live lazy-loading cycle and explicit `apply_fix` rejection were **not** completed on this run because of `gpt-oss-120b` mis-wrapping `list_tools` inside `call_tool` and Groq's `8,000 TPM` `on_demand` rate limit.
- **Recommended Next Fix (Not Applied):** Use a higher-TPM model/tier (`>= 30,000 TPM`) for live demos and omit `call_tool` hints from test prompts so the model calls TrueForge's top-level `list_tools` / `get_tool_info` directly as it did on December 4.


---

## Phase 2 — Natural-Language Deferred Tools Investigation (`2026-12-12T08:15Z`)

**Session ID:** `01m9mn4t0z3f8v9ym9psw5thmm`  
**Runtime:** TrueForge `v0.188.0` (`http://localhost:8790`) + authenticated MCP servers (`8791–8793`)  
**Live Agent Reused:** `incident-orchestrator` (`01m8jwxb5s1fsgd7pbyp11kfbq`, `incident-intel: preload: false, preload_tools: []`)  
**Prompt Change:** Removed all mention of `call_tool` and passed exact `incident_id: "IR-003"` (natural-language instruction only).  
**Max Turns:** 2 (1 bounded TPM cooldown of `9.3s`; no blind retry loop).  
**Phase 2 Verdict:** **`PARTIAL`**

### 1. Root Cause Confirmed from `DeferredTool.js` (`v0.188.0`)

In `@truefoundry/trueforge-core/dist/core/runtime/DeferredTool.js:47-101`:
- `DEFERRED_TOOLS_SERVER_ID = "deferred-tools"`
- TrueForge exposes four **top-level** system tools:
  - `list_tools({ mcp_server: string })`
  - `get_tool_info({ mcp_server: string, tool_name: string })`
  - `get_tool_output_schema({ mcp_server: string, tool_name: string })`
  - `call_tool({ mcp_server: string, tool_name: string, input: Record<string, unknown> })`
- Once `gpt-oss-120b` began calling `call_tool` for `incident-evidence`, it repeatedly mis-routed `list_tools` through `call_tool(mcp_server="incident-intel", tool_name="list_tools")` even **without** `call_tool` appearing in the user prompt.

### 2. Phase 2 Event Breakdown (Native TrueForge vs MCP vs Model)

| Timestamp (UTC) | Event ID | Source Layer | Type | `tool_definitions` | `input_tokens` | Observed Behavior |
|---|---|---|---|---:|---:|---|
| `08:15:38.125Z` | `01m9mn4t4d5vw6m09e2h56x2bn` | **Native TrueForge** | `mcp.initialize` | — | — | Connected `incident-evidence`, `incident-actions`, `incident-intel` |
| `08:15:39.176Z` | `01m9mn4t4g46299ybgept7x9rg` | **Model → TrueForge → MCP** | `model.message` / `call_tool` | **`1,121`** | `2,318` | `incident-evidence:search_logs(IR-003)` → `23` `NullPointerException`s (`01m9mn4v5szcr855dvj3nxwh8c`) |
| `08:15:40.009Z` | `01m9mn4v5vdnjz0v3er45af714` | **Model → TrueForge → MCP** | `model.message` / `call_tool` | **`1,121`** | `2,449` | `incident-evidence:query_metrics(IR-003)` → `5xx_rate_pct` peak **`15.8`** (`01m9mn4vzmeba97c4d088px0pt`) |
| `08:15:40.813Z` | `01m9mn4vzpv6a0g02n0d7ymjg8` | **Model → TrueForge → MCP** | `model.message` / `call_tool` | **`1,121`** | `2,615` | `incident-evidence:get_deploy_history(IR-003)` → **`DEPLOY-087`** (`01m9mn4wrstzmf9hm5tdn7d52v`) |
| `08:15:44.147Z` | `01m9mn500ksqr6nk935ddmv77z` | **Provider Error** | `turn.done` (`error`) | — | — | Groq `8,000 TPM` `HTTP 429` (`Used 5043, Requested 3524`) |
| `08:15:55.942Z` | `01m9mn5ahpn2wrxks04py8g9jy` | **Model → TrueForge (rejected)** | `model.message` / `call_tool` | **`1,121`** | `3,004` | Mis-routed `call_tool(incident-intel, list_tools)` → MCP rejected (`01m9mn5bhb6wckrqayfbbmyjm0`) |
| `08:15:59.105Z` | `01m9mn5em1kkz86xgxkm5efy04` | **Provider Error** | `turn.done` (`error`) | — | — | Groq `8,000 TPM` `HTTP 429` (`Used 6153, Requested 3435`) |

- **Approval Pause / Rejection:** Not reached (`apply_fix` was never invoked).
- **`applied_fixes.jsonl`:** `161` → **`161`** (zero mutations).
- **Phase 2 Summary SHA-256:** `C33C664A30CD40A3B484369D2B5C0B146F899BA8E37BD32C5BCE30287AC4A081`

### 3. Phase 2 Conclusion

- **Deferred-schema omission is genuinely active** (`tool_definitions` fixed at **`1,121` tokens**, `-19.8%` vs Dec 4's `1,398`), and all 3 Evidence MCP calls completed cleanly inside Turn 1.
- **Full native `list_tools` → `get_tool_info` → `call_tool` cycle did NOT complete on `alibaba/gpt-oss-120b` (`8,000 TPM` Groq tier)** because:
  1. `gpt-oss-120b` mis-routed `list_tools` inside `call_tool` even without `call_tool` in the prompt (unlike Dec 4's successful native `list_tools` / `get_tool_info` calls).
  2. Groq's `8,000 TPM` window truncated both turns before deferred `incident-intel` discovery could recover.
- **Verdict for Phase 2:** **`PARTIAL`** (do not mark `VERIFIED` for today's run; December 4 `01m913sanjtwef29x422qc0qba` remains the complete historical `v0.188.0` Deferred Tools reference).


---

## Phase 3 — TrueForge Model Compatibility Investigation (`2026-12-12T08:19Z`)

**Phase 3 Verdict:** **`VERIFIED`** *(Root cause isolated and native `list_tools` verified live on two already-configured Gemini models in disposable sessions without modifying `incident-orchestrator`.)*

### 1. Root Cause (Proven Against `DeferredTool.js`)

In TrueForge `v0.188.0` (`@truefoundry/trueforge-core/dist/core/runtime/DeferredTool.js:47-325`):
- `list_tools`, `get_tool_info`, `get_tool_output_schema`, and `call_tool` are registered cleanly on the internal `LocalToolMCP` server `deferred-tools`.
- `call_tool` resolves **only** remote MCP servers in `this.serverMap` (`incident-evidence`, `incident-intel`, `incident-actions`), never `deferred-tools`.
- **TrueForge's deferred-tool registration is working properly.** The Phase 1/2 failure was caused by **model-level tool routing on the Groq-hosted `alibaba` provider** (`gpt-oss-120b` wrapped `list_tools` inside `call_tool`; `qwen3-8-27b` hallucinated `call_search_tool`).

### 2. Already-Configured Model Comparison (No Secrets Exposed)

| Provider / Model | Context / Tier Notes | Native `list_tools` Result | Disposable Session / Turn | Status |
|---|---|---|---|---|
| `alibaba/gpt-oss-120b` *(Groq)* | `131,072` ctx; `8,000 TPM` / `200,000 TPD` `on_demand` | Mis-routed `list_tools` inside `call_tool` + hit `429` TPM | Phase 1 `01m9mmxgpa0ngvnkwdb9a10gty`, Phase 2 `01m9mn4t0z3f8v9ym9psw5thmm` | **FAIL** |
| `alibaba/qwen3-8-27b` *(Groq)* | `131,072` ctx; `8,000 TPM` `on_demand` | Hallucinated nonexistent tool `'call_search_tool'` | `01m9mnanr468c5g1nz2j7ntkm3` / `01m9mnans428tkkn68k3zbcjbg` | **FAIL** |
| **`google-gemini/gemini-3-6-flash`** | Higher ctx; free tier `5 RPM` noted Dec 4 | **Exact native call:** `list_tools({"mcp_server":"incident-intel"})` → returned all 6 tool names | **`01m9mnaqt1wgx5rfbhav9jbhtr`** / `01m9mnaqt7wx2yy9esw0fdbrtd` | **`PASS` (`done`)** |
| **`google-gemini/gemini-3-7-flash`** | Higher ctx; Gemini flash tier | **Exact native call:** `list_tools({"mcp_server":"incident-intel"})` → returned all 6 tool names | **`01m9mnavsechzeg8tskjw3bct6`** / `01m9mnavsk7wkqy5py5h6g12d9` | **`PASS` (`done`)** |

*(Untested configured models: `google-gemini/gemini-3-1-pro-preview` previously returned quota limit `0`; `google-gemini/gemini-3-8-flash` was not probed in this minimal check.)*

### 3. Production Agent & Safety State

- `incident-orchestrator` (`01m8jwxb5s1fsgd7pbyp11kfbq`) was **not modified** during Phase 3.
- `applied_fixes.jsonl` was **not touched**.
- Zero API keys, tokens, credentials, or org IDs were exposed.

### 4. Recommended Next Action (Not Applied Yet)

- Switch the Deferred Tools test (or, when explicitly authorized, `incident-orchestrator`) from `alibaba/gpt-oss-120b` to **`google-gemini/gemini-3-7-flash`** (or **`google-gemini/gemini-3-6-flash`**) with **sequential** calls paced inside Gemini's RPM window so `list_tools` → `get_tool_info` → `call_tool` → `apply_fix` approval pause/reject completes cleanly without `429`.


---

## Phase 4 — Complete Deferred Tools & Explicit Approval Rejection (`2026-12-12T08:22Z`–`08:24Z`)

**Phase 4 Verdict:** **`VERIFIED`**  
**TrueForge Runtime:** `v0.188.0` (standalone, `http://localhost:8790`)  
**Disposable Session / Turn:** **`01m9mngxnc8z239vsgya7bn63j`** / **`01m9mngxnjjzy335sr90p8jeqt`**  
**Model / Provider:** **`google-gemini/gemini-3-6-flash`** *(Note: initial attempt on `google-gemini/gemini-3-7-flash` session `01m9mneemqw0krt6n789v2hdte` hit a transient 60s `Headers Timeout Error` before executing any tool call; retried once on Phase 3-verified `google-gemini/gemini-3-6-flash`.)*  
**Persisted Agent:** `incident-orchestrator` (`01m8jwxb5s1fsgd7pbyp11kfbq`) preserved untouched.  
**MCP Config:** `incident-intel: preload: false, preload_tools: []`; all 3 authenticated MCP servers (`8791–8793`) active with `production_mode: true`, `encryption_at_rest: true`.

### 1. Complete Live Event Trace (Native TrueForge vs Remote MCP)

| Timestamp (UTC) | Event ID | Layer | Event / Call | `tool_definitions` | `input_tokens` | Observed Result |
|---|---|---|---|---:|---:|---|
| `08:22:15.000Z` | `01m9mngxpqaah5ctvb1bvsj510` | **Native TrueForge** | `mcp.initialize` | — | — | Connected `incident-evidence`, `incident-intel`, `incident-actions` |
| `08:22:51.155Z` | `01m9mngxprtmka1jsjnzdz74ev` | **Remote MCP (`:8791`)** | `search_logs`, `query_metrics`, `get_deploy_history` (`IR-003`) | **`1,121`** | `2,886` | All 3 Evidence MCP responses succeeded (`01m9mnj11env5japa8x12my6ct/v/w`) |
| `08:22:52.458Z` | `01m9mnj11jys8rnnwpza5hdfn7` | **Native System (`deferred-tools`)** | `list_tools({"mcp_server":"incident-intel"})` | **`1,121`** | `4,037` | Returned **names only** (`01m9mnj2a96ff9j4h693adex84`): `recall_similar_incidents, record_incident_resolution, validate_proposal, rank_root_causes, get_runbook, verify_fix` |
| `08:22:54.170Z` | `01m9mnj2agad0dqzt5807g7948` | **Native System (`deferred-tools`)** | `get_tool_info` ×3 (`recall_similar_incidents`, `rank_root_causes`, `validate_proposal`) | **`1,121`** | `4,132` | Returned full `description` + `inputSchema` JSON lazily (`01m9mnj3yww9tew96rkshpwt3b/c/d`) |
| `08:23:00.157Z` | `01m9mnj3yy31xt5y76wffje6dj` | **Native System → Remote MCP (`:8793`)** | `call_tool` ×3 (`recall_similar_incidents`, `rank_root_causes`, `validate_proposal`) | **`1,121`** | `5,111` | `match_found: true` (`01m9mnja04g5am8dsxry49ag73`), `decision: "proceed_to_remediation"` (`01m9mnja04g5am8dsxry49ag74`), `status: "passed"` on `rollback_deploy / checkout-api / DEPLOY-087` (`01m9mnja04g5am8dsxry49ag75`) |
| `08:23:04.445Z` | `01m9mnja08gqdw3kmvzxkswbbh` | **Model → Approval Gate** | `apply_fix` (`DEPLOY-087`) | **`1,121`** | `6,487` | Blocked by mandatory approval gate |
| `08:23:04.446Z` | `01m9mnjdzytw6p7ma8v712kzzj` | **Native TrueForge** | `tool.approval_required` (`call_2610072109692268798`) | — | — | Turn entered `paused` state |
| `08:23:58.461Z` | `01m9mnm2qx8b9hmm0cz76den1f` | **Human Operator (`HTTP 201`)** | `user.tool_approval` (`status: "deny"`) | — | — | `"Explicit human rejection during Code Relay 5.0 Phase 4 verification"` |
| `08:23:58.471Z` | `01m9mnm2r7y7fgje7s34a8tgkg` | **Native TrueForge** | `tool.response` (blocked) | — | — | `"User denied tool call: Explicit human rejection during Code Relay 5.0 Phase 4 verification"` |
| `08:24:07.828Z` | `01m9mnmbwmqye0tstz3kmhqwav` | **Native TrueForge** | `turn.done` (`status: "done"`) | — | — | Clean completion with zero remediation executed |

### 2. Integrity & Safety Verification

- **`applied_fixes.jsonl`:** **`161` → `161`** (zero mutations; explicit human rejection blocked `apply_fix`).
- **`tool_definitions` Token Count:** Fixed at **`1,121` tokens** throughout the entire run (`-277` tokens / `-19.8%` vs Dec 4's `1,398`).
- **Sanitized Phase 4 Trace SHA-256:** `3877A9A17B340A4B2CB754DA9BE537562D0EFFF37966E7DF95C1C69F421FEC52`.
- **Zero secrets, API keys, tokens, usernames, or org IDs exposed.**

### 3. Regression Tests & Cleanup

Command:
```text
python -m pytest -q tests/test_trueforge_bridge.py tests/test_intel_mcp.py tests/test_mcp_security.py tests/test_approval_bridge.py tests/test_validation_enforcement.py
```
Result: **`55 passed, 2 subtests passed in 12.72s` (`exit 0`)**.  
All temporary daemons (`TrueForge v0.188.0` and MCP servers `8791–8793`) were cleanly stopped.

### 4. Final Phase 4 Verdict

**`VERIFIED`** — Complete, live, current-runtime (`TrueForge v0.188.0`) proof of:
- **#04 Context Engineering (Deferred Tools):** native `list_tools` → `get_tool_info` ×3 → `call_tool` ×3 with `tool_definitions` constant at `1,121` tokens.
- **#01 Tool Approval (Explicit Human Rejection):** live `tool.approval_required` pause → explicit `user.tool_approval` `deny` → execution blocked (`applied_fixes.jsonl` unchanged `161` → `161`).
- **#05 MCP Tools:** all 3 authenticated SSE MCP servers initialized and invoked cleanly.


---

## Phase 6 — Native TrueForge Memory Investigation (`2026-12-12`)

**Phase 6 Verdict:** **`BLOCKED`** *(Target 5/6 **not** achieved; frozen technical evidence remains **`4 / 6`** in `final_capability_matrix.md`, which was not modified.)*

### 1. TrueForge `v0.188.0` Native Memory Support Verified

Inspected directly in `@truefoundry/trueforge` **`v0.188.0`** (`dist/main.js:412-420`, `1132-1196`, and `ZepMemoryProviderAuth.js`):
- **Supported native memory providers:** **Only `"zep"`** (`parseTrueFoundryMemoryProvider()` throws `Environment variable TRUEFOUNDRY_MEMORY_PROVIDER must be "zep", got ...` for any other value).
- **Local native provider supported?** **No.** There is no built-in local SQLite/in-process native memory recall engine in `v0.188.0`.
- **Required configuration:**
  - `TRUEFOUNDRY_MEMORY_ENABLED=true`
  - `TRUEFOUNDRY_MEMORY_PROVIDER=zep`
  - `TRUEFOUNDRY_MEMORY_API_KEY` (valid Zep API key)
- **Ingestion / retrieval:** Uses `memory_ingest_cursor` (`memory-ingest` controller loop) and `ScopedMemory` / `MemoryCapability` backed by external Zep.

### 2. Current Provider & Environment Availability (No Secrets Printed)

| Check | Status |
|---|---|
| `TRUEFOUNDRY_MEMORY_ENABLED` | `UNSET` |
| `TRUEFOUNDRY_MEMORY_PROVIDER` | `UNSET` |
| `TRUEFOUNDRY_MEMORY_API_KEY` | `UNSET` |
| `ZEP_API_KEY` | `UNSET` |
| `MEM0_API_KEY` / `MEMORY_API_KEY` | `UNSET` |
| TrueForge SQLite `memory_provider` | **`0` rows** |
| TrueForge SQLite `memory_ingest_cursor` | **`0` rows** |
| `config/trueforge/agent_manifest.json` (`memory.enabled`) | `false` |

### 3. Blocker & Scope Separation

- **Exact Blocker:** No external **Zep** provider or `TRUEFOUNDRY_MEMORY_API_KEY` is configured in `.env` or TrueForge's `memory_provider` table. Per restrictions, no external account was created, no credits were purchased, and no secrets were requested in chat.
- **Not Counted as Native Memory:** Python `MemoryStore` and `incident-intel` MCP recall (`recall_similar_incidents`) are **explicitly excluded** from capability `#03 Native Memory`.
- **Frozen Evidence Untouched:** `docs/evidence/code-relay-5/final_capability_matrix.md` remains frozen at **`4 / 6`**.
- **Cross-session memory test:** **Not executed** due to missing Zep provider credentials.
