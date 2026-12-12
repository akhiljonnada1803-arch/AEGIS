# AEGIS — Phase 13: Competition Evidence & Claims Audit

**Date:** `2026-12-12`  
**Branch:** `competition/code-relay-5-ready` (`HEAD 40a2064`)  
**Mode:** **READ-ONLY** — zero source, config, test, or existing evidence files modified; zero Gemini API quota consumed; no staging, commits, pushes, or deployments.  
**Final Verdict:** **`READY AFTER EVIDENCE IMPROVEMENTS`** *(Evidence integrity is spotless — `7/7` manifest checksums OK, `402/402` Python + `25/25` frontend tests previously green — but `README.md:68` has stale model/capability claims, no single uninterrupted session unites all 4 TrueForge capabilities, and the evidence folder would benefit from a concise judge index.)*

---

## 1. Executive Summary

- **Evidence Manifest (`evidence_manifest.sha256`):** **`7 / 7 OK, 0 MISMATCH`**.
- **Demonstrated TrueForge Capabilities:** **`4 / 6`** (`#01 Tool Approval`, `#02 Sub-Agents` *(historical)*, `#04 Context Engineering — Deferred Tools`, `#05 MCP Tools & Skills` *(MCP-served runbook; native `skill` table `0` rows)*).
- **Not Demonstrated:** **`2 / 6`** (`#03 Native Memory` — Zep required; `#06 Sandboxed Code Execution` — Windows `win32` unsupported).
- **One Continuous End-to-End 4-Capability Session?** **No.** All traces are kept cleanly separated below and are **not** combined into a fictitious run.

---

## 2. Evidence Inventory (`docs/evidence/code-relay-5/`, 15 Prior Files)

| Filename | Purpose | Date / Version | Classification | Supports | Reproducible |
|---|---|---|---|---|---|
| `final_capability_matrix.md` | Frozen 4/6 technical evidence summary | `2026-12-12` / `v0.188.0` | **Canonical** | `#01, #02, #04, #05` | Yes (references exact IDs) |
| `reproducibility_report.md` | Phases 1–4 + Phase 6 live/investigation logs | `2026-12-12` / `v0.188.0` | **Canonical** | `#01, #03 (blocked), #04, #05` | Partial (Gemini `5 RPM` / `429`) |
| `evidence_manifest.sha256` | SHA-256 digests for the 7 core evidence files | `2026-12-12` | **Canonical** | Integrity verification | Yes (`7/7 OK`) |
| `four_capability_hardening_audit.md` | P0/P1/P2 audit of the 4 capabilities | `2026-12-12` | **Canonical** | Hardening plan | Yes |
| `wave1_hardening_report.md` | Wave 1 (`CE-1`, `CE-2`, `TA-1`, `TA-2`, `MCP-1`) report | `2026-12-12` | **Canonical** | Security & config lock | Yes (`78 passed` suite) |
| `wave1_full_verification.md` | Phase 8.1 full backend + frontend verification | `2026-12-12` | **Canonical** | Regression baseline | Superseded by Phase 8.2 (`401` → `402`) |
| `wave1_regression_reconciliation.md` | Phase 8.2 `402/402` Python baseline + warning note | `2026-12-12` | **Canonical** | Full backend green | Yes |
| `competition_readiness_audit.md` | Phase 9 repo/repro audit (pre-Phase 10) | `2026-12-12` | **Historical** | Repo hygiene snapshot | Superseded by Phase 11 |
| `phase10_deployment_separation_report.md` | Phase 10 TrueForge deploy retirement record | `2026-12-12` | **Canonical** | Deployment boundary | Yes |
| `phase11_repository_integrity_report.md` | Phase 11 pre-branch diff & defect audit | `2026-12-12` | **Canonical** | Pre-branch review | Yes (defects fixed) |
| `capability_matrix.md` | Pre-Phase-4 initial capability matrix | `2026-12-12` | **Historical / Superseded** | Initial 4/6 snapshot | Superseded by `final_capability_matrix.md` |
| `context_engineering.md` | Dec 4 Deferred Tools summary | `2026-12-12` / `v0.188.0` | **Supplementary** | `#04` (historical Dec 4) | Yes (read-only DB) |
| `subagent_execution.md` | Dec 4 Dynamic Sub-Agents summary | `2026-12-12` / `v0.188.0` | **Supplementary** | `#02` (historical Dec 4) | Yes (read-only DB) |
| `tool_approval.md` | Phase 2.1 + Phase 9 Tool Approval summary | `2026-12-12` / `v0.187.0` | **Supplementary** | `#01` (historical approve path) | Yes (read-only DB) |
| `mcp_integration.md` | 3 SSE MCP servers + runbook summary | `2026-12-12` | **Supplementary** | `#05` | Yes |

*No duplicates deleted; `capability_matrix.md` and `wave1_full_verification.md` are retained as historical trail.*

---

## 3. Six-Capability Verification Matrix (Four-Level Separation)

| # | Capability | (A) Implemented | (B) Automated Tests | (C) Live Execution Trace | (D) One Continuous E2E Session |
|---|---|---|---|---|---|
| **01** | **Tool Approval** *(Compulsory)* | Yes (`state.py`, `approval_store.py`, `approval_bridge.py`) | Yes (`test_approval_bridge.py`, `test_wave1_hardening.py`) | **Yes** — Phase 4 reject (`01m9mngxnc8z239vsgya7bn63j`); Phase 2.1 approve+HMAC (`01m8yhgv1q14eeevkrdwkpbqg6`) | **No** (approve & reject in separate sessions) |
| **02** | **Sub-Agents** *(Dynamic)* | Yes (`dynamic_sub_agents.enabled: true`) | Partial (manifest/adapter) | **Historical** — Dec 4 `01m913sanjtwef29x422qc0qba` (`3/3` `done`) | **No** (stopped before `apply_fix`) |
| **03** | **Memory** *(Native)* | Disabled (`memory.enabled: false`) | None | **No** (Zep required; `0` DB rows) | **No** |
| **04** | **Context Engineering** *(Deferred Tools)* | Yes (`incident-intel: preload: false, preload_tools: []`) | Yes (`test_wave1_hardening.py`, `test_trueforge_reliability_248.py`) | **Yes** — Phase 4 `01m9mngxnc8z239vsgya7bn63j` (`1,121` tokens) | **Partial** (`compaction` = `0` events) |
| **05** | **MCP Tools & Skills** | Yes (3 SSE servers + `SKILL_*.md` via MCP) | Yes (`test_mcp_security.py`, `test_intel_mcp.py`) | **Yes** — Phase 4 (`:8791–:8793`) + Phase 9 (`SKILL_bad_deploy.md`) | **Partial** (native `skill` table `0` rows) |
| **06** | **Sandboxed Code Execution** | Disabled (`sandbox.enabled: false`) | None | **No** (`win32` unsupported) | **No** |

---

## 4. Execution Trace Inventory (Never Combined)

| Trace / Session ID | Date | TrueForge | Model | Tools / Sub-Agents | Approval Decision | Remediation Executed | Verification Completed | Error / Interruption |
|---|---|---|---|---|---|---|---|---|
| `01m8yhgv1q14eeevkrdwkpbqg6` *(Phase 2.1)* | `2026-12-03` | `v0.187.0` | `alibaba/gpt-oss-120b` | `search_logs`, `validate_proposal`, `apply_fix`, `verify_fix` (no sub-agents) | `tool.approval_required` → Gateway HMAC approve + `deny` closeout | **Yes (simulated)** (`276be11e...`) | **Yes** (`0.35` vs `2.0`, `recovered`) | None |
| `01m9120y4ckrk17prdv0a10spf` *(Dec 4 Gemini)* | `2026-12-04` | `v0.188.0` | `gemini-3-6-flash` | `list_tools`, `get_tool_info` ×4, parallel `3` sub-agents | Not reached | No (`0` writes) | No | Gemini `429` (`5 RPM`) |
| `01m913sanjtwef29x422qc0qba` *(Dec 4 Groq)* | `2026-12-04` | `v0.188.0` | `alibaba/gpt-oss-120b` | Deferred `list_tools`/`get_tool_info`/`call_tool`; `3/3` dynamic sub-agents `done`; `rank_root_causes` (`0.98`); `validate_proposal` (`passed`) | Not reached | No (`0` writes) | No | Groq `429` (`8k TPM`), stopped pre-`apply_fix` |
| `01m9mmxgpa0ngvnkwdb9a10gty` *(Phase 1)* | `2026-12-12` | `v0.188.0` | `alibaba/gpt-oss-120b` | `call_tool` mis-routed `list_tools` | Not reached | No (`161`→`161`) | No | Groq `429` + tool-routing error |
| `01m9mn4t0z3f8v9ym9psw5thmm` *(Phase 2)* | `2026-12-12` | `v0.188.0` | `alibaba/gpt-oss-120b` | 3 Evidence MCP calls; `call_tool` mis-routed `list_tools` | Not reached | No (`161`→`161`) | No | Groq `429` + tool-routing error |
| `01m9mneemqw0krt6n789v2hdte` *(Phase 4a)* | `2026-12-12` | `v0.188.0` | `gemini-3-7-flash` | `mcp.initialize` only | Not reached | No (`161`→`161`) | No | 60s `Headers Timeout Error` |
| **`01m9mngxnc8z239vsgya7bn63j`** *(Phase 4b)* | `2026-12-12` | **`v0.188.0`** | **`gemini-3-6-flash`** | 3 Evidence MCP + **`list_tools` → `get_tool_info` ×3 → `call_tool` ×3** (`1,121` tok); no sub-agents | `tool.approval_required` → **explicit `user.tool_approval` `deny`** (`HTTP 201`) | **Blocked** (`161`→`161`) | N/A (rejected) | **None (`status: done`)** |

---

## 5. Test Reproducibility Matrix

| Suite / Check | Executed in Phase 13? | Latest Recorded Verified Result |
|---|---|---|
| Full Python suite (`python -m pytest -q`) | No (read-only phase) | **`402 passed, 2 skipped, 1 warning, 63 subtests passed`** (`exit 0`, Phase 8.2) |
| Wave 1 + Reliability + MCP + Approval + Validation | No (read-only phase) | **`35 passed, 2 subtests passed in 3.77s`** (`exit 0`, Phase 10) / **`4.33s`** (branch prep) |
| Frontend `npx tsc --noEmit` | No (read-only phase) | **`exit 0`** (branch prep) |
| Frontend `npm test` (Vitest) | No (read-only phase) | **`4 passed (4)`, `25 passed (25)`** (`exit 0`, branch prep) |
| Frontend `npm run build` (Vite) | No (read-only phase) | **`exit 0`** (`Topology3D-DKR-SHPL.js` intact, branch prep) |
| `evidence_manifest.sha256` | **Yes (read-only)** | **`7 OK, 0 MISMATCH`** |
| `GatewayOrch-stdio-*` warning | Investigated (unmodified) | Background daemon thread from earlier Gateway test writing to torn-down `TemporaryDirectory` SQLite DB |

---

## 6. Stale or Potentially Misleading Claims Flagged (Not Edited)

1. **`README.md:68` (STALE MODEL & CAPABILITY COUNT):** Still references `google-gemini/gemini-3-1-flash-lite` (now `google-gemini/gemini-3-6-flash`) and says *"Only ... (`Tool Approval Gate` and `MCP Tools`) are demonstrated through TrueForge"* (stale vs Phase 4 Deferred Tools + Dec 4 Sub-Agents).
2. **`README.md:1` (`"Autonomous Incident Response Agent"`):** Consider clarifying *"Human-in-the-Loop"* in the pitch so judges don't view mandatory approval as contradicting "autonomous."
3. **Claims properly disclosed (GOOD):** Simulated remediation (`README.md:6,215`), Windows sandbox unsupported (`README.md:218`), native TrueForge memory disabled (`README.md:68`), empty native `skill` table (`final_capability_matrix.md`), and hosted Python Railway path separated from local TrueForge (`docs/SETUP_TRUEFORGE.md`).

---

## 7. Demo Gaps & Reproducibility Risks

- **Single uninterrupted 4-capability run:** Not yet captured (requires sequential pacing inside Gemini's `5 RPM` window or a higher-RPM key).
- **Upstream quota / timeout risk:** Free-tier Gemini `5 RPM` and occasional 60s `Headers Timeout Error` can interrupt a live 3-minute pitch.
- **Uncommitted branch:** `competition/code-relay-5-ready` still holds uncommitted working-tree changes (awaiting explicit commit approval).
- **Native `skill` / `memory` / `sandbox`:** Remain absent/disabled (`0` rows each); must never be claimed as native TrueForge features.

---

## 8. Recommended Final Demo Procedure (Do Not Execute Here)

1. **Primary live demo (zero `429` risk):** Show the hosted **Python reference pipeline** (`IR-003` / `bad_deploy` or `IR-001` / `db_conn_leak`) through evidence → ranking → pause → explicit human click → simulated remediation → recovery verification.
2. **TrueForge 4/6 proof:** Walk judges cleanly through:
   - `01m9mngxnc8z239vsgya7bn63j` (`v0.188.0`, `gemini-3-6-flash`) for **Deferred Tools (`1,121` tok) + MCP (`:8791–:8793`) + Explicit Rejection (`01m9mnm2qx8b9hmm0cz76den1f`)**.
   - `01m913sanjtwef29x422qc0qba` (`v0.188.0`, historical Dec 4) for **Dynamic Sub-Agents (`3/3` `done`)**.
   - `01m8yhgv1q14eeevkrdwkpbqg6` (`v0.187.0`, Phase 2.1) for **HMAC-authorized simulated execution + `verify_fix`**.
3. **Before pitching:** Update `README.md:68` (stale model + capability wording) and commit `competition/code-relay-5-ready`.

---

## 9. Final Verdict

**`READY AFTER EVIDENCE IMPROVEMENTS`** — Evidence integrity is verified (`7/7` SHA-256 OK) and claims are honestly bounded, but updating `README.md:68` and committing `competition/code-relay-5-ready` are recommended before external judging.
