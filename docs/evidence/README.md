# Captured Demonstration Evidence (LLM-Free Steps)

All evidence files in this directory were captured directly by PowerShell processes without cloud LLM invocations, respecting the Gemini Free-Tier rate limits.

> **Encoding & Checksum Methodology**:
> When Windows PowerShell 5.1 redirects output via `Tee-Object`, it encodes files in UTF-16 Little Endian (`utf-16le`) with byte order mark `0xFF 0xFE`. To ensure standard cross-platform readability, all raw captured logs were converted to standard UTF-8 (without BOM) using Python (`codecs.open(..., 'r', 'utf-16')` $\to$ `open(..., 'w', 'utf-8')`).
> Checksums were computed using standard SHA-256 (`hashlib.sha256(open(path, 'rb').read()).hexdigest().upper()`) over the final UTF-8 byte streams.

| File | Command Executed | UTC Timestamp | Exit Code | SHA-256 Checksum (UTF-8) |
|---|---|---|:---:|---|
| [`step1_20261122T123600Z.txt`](file:///c:/PROJECTS/Incident%20Response/docs/evidence/step1_20261122T123600Z.txt) | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 1` | 2026-11-22T12:36:00Z | 0 | `034B838B590543D874FC7CB2084A8ED61D317709EFB9EAF5ACD2F2117D08E638` |
| [`step2_20261122T125901Z.txt`](file:///c:/PROJECTS/Incident%20Response/docs/evidence/step2_20261122T125901Z.txt) | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 2` | 2026-11-22T12:59:01Z | 0 | `D465F057C3AA69EFB09C99E7BFC9463F7AD2023947D8735D9F64754DD6E849F6` |
| [`step3_20261122T123641Z.txt`](file:///c:/PROJECTS/Incident%20Response/docs/evidence/step3_20261122T123641Z.txt) | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 3` | 2026-11-22T12:36:41Z | 0 | `4E8FE73649FD5CB2213B33D6BB5F1F024D1BBAC91643978589D3034064ABB6A5` |
| [`step4_20261122T123644Z.txt`](file:///c:/PROJECTS/Incident%20Response/docs/evidence/step4_20261122T123644Z.txt) | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 4` | 2026-11-22T12:36:44Z | 0 | `F414B4C1D9D62A8E1FCADB814C700066E72946CE632EAEF591FDB834DFB60152` |
| [`reset_final_20261122T123645Z.txt`](file:///c:/PROJECTS/Incident%20Response/docs/evidence/reset_final_20261122T123645Z.txt) | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\reset_demo_state.ps1` | 2026-11-22T12:36:45Z | 0 | `D632631646A091F83CE6B2833B03B0D5C07CDFEA689057CAFA842492CB989E53` |

## Summary of Verified Behaviors

1. **Step 1 & Reset**: Backs up `memory/memory.json`, archives `applied_fixes.jsonl` (resetting to 0 lines), restores `memory/baseline_memory.json` (3 seed records), and archives `data/incidents/*/report.md`.
2. **Step 2 (Memory Story - Phase 8e Polish)**:
   - **Run 1 (`db_conn_leak`) - True Cold Run**: Evaluates incident against baseline seeds. Because baseline seeds use distinct failure families (`tls_cert_expired`, `disk_space_exhaustion`, `jwt_signature_mismatch`), query score is 0.0000 (< 0.45 threshold). Checkpoint panel displays **NO memory line**. Proposes `revert_config` on `registration-api` (`CFG-204`) in an untruncated, fully-aligned box. Simulates execution, logs Risk (`MEDIUM`), Blast Radius (`Brief connection reset on target service (~2-5 seconds transient interruption)`), and Rollback Plan (`Re-apply previous configuration if reversion causes unintended regressions`), verifies recovery, and stores `IR-001` in memory.
   - **Run 2 (`db_conn_leak_repeat`) - Warm Run**: Matches `IR-001` with score 0.8889. Checkpoint modal recalls approver preference: `Memory: Approver previously preferred: 'Approved with rolling restart constraint'` wrapped cleanly in the aligned box. Executes `revert_config` on `CFG-211`, logs risk/blast/rollback plan, verifies recovery, and closes incident.
3. **Step 3 (Advisory Guardrail)**: Evaluates decoy proposal `revert_config` on `checkout-api` (`CFG-218`) for a `NullPointerException`. Deterministically returns `"status": "failed"` due to pattern mismatch and +4955s temporal gap. Emits advisory note: `validate_proposal returned status=failed (advisory); the human gate is the hard control`.
4. **Step 4 (Token Defense)**: `curl.exe -s -i http://127.0.0.1:8792/sse` returns `HTTP/1.1 401 Unauthorized` with `{"error": "Unauthorized: invalid or missing bearer token"}`.
