# Developer Verification & Diagnostic Scripts

This directory contains development and diagnostic utilities for verifying the TrueForge agent harness, MCP servers, and human approval gate integration.

---

## Scripts

### 1. `dump_transcript.py`
Retrieves and prints the complete turn and event transcript for a given TrueForge session.
```powershell
python scripts/dev/dump_transcript.py <session_id>
```
If no `<session_id>` is provided, defaults to the most recent test session.

### 2. `run_stability.py`
Automates stability and repeatability testing by running sequential approval and rejection cycles.
```powershell
python scripts/dev/run_stability.py --approve-runs 5 --reject-runs 3 --scenario bad_deploy --pacing 45
```
**Features:**
- Configurable inter-run pacing (`--pacing <seconds>`, default: 45s) to stay within LLM rate limits (15 RPM).
- Parses and verifies tool call order, remediation action, target service, change ID, and `applied_fixes.jsonl` deltas.
- Emits a structured `stability_results.json` log and markdown summary table.

### 3. `test_direct_sse.py`
Verifies Layer 2 defense boundaries by attempting to call `apply_fix` directly over SSE on `http://127.0.0.1:8792/sse` without passing through TrueForge's human gate.
```powershell
# Unauthenticated direct bypass test
python scripts/dev/test_direct_sse.py

# Direct test with Bearer token
python scripts/dev/test_direct_sse.py <secret_token>
```

