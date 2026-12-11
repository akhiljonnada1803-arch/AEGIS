# AEGIS Rust Engine v0.1 — Integration & Rollback

## 1. Integration Architecture

`agents/log_analyst.py` integrates `aegis_rust_engine` behind `AEGIS_USE_RUST_ENGINE` (default `"0"`):

1. If `mcp_client` is provided and `search_logs` succeeds via MCP, MCP results are used (unchanged).
2. Otherwise, if `is_rust_engine_enabled()` (`AEGIS_USE_RUST_ENGINE=1`), `analyze_logs()` imports `aegis_rust_engine` and calls `aegis_rust_engine.analyze_log_file(str(log_path))`, mapping the returned dict directly into `LogFindings`.
3. If `AEGIS_USE_RUST_ENGINE` is `"0"` / unset, or if `aegis_rust_engine` raises `ImportError` or any runtime error, `analyze_logs()` falls back transparently to the canonical Python implementation.

---

## 2. Test Results Summary

| Suite | Command | Result |
| --- | --- | --- |
| Rust Unit & Edge-Case Tests | `cargo test` | **6/6 passed** |
| Rust Linter | `cargo clippy --all-targets -- -D warnings` | **Passed (0 warnings)** |
| Python-vs-Rust Parity & Fallback | `python -m unittest tests.test_rust_engine_parity -v` | **5/5 passed** (all 9 fixtures + fallback + edge cases) |
| Full AEGIS Python Suite | `ENFORCE_VALIDATION=1 python -m unittest discover -s tests -p "test_*.py" -v` | **162/162 passed** in `59.553s` |

---

## 3. Rollback Procedure

To disable Rust processing immediately without any code or wheel changes:

```powershell
$env:AEGIS_USE_RUST_ENGINE = "0"
```

To completely remove the extension from Python:

```powershell
python -m pip uninstall -y aegis-rust-engine
```

`agents/log_analyst.py` automatically uses the pure-Python fallback whenever `aegis_rust_engine` is absent or `AEGIS_USE_RUST_ENGINE != "1"`.

---

## 4. Recommended Next Rust Component

Once `AEGIS_USE_RUST_ENGINE=1` has been soaked in staging, the next highest-value isolated target is **JSONL ledger scanning & regex secret/PII redaction** (`security/detectors.py` + `apply_fix_server.py` ledger lookup), which currently performs linear Python file scans and multi-pass regex substitutions.

