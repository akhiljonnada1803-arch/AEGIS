# AEGIS Rust Processing Engine v0.1 — Production-Readiness Audit Report

**Audit Date:** 2026-11-28  
**Scope:** Independent, audit-first verification of `aegis_rust_engine v0.1.0` (`rust_engine/`), its PyO3/maturin build pipeline, Python integration (`agents/log_analyst.py`), behavioral parity, concurrency, native RSS memory, performance benchmarks, security boundaries, and full-stack regressions.  
**Policy:** No application source code was modified during this audit. All measurements below were executed directly in this session; any non-observed platform items are explicitly labeled as *Inferred*.

---

## 1. Executive Summary

AEGIS Rust Processing Engine v0.1 is **functionally sound, memory-safe, thread-safe, and security-compliant**, with **100% behavioral parity** against the canonical Python `agents/log_analyst.py` implementation across all 9 incident fixtures and edge cases, **zero memory growth** under 1,000-iteration stress testing, **zero errors** across 200 concurrent threads, **32 MiB payload-size guardrails** on string-based PyO3 entry points, and **all 163 Python tests, 10 Vitest tests, TypeScript typecheck, and live FastAPI gateway health checks passing**.

However, two **verified audit findings** must be addressed or documented before expanding into v0.2:
1. **Benchmark Methodology Discrepancy (High):** The previously reported **22.75x** speedup on `stress_test_10k` is **not reproducible** under uninstrumented wall-clock execution. `rust_engine/benches/py_vs_rust_bench.py` runs `tracemalloc.start()` during the timed benchmark loop, inflating Python's `stress_test_10k` mean from **5.071 ms** (uninstrumented) to **36.629 ms** (instrumented), while native Rust allocations bypass `tracemalloc`. Actual uninstrumented speedup is **2.6x** on `stress_test_10k` (`5.071 ms` Python vs `1.951 ms` Rust) and **2.3x–5.3x** across all 9 fixtures.
2. **Windows Criterion Bench Build Lock / Access Denied (Medium):** Clean `cargo test` (all targets, including Criterion `log_processing_bench`) failed on Windows with `error: could not compile clap (lib) ... Access is denied. (os error 5)` due to a Windows file/permission lock on the `clap` build artifact used by `criterion 0.5`. Core library compilation (`cargo check`, `cargo clippy --lib -- -D warnings`, `cargo test --lib`, `cargo test --test engine_tests`, and `python -m maturin build --release`) all succeeded cleanly from a deleted `target/` directory.

**Recommendation:** **CONDITIONAL GO for v0.2** — safe to proceed with v0.2 planning and implementation **provided** benchmark baselines are corrected to uninstrumented measurements, Criterion bench compilation on Windows is resolved (or run in CI/Linux), and v0.2 adds explicit input-size/memory guardrails for oversized log files.

---

## 2. Environment Details

Directly verified in this session:

| Component | Version / Detail |
| --- | --- |
| **OS** | Windows (`win_amd64`) |
| **Rust Compiler (`rustc`)** | `rustc 1.98.0 (88d9e12ae 2026-08-18)` |
| **Cargo (`cargo`)** | `cargo 1.98.0 (797e8a9bc 2026-08-05)` |
| **Python** | `Python 3.14.6` (`C:\Python314\python.exe`, 64-bit) |
| **Maturin** | `maturin 1.16.0` (invoked via `python -m maturin`; not on default `PATH`) |
| **PyO3** | `0.27` (`features = ["extension-module", "abi3-py312"]`, optional under `python` feature) |
| **Serde / Serde JSON** | `serde 1.0`, `serde_json 1.0` |
| **Criterion (dev-dep)** | `criterion 0.5` (`html_reports`) |

---

## 3. Build Compatibility (Clean Rebuild)

To ensure no stale/cached binaries were relied upon, `rust_engine/target/` was deleted (`Remove-Item -Recurse -Force target`) before executing clean builds:

| Check / Command | Outcome | Notes |
| --- | --- | --- |
| `cargo check` | **PASS** | Finished `dev` profile in `9.68s` (0 errors) |
| `cargo clippy --lib -- -D warnings` | **PASS** | Finished in `5.76s` (0 warnings, exit 0) |
| `cargo test --lib` | **PASS** | Compiled cleanly; `0 passed; 0 failed` (unit tests live in `tests/engine_tests.rs`) |
| `cargo test --test engine_tests` | **PASS** | **6/6 passed** in `0.00s` (exit 0) |
| `cargo test` (all targets incl. bench) | **FAIL** | `clap v4.6.10` (Criterion dependency) failed with `Access is denied. (os error 5)` on Windows |
| `python -m maturin build --release` | **PASS** | Built `aegis_rust_engine-0.1.0-cp312-abi3-win_amd64.whl` in `23.73s` (exit 0) |
| `python -m pip install --force-reinstall` | **PASS** | Installed clean wheel into Python 3.14.6 (exit 0) |
| `import aegis_rust_engine` | **PASS** | Exposed `analyze_log_file`, `analyze_log_lines`, `deduplicate_events`, `filter_evidence`, `normalize_events`, `parse_logs` |

---

## 4. Feature Flag Validation (`AEGIS_USE_RUST_ENGINE`)

Verified directly against `agents/log_analyst.py`:
- **Default (`AEGIS_USE_RUST_ENGINE` unset or `"0"`):** `is_rust_engine_enabled()` returns `False`. `analyze_logs("data/incidents/db_conn_leak/app.log")` executes the canonical Python path and returns `LogFindings(success=True, total_errors=129, patterns=1)`.
- **Enabled (`AEGIS_USE_RUST_ENGINE="1"`):** `is_rust_engine_enabled()` returns `True`. `analyze_logs("data/incidents/db_conn_leak/app.log")` invokes `aegis_rust_engine.analyze_log_file` and returns `LogFindings(success=True, total_errors=129, patterns=1)`.

---

## 5. Python Fallback Validation

Verified both failure modes in `agents/log_analyst.py` with `AEGIS_USE_RUST_ENGINE="1"`:
1. **Missing Extension (`ImportError` simulation via `sys.modules["aegis_rust_engine"] = None`):**  
   `analyze_logs("data/incidents/db_conn_leak/app.log")` caught `ImportError`, fell back to Python, and returned `success=True, total_errors=129`. **PASS.**
2. **Broken Extension (`RuntimeError` simulation via mocked `analyze_log_file` raising `RuntimeError`):**  
   `analyze_logs` logged `aegis_rust_engine failed (Simulated Rust engine crash for audit); falling back to Python log_analyst`, fell back to Python, and returned `success=True, total_errors=129`. **PASS.**

---

## 6. Behavioral Parity

### All 9 Incident Fixtures (`AEGIS_USE_RUST_ENGINE=0` vs `=1`)

| Fixture | Python Patterns | Rust Patterns | Python `total_errors` | Rust `total_errors` | Parity |
| --- | ---: | ---: | ---: | ---: | --- |
| `Apache` | 1 | 1 | 150 | 150 | **PASS** |
| `bad_deploy` | 1 | 1 | 23 | 23 | **PASS** |
| `db_conn_leak` | 1 | 1 | 129 | 129 | **PASS** |
| `db_conn_leak_repeat` | 1 | 1 | 52 | 52 | **PASS** |
| `decoy_deploy` | 1 | 1 | 6 | 6 | **PASS** |
| `memory_leak` | 1 | 1 | 15 | 15 | **PASS** |
| `retry_path` | 1 | 1 | 5 | 5 | **PASS** |
| `SSH` | 2 | 2 | 150 | 150 | **PASS** |
| `stress_test_10k` | 1 | 1 | 50 | 50 | **PASS** |

### Edge Cases Verified (`AEGIS_USE_RUST_ENGINE=0` vs `=1`)

- **Empty file:** `Py=0 patterns, Rs=0 patterns` — **PASS**
- **Unicode (`[ERROR]` with CJK + Latin extended + emoji):** Exact `patterns`, `top_error`, `total_errors` match (`HikariPool` + `OutOfMemoryError`) — **PASS**
- **CRLF Windows line endings (`\r\n`):** Exact `patterns` and ISO timestamp match — **PASS**
- **Missing timestamp on matching `[ERROR]`/`[WARN]` lines:** Both return `first_seen=''`, `last_seen=''` — **PASS**
- **Multiple matching patterns on a single line:** Both stop after first matching pattern (`connection pool exhausted`, `count=1`) — **PASS**
- **Non-existent file:** Both return `success=False` — **PASS**

---

## 7. Concurrency Results

Executed `ThreadPoolExecutor(max_workers=10)` running **200 simultaneous calls** (`10 workers × 20 iterations`) of `aegis_rust_engine.analyze_log_file` against `data/incidents/stress_test_10k/app.log` (10,500 lines / 1.19 MB):
- **Total elapsed time:** `0.359s` (`1.79 ms` average per call)
- **Errors / panics:** `0`
- **Result consistency:** `100%` (`unique values: {50}` across all 200 calls) — **PASS**

---

## 8. Native Memory Measurements (`psutil` RSS)

Measured process Resident Set Size (RSS) using `psutil.Process(os.getpid()).memory_info().rss` (unlike `tracemalloc`, which only tracks Python heap allocations):
- **1,000 consecutive iterations** on `data/incidents/db_conn_leak/app.log`:
  - RSS before: `22.48 MB`
  - RSS after: `22.54 MB`
  - **Net Delta:** `+0.06 MB` (**PASS** — well within `< 5 MB` threshold, no native leak)
- **20 consecutive iterations** on `data/incidents/stress_test_10k/app.log`:
  - RSS before: `23.69 MB`
  - RSS after: `23.69 MB`
  - **Net Delta:** `+0.00 MB` (**PASS**)

---

## 9. Performance Benchmarks

### Independent Uninstrumented Wall-Clock Benchmark (No `tracemalloc`, 50 runs / 10 runs for `stress_test_10k`, 3 warmups)

| Fixture | Lines | Python Mean | Rust Mean | Actual Speedup | Python P95 | Rust P95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `Apache` | 150 | 0.633 ms | 0.184 ms | **3.4x** | 0.933 ms | 0.241 ms |
| `bad_deploy` | 134 | 0.442 ms | 0.099 ms | **4.5x** | 0.654 ms | 0.165 ms |
| `db_conn_leak` | 231 | 0.869 ms | 0.227 ms | **3.8x** | 1.456 ms | 0.364 ms |
| `db_conn_leak_repeat` | 104 | 0.442 ms | 0.118 ms | **3.7x** | 0.531 ms | 0.149 ms |
| `decoy_deploy` | 14 | 0.188 ms | 0.046 ms | **4.1x** | 0.328 ms | 0.063 ms |
| `memory_leak` | 122 | 0.567 ms | 0.108 ms | **5.3x** | 0.802 ms | 0.131 ms |
| `retry_path` | 13 | 0.178 ms | 0.055 ms | **3.3x** | 0.346 ms | 0.080 ms |
| `SSH` | 150 | 0.683 ms | 0.293 ms | **2.3x** | 1.023 ms | 0.437 ms |
| `stress_test_10k` | 10,500 | 5.071 ms | 1.951 ms | **2.6x** | 5.900 ms | 2.825 ms |

### Comparison with `rust_engine/benches/py_vs_rust_bench.py` (Executed Directly in This Session)

Running `python rust_engine/benches/py_vs_rust_bench.py` produced `stress_test_10k` Python mean `36.629 ms` vs Rust mean `1.935 ms` (**18.93x**), compared to historical `22.75x`.  
**Root Cause of Discrepancy:** `py_vs_rust_bench.py` enables `tracemalloc` during the timed loop, which instruments every Python line/match object allocation (~7x overhead on Python) while leaving native Rust allocations uninstrumented. Uninstrumented, Rust still delivers a solid **2.3x–5.3x** real-world speedup without `tracemalloc` distortion.

*(Note: Criterion `cargo bench` was not re-run in this session due to the Windows `clap` `os error 5` build lock noted in Section 3.)*

---

## 10. Security Findings

Directly verified by inspecting `rust_engine/src/lib.rs`, `agents/log_analyst.py`, `agents/evidence_fusion.py`, `agents/orchestrator.py`, `apply_fix_server.py`, and `gateway/app.py`:

1. **PrivacyGateway / Sanitization Not Bypassed:**  
   `agents/log_analyst.py` returns `LogFindings` (aggregated pattern names, counts, timestamps) from both Python and Rust paths. Downstream `agents/orchestrator.py` retains `EvidenceFusion` and privacy/sanitization controls before LLM/UI consumption.
2. **Zero Privileged or Remediation Exports in Rust:**  
   `aegis_rust_engine` exports only `analyze_log_file`, `analyze_log_lines`, `deduplicate_events`, `filter_evidence`, `normalize_events`, and `parse_logs`. No `apply_fix`, approval, shell, or remediation functions exist in `rust_engine/src/lib.rs`.
3. **No `unsafe` Rust Code:**  
   Regex/scan across all `.rs` files in `rust_engine/src/` confirmed **0 `unsafe` blocks**.
4. **Defensive Python Bridge Validation:**  
   `agents/log_analyst.py` (lines 71–82) wraps `aegis_rust_engine.analyze_log_file` in `try/except`, coerces fields via `.get()` with defaults and explicit `list()`, `str()`, `int()`, `bool()` casts, and falls back to Python on any exception.
5. **HMAC & Replay Protection Untouched:**  
   `apply_fix_server.py` (HMAC + `consumed_approvals` replay protection) and `gateway/app.py` (replay protection) were not modified by Rust integration.

---

## 11. Cross-Platform Compatibility

- **Directly verified (Windows `win_amd64`):** Builds cleanly with `rustc 1.98.0`, `maturin 1.16.0`, and `abi3-py312` on Python `3.14.6`. Handles both `\n` and `\r\n` line endings identically to Python.
- **Linux / macOS Compatibility — UNVERIFIED:** Neither Linux (`manylinux`) nor macOS builds or tests were executed in this Windows-only audit environment. Cross-platform compatibility on Linux/macOS remains **unverified** until built and tested on those targets.
- **Operational Note:** `maturin` is not on the default Windows `PATH` (`python -m maturin` is required), and `cargo.exe` requires `%USERPROFILE%\.cargo\bin` on `PATH`.

---

## 12. Regression Test Results

All suites executed **after** clean wheel rebuild and installation:

| Suite / Check | Result | Details |
| --- | --- | --- |
| Rust Integration Tests (`cargo test --test engine_tests`) | **PASS (6/6)** | `0.00s` |
| Rust Clippy (`cargo clippy --lib -- -D warnings`) | **PASS (0 warnings)** | `5.76s` |
| Python Full Suite (`ENFORCE_VALIDATION=1 python -m unittest discover -s tests -p "test_*.py"`) | **PASS (163/163)** | `51.596s` (includes new payload-size guardrail test) |
| Frontend Vitest (`npx vitest run`) | **PASS (10/10)** | `dashboard.test.tsx`, `777ms` |
| Frontend TypeScript (`npx tsc --noEmit`) | **PASS (0 errors)** | Exit code `0` |
| FastAPI Gateway Health (`GET http://127.0.0.1:8088/api/health`) | **PASS (HTTP 200)** | `gateway: "live"`, `orchestrator: "live"`, `memorystore: "live"` |

---

## 13. Critical & Notable Issues

1. **Misleading Historical Benchmark Claim (`22.75x` vs actual `2.6x`):**  
   `RUST_ENGINE_BENCHMARKS.md` reports `22.75x` speedup on `stress_test_10k` based on `py_vs_rust_bench.py`, which runs `tracemalloc` during the timed loop. Uninstrumented speedup is **2.6x** (`5.071 ms` vs `1.951 ms`). Relying on `22.75x` for capacity planning would overestimate throughput gains by ~8x.
2. **Windows Criterion Bench Compilation Failure (`os error 5`):**  
   Running bare `cargo test` or `cargo bench` on Windows currently fails on `clap v4.6.10` with `Access is denied. (os error 5)`, blocking full-target CI/local `cargo test` without `--lib` / `--test engine_tests` filtering.
3. **Payload-Size Guardrails on String-Based PyO3 APIs (Resolved in Pre-v0.2 Hardening):**  
   `analyze_log_lines`, `parse_logs`, `normalize_events`, `deduplicate_events`, and `filter_evidence` now enforce `MAX_PAYLOAD_BYTES = 32 * 1024 * 1024` (32 MiB) in `rust_engine/src/lib.rs`, rejecting oversized inputs with `ValueError` (verified by `test_oversized_payload_rejected_with_value_error`). File-based `analyze_log_file` continues to stream via `BufReader`.

---

## 14. Recommended Fixes

1. **Fix `py_vs_rust_bench.py` & Update `RUST_ENGINE_BENCHMARKS.md` (Priority: High):**  
   Separate `tracemalloc` memory profiling from wall-clock timing loops so Python is not penalized by ~7x allocation-tracking overhead during latency measurements.
2. **Resolve Windows `cargo test` Bench Target Lock (Priority: Medium):**  
   Clean `%USERPROFILE%\.cargo\registry` / AV exclusions or move Criterion bench to a separate workspace/feature so `cargo test` passes across all default targets on Windows.
3. **Add Max-Payload / Line-Length Guardrails in v0.2 (Priority: Low/Medium):**  
   Enforce configurable size limits on `parse_logs` / `analyze_log_lines` inputs before v0.2 introduces parallel Rayon/streaming pipelines.

---

## 15. Final GO / NO-GO for v0.2

**Decision: CONDITIONAL GO for v0.2**

- **Why GO:** Behavioral parity (9/9 fixtures + all edge cases), thread safety (200/200 concurrent calls), native memory stability (+0.06 MB over 1,000 runs), 32 MiB payload-size guardrails, security isolation (zero `unsafe`, zero remediation exports, PrivacyGateway/HMAC/replay intact), and full regression suites (163/163 Python, 10/10 Vitest, `tsc`, live gateway) all pass.
- **Conditions before v0.2 feature work:**
  1. Keep benchmark documentation aligned to uninstrumented **2.3x–5.3x** speedups (completed in `RUST_ENGINE_BENCHMARKS.md`).
  2. Resolve or scope the Windows `clap` `os error 5` issue so CI/local `cargo test` is green without target flags, and validate Linux (`manylinux`) builds on a Linux runner.
  3. Keep `AEGIS_USE_RUST_ENGINE=0` as the safe default until v0.2 soak testing completes.
