# AEGIS — Phase 11: Repository Integrity Review (Pre-Clean-Branch)

**Date:** `2026-12-12`  
**Mode:** **READ-ONLY AUDIT** — no source, `.gitignore`, test, or frozen evidence edits; nothing staged, committed, pushed, restored, deleted, or deployed.  
**Final Verdict:** **`READY AFTER MINOR CLEANUP`**

---

## 1. Executive Summary

- All **7** retired TrueForge Docker/GHCR/Railway deployment files remain cleanly deleted with **`0` stale references** outside `archive/` and `docs/evidence/code-relay-5/`.
- Main Railway deployment files (`Dockerfile`, `start_railway.sh`, `railway.toml`) are **100% untouched** with **`0` references to `trueforge`**.
- **Two genuine pre-branch defects caught** during individual diff review:
  1. **`scripts/dev/update_agent_manifest.py:66`** enables `"sandbox": {"enabled": True, "file_downloads": True}`, contradicting `config/trueforge/agent_manifest.json` (`false`) and Windows `win32` incompatibility.
  2. **`.env.example`** accidentally dropped `# AEGIS_PUBLIC_URL=https://...` (and `AEGIS_EXECUTION_MODE`) alongside the retired `bootstrap_trueforge.py` lines — `AEGIS_PUBLIC_URL` is still required for the **main** Railway production HTTPS deployment.
- **One expected SHA-256 mismatch:** `reproducibility_report.md` legitimately changed in Phase 6 after the Phase 5 manifest freeze; the other `6 / 7` manifest entries match byte-for-byte.

---

## 2. Repository State

- **Branch:** `main`
- **HEAD:** `40a2064f2495fdd85dbacf465f4d73e6c3263525` (`ci(trueforge): add remote Docker image validation`)
- **Relation to `origin/main`:** `0` behind / **`1` ahead**
- **Counts:** **`12` modified**, **`7` deleted**, **`3` untracked** (`2` files + `1` folder containing `14` files) — `22` total entries in `git status --short` *(all 5 runtime `*.lock` / `applied_fixes.state.json` files are now cleanly ignored by `.gitignore`)*.
- **Diff stat (tracked):** `19 files changed, 211 insertions(+), 1049 deletions(-)`

---

## 3. File-by-File Classification (12 Modified Files)

| File | Diff | Class | Reason |
|---|---|---|---|
| `agents/approval_bridge.py` | `+9 / -1` | **A. Required Wave 1 hardening** | `TA-1`: binds canonical `action_payload_hash` on bridged tokens. |
| `apply_fix_server.py` | `+21 / -20` | **A. Required Wave 1 hardening** | `TA-1`: always computes and passes canonical `approval_payload_hash` to `verify_approval_token` while keeping `eff_payload_hash` scoped for `validate_proposal`. |
| `config/trueforge/agent_manifest.json` | `+3 / -10` | **A. Required Wave 1 hardening** | `CE-1` (`google-gemini/gemini-3-6-flash`) + `CE-2` (`incident-intel: preload: false, preload_tools: []`). |
| `start_all.ps1` | `+1 / -1` | **A. Required Wave 1 hardening** | `MCP-1`: pins TrueForge launch to `@truefoundry/trueforge@0.188.0`. |
| `state.py` | `+29 / -3` | **A. Required Wave 1 hardening** | `TA-1` strict-mode mandatory payload hash + `TA-2` `APPROVAL_CLOCK_SKEW_SECONDS = 30.0` future `issued_at` check. |
| `tests/test_trueforge_reliability_248.py` | `+11 / -4` | **A. Required Wave 1 hardening** | Phase 8.2 reconciliation updating legacy `preload: true` assertion to match `CE-2`. |
| `.gitignore` | `+5 / -0` | **B. Phase 10 deployment separation** | Narrow ignore rules for 5 runtime lock/state files (`*.lock`, `applied_fixes.state.json`). |
| `docs/SETUP_TRUEFORGE.md` | `+135 / -99` | **B. Phase 10 deployment separation** | Adds Deployment Boundary note separating hosted Railway Python path from standalone local TrueForge `v0.188.0`, and updates model to `gemini-3-6-flash`. |
| `gateway/app.py` | `+0 / -1` | **B. Phase 10 deployment separation** | Removes retired `allow_internal_loopback=False` arg matching `security/transport_policy.py`. |
| `security/transport_policy.py` | `+0 / -8` | **B. Phase 10 deployment separation** | Removes retired `AEGIS_ALLOW_LOOPBACK_INTERNAL_HTTP` exception (stricter HTTPS-only production check). |
| `.env.example` | `+2 / -18` | **E. Requires further investigation** | Correctly removes retired `bootstrap_trueforge.py` vars, **but also dropped `AEGIS_PUBLIC_URL` and `AEGIS_EXECUTION_MODE`**, which remain useful for the main Railway deployment. |
| `scripts/dev/update_agent_manifest.py` | `+1 / -1` | **D. Unrelated / accidental change** | Flipped `"sandbox": {"enabled": False, "file_downloads": False}` → **`True`** — contradicts `agent_manifest.json` (`false`) and fails on Windows (`win32` unsupported). **Should be reverted to `False`.** |

---

## 4. Untracked Files & Evidence Folder Analysis

- **`tests/test_wave1_hardening.py`** — **Keep & commit** (Wave 1 regression tests for `CE-1`, `CE-2`, `TA-1`, `TA-2`, `MCP-1`).
- **`tests/test_trueforge_readonly_spike.py`** — **Investigate / keep separate** (pre-existing Stage B3.1 offline+gated live spike test; unrelated to Wave 1/Phase 10).
- **`docs/evidence/code-relay-5/`** (`14` files prior to this report):
  - **Canonical:** `final_capability_matrix.md` (frozen `4/6`), `reproducibility_report.md` (Phases 1–4 + 6), `four_capability_hardening_audit.md`, `wave1_hardening_report.md`, `wave1_full_verification.md`, `wave1_regression_reconciliation.md`, `competition_readiness_audit.md`, `phase10_deployment_separation_report.md`, `evidence_manifest.sha256`.
  - **Earlier supporting snapshots (not duplicates, now superseded by `final_capability_matrix.md`):** `capability_matrix.md`, `context_engineering.md`, `mcp_integration.md`, `subagent_execution.md`, `tool_approval.md`.
  - **SHA-256 Manifest (`evidence_manifest.sha256`):** **`6 OK`**, **`1 MISMATCH`** (`reproducibility_report.md` legitimately appended in Phase 6 after Phase 5 freeze).

---

## 5. Deployment Separation Verification

- **7 Retired files (kept deleted):** `.dockerignore`, `Dockerfile.trueforge`, `railway.trueforge.toml`, `.github/workflows/trueforge-image-build.yml`, `scripts/deploy/bootstrap_trueforge.py`, `start_railway_trueforge.sh`, `tests/test_trueforge_railway_deploy.py` — confirmed exclusive to retired TrueForge Docker/GHCR/Railway deploy via `git show HEAD:...`, with **`0` active stale references**.
- **Main Railway files (`Dockerfile`, `start_railway.sh`, `railway.toml`):** **`git diff` empty**; **`0` references to `trueforge`**.

---

## 6. Security & Test Integrity

- **Full Python suite (Phase 8.2 baseline):** **`402 passed, 2 skipped, 1 warning, 63 subtests passed` (`exit 0`)**.
- **Targeted post-Phase-10 suite:** **`35 passed, 2 subtests passed in 3.77s` (`exit 0`)**.
- **Frontend (Phase 8.1 baseline):** `tsc --noEmit` `exit 0`, Vitest **`25/25 passed`**, Vite build **`exit 0`**.
- **Controls confirmed intact:** strict-mode mandatory `action_payload_hash`, `30s` future `issued_at` skew check, HMAC-SHA256 + atomic SQLite WAL single-use tokens, `incident-intel` Deferred Tools (`preload: false`, `preload_tools: []`), Bearer MCP auth (`:8791–:8793`), and `apply_fix` approval gate.
- **Known pre-existing warning:** `PytestUnhandledThreadExceptionWarning` from a background `GatewayOrch-stdio-*` thread writing to a deleted `TemporaryDirectory` SQLite DB (surfaces during `test_ssh_case_variants_produce_identical_fusion`).

---

## 7. Recommended Cleanup Sequence (Wait for Approval)

1. Revert `scripts/dev/update_agent_manifest.py:66` `"sandbox"` back to `{"enabled": False, "file_downloads": False}`.
2. Restore the commented `# AEGIS_PUBLIC_URL=` and `# AEGIS_EXECUTION_MODE=` entries in `.env.example` (keep retired `bootstrap_trueforge.py` / loopback lines removed).
3. Regenerate `docs/evidence/code-relay-5/evidence_manifest.sha256` to include the finalized reports (or keep Phase 5 manifest frozen and add a separate Phase 11 manifest).
4. Create a clean competition branch (e.g., `chore/code-relay-5-final`) and commit Wave 1, Phase 10, tests, and evidence in logical commits — leaving `tests/test_trueforge_readonly_spike.py` out or separately reviewed.
5. Push after final review.

---

## 8. Final Readiness Verdict

**`READY AFTER MINOR CLEANUP`** — Core code, security hardening, deployment separation, and test suites (`402/402` Python, `25/25` frontend) are solid. Only the two small defects above (`update_agent_manifest.py` sandbox flag and `.env.example` `AEGIS_PUBLIC_URL`) and manifest refresh remain before branching and committing.
