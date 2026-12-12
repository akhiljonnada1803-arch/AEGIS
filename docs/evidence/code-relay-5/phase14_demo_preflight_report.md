# AEGIS — Phase 14: Unified TrueForge Demo Preflight Report

**Date:** `2026-12-12`  
**Branch:** `competition/code-relay-5-ready`  
**Mode:** **PREFLIGHT ONLY** — zero Gemini API requests, zero live agent sessions, zero remediation executed, zero source/config changes.

---

## 1. Environment Readiness

| Component | Verified Value | Status |
|---|---|---|
| **TrueForge Runtime** | Cached `@truefoundry/trueforge` **`v0.188.0`** (`dist/cli.js` exists; pinned in `start_all.ps1`) | **READY** |
| **Model** | `google-gemini/gemini-3-6-flash` (`config/trueforge/agent_manifest.json`) | **READY** *(subject to Gemini `5 RPM` free tier)* |
| **MCP Servers (3)** | `incident-evidence` (`:8791`), `incident-actions` (`:8792`), `incident-intel` (`:8793`) | **READY** *(stopped until demo start)* |
| **Auth / Crypto Env Keys** | `EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`, `APPROVAL_SIGNING_SECRET`, `AEGIS_DATA_ENCRYPTION_KEY` | **ALL `SET`** *(values never printed)* |
| **Dynamic Sub-Agents** | `dynamic_sub_agents: {"enabled": true}` | **READY** |
| **Deferred Tools** | `incident-intel: preload: false, preload_tools: []` | **READY** |
| **Approval Gate** | `incident-actions.require_approval_for_tools: ["apply_fix"]` | **READY** |
| **Native Memory / Sandbox** | `memory.enabled: false` (Zep required), `sandbox.enabled: false` (Windows `win32` unsupported) | **DISCLOSED** |
| **Live Daemons Right Now** | `8790–8793` stopped cleanly after Phase 4 | **OK** |

---

## 2. Selected Demonstration Scenario: `bad_deploy` (`IR-003`)

Directory: `data/incidents/bad_deploy/` — **complete, deterministic, synthetic**:
- `alert.json` (`442` bytes) — P1 `5xx_rate_pct` spike (`15.2%` vs `2.0%` threshold) on `checkout-api`
- `app.log` (`14,693` bytes) — `23` `NullPointerException` errors
- `metrics.csv` (`3,394` bytes) — `5xx_rate_pct` peak `15.8%`, `latency_p99_ms` peak `2450`
- `deploys.json` (`1,452` bytes) — suspect deployment `DEPLOY-087`
- `outcomes.json` (`979` bytes) — post-fix simulated verification (`5xx_rate_pct` → `0.35%` vs `2.0%`)

---

## 3. 12-Step Execution Sequence Audit

| # | Step | Status | Proven In |
|---:|---|---|---|
| 1 | Receive incident (`IR-003`) | **PROVEN** | Phase 4 (`01m9mngxnc8z239vsgya7bn63j`), Dec 4 |
| 2 | Delegate investigation to dynamic sub-agents | **PROVEN (Historical)** | Dec 4 `01m913sanjtwef29x422qc0qba` (`3/3` `done`) |
| 3 | Discover tools via Deferred Tools (`list_tools` → `get_tool_info`) | **PROVEN (Live)** | Phase 4 `01m9mngxnc8z239vsgya7bn63j` (`1,121` tok) |
| 4 | Invoke all 3 Evidence MCP tools | **PROVEN (Live)** | Phase 4 `01m9mngxnc8z239vsgya7bn63j` |
| 5 | Consolidate evidence | **PROVEN (Live)** | Phase 4 & Dec 4 |
| 6 | Rank likely root causes (`rank_root_causes`) | **PROVEN (Live)** | Phase 4 (`01m9mnja04g5am8dsxry49ag74`) |
| 7 | Validate proposed remediation (`validate_proposal`) | **PROVEN (Live)** | Phase 4 (`01m9mnja04g5am8dsxry49ag75`, `passed`) |
| 8 | Pause at `apply_fix` approval (`tool.approval_required`) | **PROVEN (Live)** | Phase 4 (`01m9mnjdzytw6p7ma8v712kzzj`) |
| 9 | Receive explicit human decision (approve or reject) | **PROVEN (Reject Live)** | Phase 4 `deny` (`01m9mnm2qx8b9hmm0cz76den1f`); approve path in Phase 2.1 |
| 10 | Execute simulated remediation (HMAC + single-use) | **PROVEN (Historical `v0.187.0`)** | Phase 2.1 (`01m8yhgv1q14eeevkrdwkpbqg6`, `276be11e...`) |
| 11 | Run verification (`verify_fix`) | **PROVEN (Historical `v0.187.0`)** | Phase 2.1 (`01m8yhq2ab1s9ykvvax9rdkn3w`, `0.35%`) |
| 12 | Produce auditable execution record | **PROVEN** | TrueForge `db.sqlite` + `applied_fixes.jsonl` + `docs/evidence/code-relay-5/` |

---

## 4. Safety & Reliability Checks

- **100% synthetic & simulated:** No cloud/production infrastructure is reachable or mutated; `apply_fix` writes only to local synthetic state (`applied_fixes.jsonl`, `applied_fixes.state.json`).
- **Fail-closed approval:** `incident-actions` strips TrueForge's access to `APPROVAL_SIGNING_SECRET`, requires constant-time Bearer auth, mandatory strict-mode `action_payload_hash` (Wave 1 `TA-1`), `30s` future `issued_at` skew check (`TA-2`), and atomic SQLite WAL single-use replay protection.
- **Primary reliability risks:**
  1. **Gemini free-tier `5 RPM` ceiling:** Parallel fan-out of 3 dynamic sub-agents + Deferred Tools + synthesis triggers **`HTTP 429`** inside `< 50s` (demonstrated on Dec 4 `01m9120y4ckrk17prdv0a10spf`).
  2. **Occasional upstream 60s `Headers Timeout Error`:** Seen on `gemini-3-7-flash` in Phase 4a (`01m9mneemqw0krt6n789v2hdte`).
  3. **Approval timeout:** Unanswered pauses fail closed via Gateway TTL (`user.tool_approval` `deny`).

---

## 5. Feasibility Verdict & Recommended Procedure

**Is one uninterrupted 12-step session feasible right now?**
- **On free-tier `5 RPM` Gemini:** **LOW reliability** (high risk of `HTTP 429` mid-run if 3 dynamic sub-agents spawn inside the same minute window).
- **On a higher-RPM Gemini tier (or sequential pacing via `TrueForgeAdapter` 429 backoff):** **Feasible.**

**Recommended Execution Procedure (When Ready):**
1. Start MCP servers (`8791–8793`) and TrueForge **`v0.188.0`** (`localhost:8790`) via `start_all.ps1` (or daemonized `dist/cli.js`).
2. Sync `config/trueforge/agent_manifest.json` (`google-gemini/gemini-3-6-flash`, `incident-intel: preload: false, preload_tools: []`) to existing `incident-orchestrator` (`01m8jwxb5s1fsgd7pbyp11kfbq`).
3. Trigger `IR-003` (`bad_deploy`) via Gateway (`AEGIS_EXECUTION_MODE=trueforge`), allowing bounded `429` pacing between turns.
4. Capture explicit human approval (or rejection) through the Gateway UI.
5. Keep the hosted **Python reference pipeline** ready as the zero-`429` live fallback during the 3-minute pitch, and clearly disclose historical vs. live evidence boundaries.
