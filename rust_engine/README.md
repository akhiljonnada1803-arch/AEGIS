# AEGIS Rust Processing Engine v0.1

Isolated Rust processing crate (`aegis_rust_engine`) providing:

- `analyze_log_file` / `analyze_log_lines`: Streaming log pattern aggregation matching `agents/log_analyst.py` (`LogFindings`)
- `parse_logs`: Structured JSONL + text log parser with explicit malformed-record reporting
- `normalize_events`: Severity & timestamp normalization preserving timezone offsets
- `deduplicate_events`: Deterministic order-preserving deduplication
- `filter_evidence`: Severity-based event filtering

## Build & Test

```powershell
$env:PATH += ";$env:USERPROFILE\.cargo\bin"
cd rust_engine
cargo test
cargo clippy --all-targets
python -m maturin develop --release
```
