"""Reproducible Python vs Rust benchmark across all 9 AEGIS incident fixtures."""

from __future__ import annotations

import os
import statistics
import sys
import time
import tracemalloc
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from agents.log_analyst import analyze_logs  # noqa: E402


def bench(fn, iters: int = 30) -> dict:
    times_ms = []
    cpu_ms = []
    tracemalloc.start()
    for _ in range(iters):
        t0 = time.perf_counter()
        c0 = time.process_time()
        fn()
        cpu_ms.append((time.process_time() - c0) * 1000.0)
        times_ms.append((time.perf_counter() - t0) * 1000.0)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    s = sorted(times_ms)
    return {
        "total_ms": sum(times_ms),
        "mean_ms": statistics.mean(times_ms),
        "cpu_ms": statistics.mean(cpu_ms),
        "p50_ms": s[int(0.50 * len(s))],
        "p95_ms": s[min(len(s) - 1, int(0.95 * len(s)))],
        "p99_ms": s[min(len(s) - 1, int(0.99 * len(s)))],
        "peak_py_kb": peak / 1024.0,
    }


def main() -> None:
    fixtures = sorted((ROOT_DIR / "data" / "incidents").glob("*/app.log"))
    for f in fixtures:
        lines = sum(1 for _ in f.open(encoding="utf-8"))
        iters = 30 if lines < 2000 else 20
        os.environ["AEGIS_USE_RUST_ENGINE"] = "0"
        py_m = bench(lambda p=str(f): analyze_logs(p), iters=iters)
        os.environ["AEGIS_USE_RUST_ENGINE"] = "1"
        rs_m = bench(lambda p=str(f): analyze_logs(p), iters=iters)

        speedup = py_m["mean_ms"] / rs_m["mean_ms"] if rs_m["mean_ms"] > 0 else 0.0
        py_eps = (lines / (py_m["mean_ms"] / 1000.0)) if py_m["mean_ms"] > 0 else 0.0
        rs_eps = (lines / (rs_m["mean_ms"] / 1000.0)) if rs_m["mean_ms"] > 0 else 0.0
        print(
            f"{f.parent.name:20s} | lines={lines:5d} | "
            f"PY mean={py_m['mean_ms']:6.3f}ms p50={py_m['p50_ms']:6.3f} p95={py_m['p95_ms']:6.3f} p99={py_m['p99_ms']:6.3f} cpu={py_m['cpu_ms']:6.3f}ms eps={py_eps:9.0f} pyPeakKB={py_m['peak_py_kb']:6.1f} | "
            f"RS mean={rs_m['mean_ms']:6.3f}ms p50={rs_m['p50_ms']:6.3f} p95={rs_m['p95_ms']:6.3f} p99={rs_m['p99_ms']:6.3f} cpu={rs_m['cpu_ms']:6.3f}ms eps={rs_eps:9.0f} pyPeakKB={rs_m['peak_py_kb']:6.1f} | "
            f"speedup={speedup:.2f}x"
        )


if __name__ == "__main__":
    main()

