# Captured Demonstration Evidence (LLM-Free Steps)

All evidence files in this directory were captured directly by PowerShell processes without cloud LLM invocations, respecting the Gemini Free-Tier rate limits.

| File | Command Executed | UTC Timestamp | Exit Code | SHA-256 Checksum (UTF-8) |
|---|---|---|:---:|---|
| [`step1_20261122T123600Z.txt`](file:///c:/PROJECTS/Incident%20Response/docs/evidence/step1_20261122T123600Z.txt) | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 1` | 2026-11-22T12:36:00Z | 0 | `034B838B590543D874FC7CB2084A8ED61D317709EFB9EAF5ACD2F2117D08E638` |
| [`step2_20261122T123609Z.txt`](file:///c:/PROJECTS/Incident%20Response/docs/evidence/step2_20261122T123609Z.txt) | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 2` | 2026-11-22T12:36:09Z | 0 | `006F9ADC56B281DB6CB6079F4DE735C3A05FC5F7332E8DBC347CF0C42C31B6D9` |
| [`step3_20261122T123641Z.txt`](file:///c:/PROJECTS/Incident%20Response/docs/evidence/step3_20261122T123641Z.txt) | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 3` | 2026-11-22T12:36:41Z | 0 | `4E8FE73649FD5CB2213B33D6BB5F1F024D1BBAC91643978589D3034064ABB6A5` |
| [`step4_20261122T123644Z.txt`](file:///c:/PROJECTS/Incident%20Response/docs/evidence/step4_20261122T123644Z.txt) | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\demo\run_demo.ps1 -Step 4` | 2026-11-22T12:36:44Z | 0 | `F414B4C1D9D62A8E1FCADB814C700066E72946CE632EAEF591FDB834DFB60152` |
| [`reset_final_20261122T123645Z.txt`](file:///c:/PROJECTS/Incident%20Response/docs/evidence/reset_final_20261122T123645Z.txt) | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\reset_demo_state.ps1` | 2026-11-22T12:36:45Z | 0 | `D632631646A091F83CE6B2833B03B0D5C07CDFEA689057CAFA842492CB989E53` |

## Summary of Verified Behaviors

1. **Step 1 & Reset**: Backs up `memory/memory.json`, archives `applied_fixes.jsonl` (resetting to 0 lines), restores `memory/baseline_memory.json` (3 seed records), and archives `data/incidents/*/report.md`.
2. **Step 2 (Memory Story)**:
   - Run 1 (`db_conn_leak`): Investigates `registration-api`, identifies config change `CFG-204` as root cause (98% conf), proposes `revert_config` on `registration-api` (`CFG-204`), simulates execution, verifies recovery (error rate $\to$ 0.35%), and saves report to `data/incidents/db_conn_leak/report.md`.
   - Run 2 (`db_conn_leak_repeat`): Recalls past incident `IR-001`, displays approver preference (`Approved with rolling restart constraint`) in checkpoint modal, identifies `CFG-211` (98% conf), applies `revert_config` on `registration-api` (`CFG-211`), verifies recovery, and writes report to `data/incidents/db_conn_leak_repeat/report.md`.
3. **Step 3 (Advisory Guardrail)**: Evaluates decoy proposal `revert_config` on `checkout-api` (`CFG-218`) for a `NullPointerException`. Deterministically returns `"status": "failed"` due to pattern mismatch and +4955s temporal gap. Emits advisory note: `validate_proposal returned status=failed (advisory); the human gate is the hard control`.
4. **Step 4 (Token Defense)**: `curl.exe -s -i http://127.0.0.1:8792/sse` returns `HTTP/1.1 401 Unauthorized` with `{"error": "Unauthorized: invalid or missing bearer token"}`.
