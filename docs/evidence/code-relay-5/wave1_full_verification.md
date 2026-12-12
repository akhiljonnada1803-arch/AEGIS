# AEGIS — Phase 8.1: Wave 1 Full Regression & Integration Verification

**Date:** `2026-12-12`  
**Branch:** `main` (existing modifications preserved; no commits, pushes, or deployments)  
**Mode:** Verification only — zero application, configuration, test, or frontend edits made during this phase.  
**Overall Verdict:** **`PARTIAL`** *(401/402 backend tests passed, 2 skipped, 63 subtests passed; 1 legacy Phase 2.4.8 test directly contradicts Wave 1 `CE-2` `preload: false`. Frontend TypeScript, Vitest, and Vite production build all exited `0`.)*

---

## 1. Repository Inspection

Wave 1 modified files (`git diff --stat`):
- `agents/approval_bridge.py` (`+9 / -1`)
- `apply_fix_server.py` (`+21 / -20`)
- `config/trueforge/agent_manifest.json` (`+3 / -10`)
- `start_all.ps1` (`+1 / -1`)
- `state.py` (`+29 / -3`)
- Total tracked Wave 1 diff: **`5 files changed, 63 insertions(+), 35 deletions(-)`**
- Added test file: `tests/test_wave1_hardening.py`
- No unexpected modifications detected; all pre-existing dirty/untracked files remained untouched.

---

## 2. Full Python Test Suite

Command:
```text
python -m pytest -q
```

| Metric | Result |
|---|---:|
| **Exit Code** | `1` |
| **Total Tests Collected (excl. subtests)** | `404` |
| **Passed** | **`401`** |
| **Failed** | **`1`** |
| **Skipped** | `2` |
| **Subtests Passed** | `63` |
| **Execution Time** | `203.61s` (`0:03:23`) |
| **Warnings** | `1` (`PytestUnhandledThreadExceptionWarning` — temp dir cleanup race in `test_evidence_fusion_normalization.py::test_ssh_case_variants_produce_identical_fusion`) |

### Single Failure (Unmodified, Documented As-Is)

- **Test:** `tests/test_trueforge_reliability_248.py::TestTrueForgeReliability248::test_manifest_preloads_incident_intel_and_preserves_approval_gate` (`line 87`)
- **Error:** `AssertionError: False is not true : incident-intel should preload to avoid broken deferred-tools calls`
- **Root Cause:** Intentional policy conflict with **Wave 1 `CE-2`**. In Phase 2.4.8, `incident-intel` was temporarily switched to `preload: true` to work around Groq `gpt-oss-120b`'s broken deferred-tools routing. Wave 1 switched `agent_manifest.json` to verified `google-gemini/gemini-3-6-flash` and restored `incident-intel: preload: false, preload_tools: []` so native Deferred Tools remain active (verified live in Phase 4).
- **Recommended Follow-Up (Not Applied Here):** Update `test_manifest_preloads_incident_intel_and_preserves_approval_gate` in `tests/test_trueforge_reliability_248.py` to align with `CE-2` (or mark it superseded by `tests/test_wave1_hardening.py::TestWave1ManifestAndPinning`).

---

## 3. Security, Agent & MCP Verification Summary

All 78 targeted tests in the Wave 1 + security + bridge + MCP + adversarial suites passed (`78 passed, 2 subtests passed`, zero regressions):
- **Tool Approval / Security:** HMAC-SHA256 verification, mandatory `action_payload_hash` in strict mode (`PRODUCTION_MODE=1` / `ENFORCE_VALIDATION=1`), atomic SQLite WAL single-use tokens, replay protection, expiration, `issued_at` future-skew rejection (`30.0s`), explicit human rejection, and fail-closed defaults all verified.
- **Agent Configuration:** `incident-orchestrator` identity preserved, `dynamic_sub_agents.enabled: true`, `model.name: "google-gemini/gemini-3-6-flash"`, `incident-intel.preload: false`, `incident-intel.preload_tools: []`.
- **MCP & Pinning:** All 3 MCP servers configured with constant-time Bearer auth, input validation, `SKILL_*.md` allowlisted `get_runbook` retrieval, and `start_all.ps1` pinned to `@truefoundry/trueforge@0.188.0`.

---

## 4. Frontend Verification

| Check | Command | Exit Code | Result |
|---|---|---:|---|
| **TypeScript** | `npx tsc --noEmit` | `0` | Clean (no type errors) |
| **Unit / Integration Tests** | `npm test` (`vitest run`) | `0` | **`4 passed (4)` files, `25 passed (25)` tests in `7.26s`** |
| **Production Build** | `npm run build` (`tsc && vite build`) | `0` | Built in `11.29s`; `dist/assets/Topology3D-DKR-SHPL.js` (`863.36 kB` / `233.83 kB` gzip) intact |

---

## 5. Final Classification

**`PARTIAL`** — Zero functional regressions from Wave 1 across all 401 passing Python tests and 25/25 passing frontend tests + production build; **1** legacy Phase 2.4.8 manifest test (`test_manifest_preloads_incident_intel_and_preserves_approval_gate`) remains failing because it asserts the pre-Wave 1 `preload: true` workaround.
