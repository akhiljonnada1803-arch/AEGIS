# AEGIS Rust Engine v0.1 — Benchmarks

All benchmarks were executed on the actual local workstation (Windows `win_amd64`, Python `3.14.6`, `rustc 1.98.0`, release profile) against all **9** real AEGIS incident fixtures in `data/incidents/*/app.log`.

---

## 1. Uninstrumented Wall-Clock Benchmark (Authoritative Baseline)

Measured with `time.perf_counter()` without `tracemalloc` active during the timed loop (50 runs per fixture, 10 runs for `stress_test_10k`, 3 warmup runs):

| Fixture | Lines | Python Mean (ms) | Python P95 (ms) | Rust Mean (ms) | Rust P95 (ms) | Actual Speedup |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `Apache` | 150 | 0.633 | 0.933 | 0.184 | 0.241 | **3.4x** |
| `bad_deploy` | 134 | 0.442 | 0.654 | 0.099 | 0.165 | **4.5x** |
| `db_conn_leak` | 231 | 0.869 | 1.456 | 0.227 | 0.364 | **3.8x** |
| `db_conn_leak_repeat` | 104 | 0.442 | 0.531 | 0.118 | 0.149 | **3.7x** |
| `decoy_deploy` | 14 | 0.188 | 0.328 | 0.046 | 0.063 | **4.1x** |
| `memory_leak` | 122 | 0.567 | 0.802 | 0.108 | 0.131 | **5.3x** |
| `retry_path` | 13 | 0.178 | 0.346 | 0.055 | 0.080 | **3.3x** |
| `SSH` | 150 | 0.683 | 1.023 | 0.293 | 0.437 | **2.3x** |
| `stress_test_10k` (1.19 MB) | 10,500 | 5.071 | 5.900 | 1.951 | 2.825 | **2.6x** |

- **Real-world speedup range:** **2.3x – 5.3x** across all 9 fixtures (**2.6x** on `stress_test_10k`).

---

## 2. Note on Earlier `22.75x` / `18.93x` `py_vs_rust_bench.py` Numbers (Instrumentation Artifact)

Earlier runs of `rust_engine/benches/py_vs_rust_bench.py` reported `22.75x` (and `18.93x` on re-run: Python `36.629 ms` vs Rust `1.935 ms`) on `stress_test_10k`.  
**That speedup was a `tracemalloc` instrumentation artifact:** `py_vs_rust_bench.py` enables `tracemalloc.start()` during the timed Python loop, which instruments every Python line/match object allocation (~7x slowdown on Python), while native Rust allocations bypass `tracemalloc`. Do **not** use the instrumented `22.75x` figure for capacity planning; use the uninstrumented **2.6x** (`stress_test_10k`) / **2.3x–5.3x** baseline in Section 1.

---

## 3. Criterion Pure-Rust Benchmarks & Windows Limitation

Historical Criterion (`cargo bench --bench log_processing_bench`) run:
- `analyze_log_file_stress_test_10k`: **1.6270 ms** mean (100 samples)
- `parse_logs_stress_test_10k`: **4.9188 ms** mean (100 samples)

**Windows Limitation:** During the v0.1 production-readiness audit, clean `cargo test` / `cargo bench` (including Criterion) failed on Windows due to `clap v4.6.10` (a Criterion dependency) hitting `Access is denied. (os error 5)`. Core library targets (`cargo check`, `cargo clippy --lib -- -D warnings`, `cargo test --lib`, `cargo test --test engine_tests`, and `python -m maturin build --release`) are unaffected and pass cleanly.

---

## 4. Native Memory (`psutil` RSS)

Measured with `psutil.Process().memory_info().rss` (capturing native Rust + Python RSS, unlike `tracemalloc`):
- **1,000 consecutive iterations** on `db_conn_leak/app.log`: `22.48 MB` → `22.54 MB` (**+0.06 MB** delta)
- **20 consecutive iterations** on `stress_test_10k/app.log`: `23.69 MB` → `23.69 MB` (**+0.00 MB** delta)
