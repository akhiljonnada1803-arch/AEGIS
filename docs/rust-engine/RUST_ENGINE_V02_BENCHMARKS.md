# AEGIS Rust Engine v0.2 — Benchmarks (Final Audit)

Executed on Windows (`win_amd64`, Python `3.14.6`, `rustc 1.98.0`, release profile) using identical generated `validations.jsonl` datasets (`100`, `1,000`, `10,000`, `100,000` records).  
**Methodology:** Uninstrumented `time.perf_counter()`, `time.process_time()`, and `psutil.Process().memory_info().rss` — **no `tracemalloc` inside timed loops**.  
**Index Design:** Byte-offset index (`(offset, len)`) with multi-factor freshness validation (`len`, `modified_ns`, file `identity`, and **full-content 64-bit hash** on every lookup).

---

## 1. Python (`read_jsonl_records`) vs. Rust (`Byte-Offset + Full-Content Hash`)

| Records | Mode | Cold Build | P50 (warm) | P95 (warm) | P99 (warm) | CPU Mean (warm) | Throughput | RSS Delta |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `100` | Python | `0.904 ms` | `0.498 ms` | `1.382 ms` | `1.382 ms` | `0.000 ms` | `1,683.1 ops/s` | `+0.13 MB` |
| `100` | **Rust (`ByteOff+H`)** | `0.743 ms` | **`0.175 ms`** | `0.212 ms` | `0.228 ms` | `0.625 ms` | **`5,641.7 ops/s`** | `+0.19 MB` |
| `1,000` | Python | `4.572 ms` | `3.528 ms` | `4.814 ms` | `4.814 ms` | `2.344 ms` | `267.2 ops/s` | `+1.17 MB` |
| `1,000` | **Rust (`ByteOff+H`)** | `3.026 ms` | **`0.233 ms`** | `0.304 ms` | `0.305 ms` | `0.000 ms` | **`4,170.6 ops/s`** | `+0.21 MB` |
| `10,000` | Python | `44.523 ms` | `38.362 ms` | `43.835 ms` | `43.835 ms` | `39.062 ms` | `26.4 ops/s` | `+10.86 MB` |
| `10,000` | **Rust (`ByteOff+H`)** | `23.411 ms` | **`0.878 ms`** | `1.064 ms` | `1.067 ms` | `1.250 ms` | **`1,126.5 ops/s`** | `+3.38 MB` |
| `100,000` | Python | `412.958 ms` | `463.560 ms` | `756.207 ms` | `756.207 ms` | `531.250 ms` | `1.8 ops/s` | `+6.78 MB` |
| `100,000` | **Rust (`ByteOff+H`)** | `441.877 ms` | **`14.725 ms`** | `15.703 ms` | `15.703 ms` | `14.062 ms` | **`69.1 ops/s`** | `+28.64 MB` |

---

## 2. Amortized Read-Heavy, Write-Heavy & Concurrent Workloads (`10,000` Records)

| Workload | Python | Rust (`ByteOff+H`) | Amortized Speedup |
| --- | ---: | ---: | ---: |
| **Read-heavy** (100 queries @ 10k, incl. cold build) | `6,429.76 ms` *(est. from 20q, `64.30 ms/q`)* | **`211.52 ms`** (`2.12 ms/q`) | **30.4x** |
| **Write-heavy** (10 append + lookup cycles @ 10k, 0% cache hit) | `618.45 ms` (`61.84 ms/op`) | **`452.85 ms`** (`45.28 ms/op`) | **1.37x** |
| **Append + Rebuild** (`N = 10,000`) | `44.523 ms` / `38.362 ms` | **`26.655 ms`** | **1.67x** |
| **Append + Rebuild** (`N = 100,000`) | `412.958 ms` / `463.560 ms` | `466.189 ms` | `~0.99x` (parity) |
| **Concurrent 8-thread** (200 queries @ 10k, full-hash verified) | — | **`387.86 ms`** (`516 q/s`) | — |

---

## 3. Memory Optimization Comparison (Initial AST Cache vs. Byte-Offset + Full-Hash Index)

| Metric (`N = 100,000`, `25.84 MB`) | Initial AST Cache (`edge_hash`) | Byte-Offset + Full-Hash Index |
| --- | ---: | ---: |
| **Middle-record tamper + restored `mtime`** | **FAIL (stale data returned)** | **PASS (100% detected)** |
| **RSS Delta** | `+137.33 MB` | **`+28.64 MB` (4.8x reduction)** |
| **Cold Build** | `518.326 ms` | **`441.877 ms`** |
| **Append + Rebuild** | `832.276 ms` | **`466.189 ms` (1.78x faster)** |
| **Warm Lookup P50** | `0.218 ms` *(unsafe)* | **`14.725 ms` (31.5x vs Python, safe)** |
