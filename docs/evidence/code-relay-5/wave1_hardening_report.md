# AEGIS — Code Relay 5.0: Wave 1 Hardening Report

**Date:** `2026-12-12`  
**Branch:** `main` (existing modifications preserved; no commits, pushes, or deployments)  
**Scope:** Strictly the five Wave 1 items from [four_capability_hardening_audit.md](four_capability_hardening_audit.md): `CE-1`, `TA-1`, `TA-2`, `CE-2`, `MCP-1`.

---

## 1. Changes Made

| ID | Priority | File(s) Modified | Change Summary |
|---|---|---|---|
| **CE-1** | **P0** | `config/trueforge/agent_manifest.json` | Updated `manifest.model.name` from `alibaba/gpt-oss-120b` (failed native `list_tools` routing in Phases 1–2) to Phase 3/4-verified **`google-gemini/gemini-3-6-flash`**. Preserved agent identity, MCP servers, `dynamic_sub_agents.enabled: true`, and `apply_fix` approval gate. |
| **TA-1** | **P1** | `state.py`, `agents/approval_bridge.py`, `apply_fix_server.py` | Required non-empty matching `action_payload_hash` in `verify_approval_token` whenever `PRODUCTION_MODE=1` or `ENFORCE_VALIDATION=1` (legacy optional behavior preserved only outside strict mode). Also closed a real gap surfaced by pytest: `issue_approval_token` and `verify_and_bridge_trueforge_approval` now always bind a canonical `action_payload_hash` if omitted, and `apply_fix_server.py` always passes a canonical `approval_payload_hash` to `verify_approval_token` (keeping `eff_payload_hash` scoped for `validate_proposal` matching so enriched `revert_config` records stay compatible). |
| **TA-2** | **P1** | `state.py` | Added `APPROVAL_CLOCK_SKEW_SECONDS = 30.0`. `verify_approval_token` now rejects missing, non-numeric, boolean, or excessive future `issued_at` timestamps (`issued_at > now + 30.0`) and preserves existing `expires_at` enforcement (also rejecting boolean `expires_at`). |
| **CE-2** | **P1** | `tests/test_wave1_hardening.py` | Added regression tests asserting `incident-intel.preload is False`, `incident-intel.preload_tools == []`, all three MCP servers intact, `dynamic_sub_agents.enabled is True`, and `apply_fix` in `require_approval_for_tools`. |
| **MCP-1** | **P1** | `start_all.ps1` | Pinned TrueForge launch from unpinned `@truefoundry/trueforge` to **`@truefoundry/trueforge@0.188.0`** (matching `Dockerfile.trueforge` and Phase 4 verified runtime). |

---

## 2. Tests Added (`tests/test_wave1_hardening.py`)

- `test_ce1_manifest_uses_verified_gemini_model`
- `test_ce2_incident_intel_deferred_and_security_controls_preserved`
- `test_mcp1_start_all_pins_trueforge_01880`
- `test_ta1_strict_mode_rejects_missing_hashes` (parametrized across `PRODUCTION_MODE=1` and `ENFORCE_VALIDATION=1`)
- `test_ta1_mismatched_and_valid_hashes`
- `test_ta1_legacy_behavior_preserved_outside_strict_mode`
- `test_ta2_valid_and_slight_skew_allowed`
- `test_ta2_future_expired_and_invalid_rejected`

---

## 3. Before / After Test Results

Command:
```text
python -m pytest -q tests/test_wave1_hardening.py tests/test_trueforge_bridge.py tests/test_intel_mcp.py tests/test_mcp_security.py tests/test_approval_bridge.py tests/test_validation_enforcement.py tests/test_adversarial_security.py
```

| Stage | Result | Notes |
|---|---|---|
| **Baseline (pre-Wave 1, 5 suites)** | `55 passed, 2 subtests passed in 12.60s` | Before `test_wave1_hardening.py` & `test_adversarial_security.py` |
| **First run after TA-1/TA-2** | `9 failed, 69 passed, 2 subtests passed` | Surfaced real gap: `issue_approval_token` & `verify_and_bridge_trueforge_approval` didn't bind `action_payload_hash` by default |
| **Second run (after binding hash in `state.py` + `approval_bridge.py`)** | `11 failed, 67 passed, 2 subtests passed` | Surfaced second gap: `apply_fix_server.py` skipped `caller_payload_hash` when `has_explicit_payload` was `False` |
| **Third run (after always computing `caller_payload_hash`)** | `1 failed, 77 passed, 2 subtests passed` | `test_trueforge_failure_recovery_and_token_enforcement` expected `expired` before `validate_proposal` enriched-hash check |
| **Final run (Wave 1 complete)** | **`78 passed, 2 subtests passed in 23.19s` (`exit 0`)** | All Wave 1, bridge, MCP, security, and adversarial suites green |

---

## 4. Remaining Risks (Deferred Beyond Wave 1)

- **Wave 2 (`SA-1`):** `TrueForgeAdapter._poll_with_rate_limit_resume` still flattens tool names without explicit per-thread `thread.created`/`thread.done` aggregation & retry deduplication.
- **Wave 3 (`TA-3`, `SA-2`, `SA-3`, `CE-3`, `CE-4`, `MCP-2`, `MCP-3`, `MCP-4`):** Restart+reject integration test, retried sub-agent unit fixtures, `SKILL_*.md` allowlist integrity test, optional live `compaction` / `large_tool_response` demo, and native TrueForge `skill`-table registration (`0` rows).
- **Frozen Evidence Untouched:** `final_capability_matrix.md`, `reproducibility_report.md`, and `four_capability_hardening_audit.md` were **not** modified.
