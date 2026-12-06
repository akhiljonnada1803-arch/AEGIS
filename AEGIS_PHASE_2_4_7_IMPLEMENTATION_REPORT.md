# AEGIS Phase 2.4.7 Implementation Report — Transport & Process Isolation (`AEGIS-AUD-007`)

**Scope:** `AEGIS-AUD-007` (Transport & Process Isolation) only.  
**Status:** Implemented and verified.

---

## 1. Root Cause

1. **Unvalidated TrueForge and Actions MCP URLs:** `security/transport_policy.py` (`validate_transport_config`) already enforced TLS in production and loopback-only HTTP in development for `AEGIS_PUBLIC_URL` and non-stdio `MCPConnection` URLs, but `TrueForgeAdapter.__init__` (`gateway/services/trueforge_adapter.py`) accepted `TRUEFORGE_URL` / `base_url` and `ACTIONS_MCP_SSE_URL` / `actions_mcp_url` without calling `validate_transport_config()`.
2. **Full-environment inheritance in MCP stdio subprocesses:** `MCPConnection.connect()` (`mcp_client/connection.py`) initialized `proc_env = dict(os.environ)`, passing every parent secret (`APPROVAL_SIGNING_SECRET`, `ACTIONS_MCP_TOKEN`, `GROQ_API_KEY`, `GOOGLE_API_KEY`, `GEMINI_API_KEY`, `AEGIS_OPERATOR_PASSWORD`, etc.) to every MCP child server regardless of role.
3. **Full-environment inheritance in sandbox subprocesses:** `agents/sandbox_runner.py` (`run_onset_check`, `run_pattern_check`) invoked `subprocess.run(...)` without `env=`, inheriting the entire parent environment.

---

## 2. Implemented Controls & Documented Env Allowlist

1. **Transport validation (`gateway/services/trueforge_adapter.py`):**
   - `TrueForgeAdapter.__init__` now calls `validate_transport_config()` on both `self.base_url` and `self.actions_mcp_url` (treating `AEGIS_ENV=production` or `PRODUCTION_MODE=1` as production mode), failing closed with `TransportSecurityError` on `http://` in production or non-loopback `http://` in development.
2. **Process environment allowlist (`security/process_isolation.py`, `mcp_client/connection.py`, `agents/sandbox_runner.py`):**
   - **`BASE_OS_ENV_ALLOWLIST` (all sandbox & MCP subprocesses):** `PATH`, `PATHEXT`, `SYSTEMROOT`, `COMSPEC`, `WINDIR`, `OS`, `TEMP`, `TMP`, `TMPDIR`, `HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, `LANG`, `LC_ALL`, `LC_CTYPE`, `PYTHONIOENCODING`, `PYTHONUTF8`, `PYTHONPATH`, `PYTHONHOME`, `VIRTUAL_ENV`, `CONDA_PREFIX`.
   - **`MCP_COMMON_ENV_ALLOWLIST` (MCP servers only):** `PRODUCTION_MODE`, `AEGIS_ENV`, `ENFORCE_VALIDATION`, `ENFORCE_APPROVAL`, `AEGIS_LOG_LEVEL`, `INCIDENT_DATA_DIR`, and storage-encryption settings (`AEGIS_ENCRYPT_AT_REST`, `AEGIS_STRICT_ENCRYPTED_READ`, `AEGIS_ENCRYPTION_REQUIRED`, `AEGIS_USE_RUST_LEDGER_INDEX`, `AEGIS_KEY_RING_JSON`, `AEGIS_ACTIVE_KEY_ID`, `AEGIS_KMS_KEY_ID`, `AEGIS_ENCRYPTION_KEY`, `AEGIS_DATA_ENCRYPTION_KEY`, `AEGIS_MASTER_KEY`, `AEGIS_KEYS_JSON`).
   - **`MCP_SERVER_ENV_ALLOWLIST` (per-server):**
     - `actions` / `apply_fix` (`incident-actions`): `APPROVAL_SIGNING_SECRET`, `ACTIONS_MCP_TOKEN`, `APPLIED_FIXES_PATH`, `VALIDATIONS_PATH`, `APPROVAL_STORE_PATH`, `AEGIS_CONSUMED_APPROVALS_DB`.
     - `intel` / `incident_intel`: `VALIDATIONS_PATH`, `APPLIED_FIXES_PATH`, `MEMORY_STORE_PATH`, `INTEL_MCP_TOKEN`.
     - `evidence` / `evidence_mcp` (`incident-evidence`): `AEGIS_INJECT_METRICS_TIMEOUT`, `EVIDENCE_MCP_TOKEN`.
   - Sandbox subprocesses (`agents/sandbox_runner.py`) receive **only** `BASE_OS_ENV_ALLOWLIST` (`purpose="sandbox"`). LLM provider keys and `AEGIS_OPERATOR_PASSWORD` are never passed to any child process.

---

## 3. Verification Results

- **Phase 2.4.7 Tests (`python -m pytest tests/test_transport_and_process_isolation.py -v`):** **4 passed** (`4.23s`).
  - `test_a_production_and_non_loopback_reject_insecure_trueforge_and_actions_mcp_urls`
  - `test_b_mcp_stdio_subprocesses_do_not_inherit_unrelated_secrets`
  - `test_c_sandbox_subprocesses_do_not_inherit_full_environment`
  - `test_d_all_mcp_servers_start_and_sandbox_runs_with_allowlisted_env` (real `MCPClientManager().initialize()` stdio startup of all configured MCP servers + real Windows sandbox subprocess execution).
- **Full Backend Pytest Suite (`python -m pytest tests -v --tb=short`):** **318 passed, 2 skipped, 63 subtests passed** (`302.90s`).
  - Skipped: `tests/test_backup_recovery.py::TestBackupAndRecovery::test_09_posix_permissions_enforced` (Windows host) and `tests/test_trueforge_readonly_spike.py::TestTrueForgeReadonlySpikeLive::test_live_readonly_trueforge_investigation_bad_deploy` (live TrueForge offline skip).
  - All 6 demo scenarios in stdio mode (`tests/test_gateway_api.py`), `tests/test_mcp_integration.py` (13/13), and `tests/test_backend_hardening.py` (8/8) passed.
- **Closing Checks (`tests/test_closing_checks_245_247_248.py`):**
  - `test_a`: Real `apply_fix_server.py`, `incident_intel_server.py`, and `evidence_mcp_server.py` subprocesses spawned with `build_subprocess_env` log matching `mcp.security.mode` on stderr with zero leaked secrets.
  - `test_b`: Full `validate_proposal -> approve -> apply_fix -> verify_fix -> record_incident_resolution` flow through real minimised-env MCP subprocesses for `db_conn_leak` and `db_conn_leak_repeat`, plus rejection of missing/tampered `approval_token` by the child `apply_fix_server.py`.

---

## 4. Env Var Audit & Verification Scope

- **Env vars read by MCP servers & sandbox (defaults when missing):**
  - `apply_fix_server.py`: `ENFORCE_VALIDATION` (`1`), `ENFORCE_APPROVAL` (`1`), `ALLOW_UNENFORCED_DEV` (`0`), `PRODUCTION_MODE` (`0`), `AEGIS_ENV` (`development`), `AEGIS_ENCRYPT_AT_REST` (`0` in dev / `1` in prod), `AEGIS_STRICT_ENCRYPTED_READ` (`0`), `AEGIS_USE_RUST_LEDGER_INDEX` (`0`), `APPLIED_FIXES_PATH`, `VALIDATIONS_PATH`, `APPROVAL_STORE_PATH`, `AEGIS_CONSUMED_APPROVALS_DB`, `APPROVAL_SIGNING_SECRET`, `ACTIONS_MCP_TOKEN`, `AEGIS_DATA_ENCRYPTION_KEY`. All pass via `MCP_COMMON_ENV_ALLOWLIST` + `MCP_SERVER_ENV_ALLOWLIST["actions"]`.
  - `incident_intel_server.py`: `PRODUCTION_MODE` (`0`), `AEGIS_ENV` (`development`), `AEGIS_ENCRYPT_AT_REST`, `AEGIS_STRICT_ENCRYPTED_READ` (`0`), `AEGIS_USE_RUST_LEDGER_INDEX` (`0`), `VALIDATIONS_PATH`, `APPLIED_FIXES_PATH`, `MEMORY_STORE_PATH`, `INTEL_MCP_TOKEN`, `AEGIS_DATA_ENCRYPTION_KEY`. All pass via `MCP_COMMON_ENV_ALLOWLIST` + `MCP_SERVER_ENV_ALLOWLIST["intel"]`.
  - `evidence_mcp_server.py`: `PRODUCTION_MODE` (`0`), `AEGIS_ENV` (`development`), `AEGIS_INJECT_METRICS_TIMEOUT` (`0`), `EVIDENCE_MCP_TOKEN`. All pass via `MCP_COMMON_ENV_ALLOWLIST` + `MCP_SERVER_ENV_ALLOWLIST["evidence"]`.
  - `sandbox/onset_check.py` & `sandbox/pattern_check.py`: CLI args only (`BASE_OS_ENV_ALLOWLIST` only; zero AEGIS secrets).
- **Test-proven vs Mock vs Not live-verified:** Real stdio MCP startup, startup mode logging, full `db_conn_leak`/`db_conn_leak_repeat` subprocess flow, and `TrueForgeAdapter` URL validation are test-proven locally; `test_b` (`MCPConnection` unit capture) and `test_c` (`subprocess.run` env capture) in `test_transport_and_process_isolation.py` use mocks; live HTTPS TrueForge/Actions MCP deployments in production were not live-verified offline.
