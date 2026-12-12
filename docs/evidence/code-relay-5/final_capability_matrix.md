# AEGIS — Code Relay 5.0 Final TrueForge Capability Matrix (Evidence Freeze)

**Freeze Date:** `2026-12-12`  
**Branch:** `main` (existing worktree changes preserved untouched; no commits, pushes, or deployments)  
**Target Runtime:** TrueForge **`v0.188.0`** (standalone)  
**Verified Phase 4 Session:** **`01m9mngxnc8z239vsgya7bn63j`** / Turn **`01m9mngxnjjzy335sr90p8jeqt`** (`google-gemini/gemini-3-6-flash`)  
**Overall Technical Evidence:** **`4 / 6` capabilities demonstrated** (`2` not demonstrated)  
**Important Notice:** This document freezes technical evidence only and does **not** claim official acceptance by competition judges. All remediation actions are **simulated** against synthetic telemetry and state models.

---

## Summary Classification

| # | TrueForge Capability | Technical Evidence Status | Execution Basis | Primary Session ID(s) |
|---|---|---|---|---|
| **01** | **Tool Approval** *(Compulsory)* | **DEMONSTRATED** | Live (`v0.188.0` Phase 4 + `v0.187.0` Phase 2.1) | `01m9mngxnc8z239vsgya7bn63j`, `01m8yhgv1q14eeevkrdwkpbqg6` |
| **02** | **Sub-Agents** *(Dynamic)* | **DEMONSTRATED** | Historical (`v0.188.0`, `2026-12-04`) | `01m913sanjtwef29x422qc0qba`, `01m9120y4ckrk17prdv0a10spf` |
| **03** | **Memory** *(Native TrueForge)* | **NOT DEMONSTRATED** | Disabled (`0` rows in `memory_provider` / `memory_ingest_cursor`) | — |
| **04** | **Context Engineering** *(Deferred Tools)* | **DEMONSTRATED** | Live (`v0.188.0` Phase 4, `2026-12-12`) + Historical (`2026-12-04`) | `01m9mngxnc8z239vsgya7bn63j`, `01m913sanjtwef29x422qc0qba` |
| **05** | **MCP Tools & Skills** | **DEMONSTRATED** *(with native-skill caveat)* | Live (`v0.188.0` Phase 4) + Phase 9 | `01m9mngxnc8z239vsgya7bn63j`, `01m826z9yswfdrm5zzq3wrgef6.json` |
| **06** | **Sandboxed Code Execution** | **NOT DEMONSTRATED** | Disabled (`sandbox.enabled: false`, Windows `win32` unsupported) | — |

- **Demonstrated:** **4** (`01`, `02`, `04`, `05`)
- **Not Demonstrated:** **2** (`03`, `06`)
- **Overall Technical Evidence:** **`4 / 6`**

---

## 1. Capability #01 — Tool Approval *(Compulsory)*

- **Implemented:** `incident-actions.require_approval_for_tools: ["apply_fix"]` in `config/trueforge/agent_manifest.json`; Gateway HMAC-SHA256 single-use approval tokens; Bearer-authenticated Actions MCP (`:8792`); fail-closed rejection and replay protection.
- **Actually Executed (Phase 4 Live, `v0.188.0`, `01m9mngxnc8z239vsgya7bn63j`):**
  - **Approval Request:** `apply_fix` (`01m9mnja08gqdw3kmvzxkswbbh`) triggered mandatory native pause `tool.approval_required` (`01m9mnjdzytw6p7ma8v712kzzj`, `tool_call_id: call_2610072109692268798`).
  - **Human Rejection:** Explicit `user.tool_approval` `deny` submitted via `POST /api/v1/sessions/{sid}/turns/{tid}/events` (`HTTP 201`, event `01m9mnm2qx8b9hmm0cz76den1f`, reason: `"Explicit human rejection during Code Relay 5.0 Phase 4 verification"`).
  - **Blocked Execution:** TrueForge returned `tool.response` `01m9mnm2r7y7fgje7s34a8tgkg` (`"User denied tool call: Explicit human rejection during Code Relay 5.0 Phase 4 verification"`) and completed cleanly (`turn.done` `01m9mnmbwmqye0tstz3kmhqwav`, `status: "done"`). `applied_fixes.jsonl` remained unchanged (**`161` → `161`**).
- **Historical Approved Path (Phase 2.1, `v0.187.0`, `01m8yhgv1q14eeevkrdwkpbqg6`):**
  - Separate live run demonstrated `tool.approval_required` (`01m8yhjyq4nq42wkxwqfpwgxnz`), Gateway HMAC-authorized simulated execution (`operation_id: 276be11e-b14e-4bfb-bac0-ee529405e37a`), `user.tool_approval` `deny` closeout (`01m8yhn051rag695q0nvqcxsk1`) preventing direct TrueForge replay, and `verify_fix` `recovered` (`01m8yhq2ab1s9ykvvax9rdkn3w`).
- **Caveats:** Approval and rejection are proven across **separate** live sessions (Phase 4 directly verifies pause + explicit rejection; Phase 2.1 verifies pause + HMAC-authorized simulated execution + `verify_fix`). Simulated remediation only.

---

## 2. Capability #02 — Sub-Agents *(Dynamic)*

- **Implemented:** `dynamic_sub_agents.enabled: true` in `config/trueforge/agent_manifest.json` on `incident-orchestrator` (`01m8jwxb5s1fsgd7pbyp11kfbq`).
- **Actually Executed (Historical `v0.188.0`, `2026-12-04`, Session `01m913sanjtwef29x422qc0qba`):**
  - `log-analyst` (`00134ae7-b6ce-4db2-b857-d7f3539e0c12`, `thread.done` `01m913x7rjn7n8yxdp07zsrqmb`) → **`done`** (`NullPointerException`, `23` errors).
  - `metrics-analyst` (`201b4846-ee49-434f-936e-d8cc3c3c1efa`, `thread.done` `01m913z6hrtt8bh0dyp07dxxtg`) → **`done`** (`5xx_rate_pct` peak **`15.8`**).
  - `deploy-analyst` (retry `8cd093b3-7481-4b51-aaa8-82836f7d0305`, `thread.done` `01m914159xahrtaga0k3xr7qcb`) → **`done`** (`DEPLOY-087`; first attempt `01m913zc519v96g1k3a2y8hzak` errored).
  - Parent synthesis after all three completed: `rank_root_causes` (`01m9144nd11c473ajnxayvdya2` → `01m9144r948aga4c6j7vs1ket9`, `0.98`) and `validate_proposal` (`01m9144r97jkr0ww7xfe7jngta` → `01m9144v416xezvv7691xwpwff`, `status: "passed"`).
- **Distinction vs Phase 4:** Sub-agent delegation is **historical (`2026-12-04`)** evidence on `v0.188.0` and was **not** re-run inside Phase 4 (`01m9mngxnc8z239vsgya7bn63j`), which ran direct single-agent calls to stay within Gemini's RPM window.
- **Caveats:** Historical session `01m913sanjtwef29x422qc0qba` stopped before `apply_fix` (Groq `8,000 TPM` `429` + text-only pre-approval summary).

---

## 3. Capability #04 — Context Engineering *(Deferred Tools)*

- **Implemented:** `incident-intel` configured with `preload: false` and `preload_tools: []` per TrueForge `v0.188.0` `agentSpec.js:43-54`.
- **Actually Executed (Phase 4 Live, `v0.188.0`, `2026-12-12`, Session `01m9mngxnc8z239vsgya7bn63j`):**
  - Complete native sequence: **`list_tools` → `get_tool_info` → `call_tool`**
  - **`tool_definitions` Token Count:** Constant at **`1,121` tokens** throughout the entire run (`-277` tokens / `-19.8%` vs December 4's `1,398`).
  - **Step 1 (`list_tools`):** `01m9mnj11jys8rnnwpza5hdfn7` → `01m9mnj2a96ff9j4h693adex84` (returned tool names only for `incident-intel`).
  - **Step 2 (`get_tool_info` ×3):** `01m9mnj2agad0dqzt5807g7948` → lazily loaded 3 schemas:
    - `recall_similar_incidents` (`01m9mnj3yww9tew96rkshpwt3b`)
    - `rank_root_causes` (`01m9mnj3yww9tew96rkshpwt3c`)
    - `validate_proposal` (`01m9mnj3yww9tew96rkshpwt3d`)
  - **Step 3 (`call_tool` ×3 on `incident-intel :8793`):** `01m9mnj3yy31xt5y76wffje6dj` → 3 successful invocations:
    - `recall_similar_incidents` (`01m9mnja04g5am8dsxry49ag73`, `match_found: true`)
    - `rank_root_causes` (`01m9mnja04g5am8dsxry49ag74`, `decision: "proceed_to_remediation"`)
    - `validate_proposal` (`01m9mnja04g5am8dsxry49ag75`, `status: "passed"` on `rollback_deploy / checkout-api / DEPLOY-087`)
  - **Downstream Approval Pause & Rejection:** Paused on `apply_fix` (`01m9mnjdzytw6p7ma8v712kzzj`), explicitly rejected (`01m9mnm2qx8b9hmm0cz76den1f`, `HTTP 201`), blocked (`01m9mnm2r7y7fgje7s34a8tgkg`), **`applied_fixes.jsonl`: `161` → `161`** (zero mutations).
- **Caveats:** `compaction` was not triggered live (`0` events across DB); Deferred Tools is the demonstrated Context Engineering mechanism.

---

## 4. Capability #05 — MCP Tools & Skills

- **Implemented:** Three Bearer-authenticated SSE MCP servers (`incident-evidence :8791`, `incident-actions :8792`, `incident-intel :8793`) plus five `runbooks/SKILL_*.md` runbooks.
- **Actually Executed (Phase 4 Live `01m9mngxnc8z239vsgya7bn63j`):**
  - `mcp.initialize` (`01m9mngxpqaah5ctvb1bvsj510`) connected all three authenticated SSE MCP servers (`production_mode: true`, `encryption_at_rest: true`).
  - `incident-evidence` (`:8791`): `search_logs`, `query_metrics`, `get_deploy_history` succeeded (`01m9mnj11env5japa8x12my6ct/v/w`).
  - `incident-intel` (`:8793`): `recall_similar_incidents`, `rank_root_causes`, `validate_proposal` succeeded (`01m9mnja04g5am8dsxry49ag73/4/5`).
  - `incident-actions` (`:8792`): `apply_fix` gated behind `tool.approval_required` and blocked by explicit rejection.
- **Explicit MCP / Skills Caveat:**
  - Three authenticated MCP servers were demonstrated live.
  - The bad-deployment runbook (`runbooks/SKILL_bad_deploy.md`) was served through `incident-intel` MCP (`get_runbook`, verified in Phase 9 `01m826z9yswfdrm5zzq3wrgef6.json`).
  - **Native TrueForge `skill`-table registration remains unverified / absent** (`0` rows in TrueForge SQLite `skill` table).

---

## 5. Regression Tests & Sanitization

- **Command:** `python -m pytest -q tests/test_trueforge_bridge.py tests/test_intel_mcp.py tests/test_mcp_security.py tests/test_approval_bridge.py tests/test_validation_enforcement.py`
- **Result:** Recorded in Phase 5 final verification output below.
- **Sanitization:** Zero API keys, bearer tokens, private keys, local usernames, or organization IDs are included in this file or companion files in `docs/evidence/code-relay-5/`.
- **Detailed Phase 1–4 Log:** [reproducibility_report.md](reproducibility_report.md)
