# AEGIS — Phase 8.2: Wave 1 Regression Reconciliation

**Date:** `2026-12-12`  
**Branch:** `main` (existing modifications preserved; no commits, pushes, or deployments)  
**Scope:** Test-only update to `tests/test_trueforge_reliability_248.py` to align with Wave 1 `CE-2` (no application, config, or frontend changes).

---

## 1. Why the Legacy Assertion Became Outdated

In Phase 2.4.8, `incident-intel` was temporarily set to `preload: true` to work around Groq `gpt-oss-120b`'s broken deferred-tools routing (`list_tools` wrapped inside `call_tool`). In Phase 4 (`01m9mngxnc8z239vsgya7bn63j`, TrueForge `v0.188.0`, `google-gemini/gemini-3-6-flash`), native Deferred Tools (`list_tools` → `get_tool_info` → `call_tool`) completed cleanly with `tool_definitions` constant at `1,121` tokens. Wave 1 (`CE-1` / `CE-2`) switched `config/trueforge/agent_manifest.json` to `google-gemini/gemini-3-6-flash` and restored `incident-intel: preload: false, preload_tools: []`.

As a result, the legacy Phase 2.4.8 test assertion `self.assertTrue(intel.get("preload"))` directly contradicted the verified Wave 1 configuration.

---

## 2. Exact Test Change

File: `tests/test_trueforge_reliability_248.py` (`lines 78-108`)

- Renamed `test_manifest_preloads_incident_intel_and_preserves_approval_gate` → **`test_manifest_defers_incident_intel_and_preserves_approval_gate`**.
- Replaced `self.assertTrue(intel.get("preload"))` with:
  - `self.assertIs(intel.get("preload"), False, ...)`
  - `self.assertEqual(intel.get("preload_tools"), [], ...)`
- Added explicit assertions preserving:
  - Agent identity: `self.assertEqual(data.get("name"), "incident-orchestrator")`
  - All 3 MCP server registrations: `{"incident-evidence", "incident-intel", "incident-actions"}`
  - Dynamic sub-agents enabled: `self.assertTrue(manifest["config"]["dynamic_sub_agents"]["enabled"])`
- Preserved all existing assertions: all 6 `incident-intel` tools in `enable_tools`, `"apply_fix"` in `incident-actions.require_approval_for_tools`, and `"deferred-tools"` absent from `manifest["instructions"]`.

---

## 3. Full Python Test Suite Result

Command:
```text
python -m pytest -q
```

| Metric | Phase 8.1 (Before) | Phase 8.2 (After) |
|---|---:|---:|
| **Exit Code** | `1` | **`0`** |
| **Passed** | `401` | **`402`** |
| **Failed** | `1` | **`0`** |
| **Skipped** | `2` | `2` |
| **Subtests Passed** | `63` | `63` |
| **Warnings** | `1` | `1` |
| **Execution Time** | `203.61s` | `199.32s` (`0:03:19`) |

---

## 4. Separate Note: Existing `PytestUnhandledThreadExceptionWarning`

- **Observed during:** `tests/test_evidence_fusion_normalization.py::TestEvidenceFusionNormalization::test_ssh_case_variants_produce_identical_fusion`
- **Root Cause (unmodified):** A background `GatewayOrch-stdio-IR-001-*` daemon thread launched by an earlier Gateway lifecycle test attempted to persist into its temporary directory (`Temp\aegis_245_*\gateway_state.db`) after that test's `TemporaryDirectory` had already been torn down. The warning surfaces during `test_ssh_case_variants_produce_identical_fusion` due to thread scheduling/GC timing and is unrelated to Wave 1 or evidence fusion.
- **Action Taken:** Left unmodified per instructions (reported separately; requires joining/shutting down the background worker thread in the spawning Gateway test fixture).
