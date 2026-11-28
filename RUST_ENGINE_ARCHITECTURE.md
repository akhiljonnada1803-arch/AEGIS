# AEGIS Rust Engine v0.1 — Architecture

## 1. Design Principle

**Python for AI intelligence and orchestration. Rust for high-performance processing and systems infrastructure.**

`aegis_rust_engine` (`rust_engine/`) is an isolated, reversible, zero-unsafe Rust processing crate compiled as a PyO3 `abi3-py312` Python extension (`cdylib` + `rlib`) and gated behind `AEGIS_USE_RUST_ENGINE` (default `"0"`).

---

## 2. Crate Structure (`rust_engine/`)

```
rust_engine/
  Cargo.toml                       # aegis_rust_engine v0.1.0 (serde, serde_json, optional pyo3 0.27, criterion 0.5)
  pyproject.toml                   # maturin >=1.7,<2.0 build configuration
  README.md
  src/
    lib.rs                         # Module exports + #[pymodule] aegis_rust_engine bindings
    log_parser.rs                  # Structured JSONL + AEGIS text parser (explicit malformed record list)
    normalizer.rs                  # Severity normalization preserving original timestamps & timezones
    deduplicator.rs                # Deterministic order-preserving event deduplication
    evidence_filter.rs             # Streaming log pattern aggregator (exact parity with agents/log_analyst.py)
  tests/
    engine_tests.rs                # Rust unit & edge-case tests (6/6)
  benches/
    log_processing_bench.rs        # Criterion microbenchmarks on stress_test_10k
    py_vs_rust_bench.py            # Python-vs-Rust wall-clock, CPU, P50/P95/P99 & tracemalloc benchmark
```

---

## 3. Architectural Boundaries & Invariants

- **Unchanged components:** `gateway/app.py`, `agents/orchestrator.py`, `agents/evidence_fusion.py`, `security/privacy_gateway.py`, `apply_fix_server.py`, `storage/*`, and `frontend/*` remain completely untouched.
- **No async / Tokio:** All workloads are synchronous, CPU/IO-bound batch file scans; no Tokio runtime or background threads are spawned inside Rust.
- **No `unsafe` Rust:** `#![forbid(unsafe_code)]`-clean pure safe Rust.
- **Boundary crossings:** `analyze_log_file(log_path)` passes only a file path string across the Python/Rust boundary and returns a single `LogFindings`-compatible Python `dict`, avoiding per-line Python/Rust crossings.

