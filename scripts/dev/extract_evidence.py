import os
import re

def main():
    with open("docs/evidence/step1_20261122T123600Z.txt", "r", encoding="utf-8") as f:
        s1 = f.read()

    with open("docs/evidence/step2_20261122T125901Z.txt", "r", encoding="utf-8") as f:
        s2 = f.read()

    with open("docs/evidence/step3_20261122T123641Z.txt", "r", encoding="utf-8") as f:
        s3 = f.read()

    with open("docs/evidence/step4_20261122T123644Z.txt", "r", encoding="utf-8") as f:
        s4 = f.read()

    # --- Step 1 extract ---
    s1_target = (
        "====================================================================\n"
        "  Incident Response Demo State Reset \n"
        "====================================================================\n"
        "✅ [BACKUP] Backed up memory.json -> C:\\PROJECTS\\Incident Response\\data\\backups\\memory_backup_20261122_180601.json\n"
        "✅ [ARCHIVE] Archived 2 fixes to C:\\PROJECTS\\Incident Response\\data\\backups\\applied_fixes_archive_20261122_180601.jsonl and reset applied_fixes.jsonl\n"
        "✅ [RESTORE] Restored baseline_memory.json (3 synthetic seed records) -> memory.json\n"
        "✅ [MOVED] Moved db_conn_leak/report.md -> C:\\PROJECTS\\Incident Response\\data\\backups\\reports_20261122_180601\\db_conn_leak\\report.md\n"
        "✅ [MOVED] Moved db_conn_leak_repeat/report.md -> C:\\PROJECTS\\Incident Response\\data\\backups\\reports_20261122_180601\\db_conn_leak_repeat\\report.md\n\n"
        "[DONE] Demo state reset completed successfully."
    )
    assert s1_target in s1, "Step 1 target not found in s1"

    # --- Step 2 Run 1 extract ---
    box1_start = s2.find("╔════════════════════════════════════════════════════════════════════════╗\n║  🔴 APPROVAL CHECKPOINT — IR-001")
    box1_end = s2.find("[OK] Final Incident Report written to data\\incidents\\db_conn_leak\\report.md") + len("[OK] Final Incident Report written to data\\incidents\\db_conn_leak\\report.md")
    r1_excerpt = s2[box1_start:box1_end].strip()

    # --- Step 2 Run 2 extract ---
    idx_run2 = s2.find("--- [Run 2/2: Recurrent Incident (db_conn_leak_repeat)] ---")
    s2_run2 = s2[idx_run2:]
    box2_start = s2_run2.find("╔════════════════════════════════════════════════════════════════════════╗\n║  🔴 APPROVAL CHECKPOINT — IR-002")
    box2_end = s2_run2.find("[OK] Final Incident Report written to data\\incidents\\db_conn_leak_repeat\\report.md") + len("[OK] Final Incident Report written to data\\incidents\\db_conn_leak_repeat\\report.md")
    r2_box = s2_run2[box2_start:box2_end].strip()

    recall_start = s2_run2.find("[orchestrator] Memory recall: Matched historical incident IR-001 (revert_config)")
    actions_start = s2_run2.find("── ACTIONS TAKEN & APPROVAL ────────────────────────────────────────")
    actions_end = s2_run2.find("── Generic recommendations")
    r2_actions = s2_run2[actions_start:actions_end].strip()

    r2_excerpt = (
        r2_box + "\n\n"
        "── TIMELINE & ACTIONS EXCERPT ──────────────────────────────────────\n"
        "  [orchestrator] Memory recall: Matched historical incident IR-001 (revert_config)\n\n"
        + r2_actions
    )

    # --- Step 3 extract ---
    s3_json_start = s3.find("{\n  \"success\": true,")
    s3_adv_end = s3.find("validate_proposal returned status=failed (advisory); the human gate is the hard control") + len("validate_proposal returned status=failed (advisory); the human gate is the hard control")
    s3_excerpt = s3[s3_json_start:s3_adv_end].strip()

    # --- Step 4 extract ---
    s4_start = s4.find("HTTP/1.1 401 Unauthorized")
    s4_end = s4.find("{\"error\": \"Unauthorized: invalid or missing bearer token\"}") + len("{\"error\": \"Unauthorized: invalid or missing bearer token\"}")
    s4_excerpt = s4[s4_start:s4_end].strip()

    print("Extracted all blocks successfully.")

    # 1. Update docs/DEMO.md
    with open("docs/DEMO.md", "r", encoding="utf-8") as f:
        demo_content = f.read()

    # Replace Step 1 block in DEMO.md
    demo_step1_pat = r"### Step 1: Reset State \(LLM-Free\)\n- \*\*Command:\*\* `powershell -ExecutionPolicy Bypass -File scripts\\demo\\run_demo\.ps1 -Step 1`\n- \*\*Actual Output:\*\*\n  ```text\n.*?\n  ```"
    demo_step1_replacement = (
        "### Step 1: Reset State (LLM-Free)\n"
        "- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\\demo\\run_demo.ps1 -Step 1`\n"
        "- **Actual Output:**\n"
        "  ```text\n"
        + "\n".join("  " + l for l in s1_target.splitlines())
        + "\n  ```"
    )
    demo_content = re.sub(demo_step1_pat, lambda m: demo_step1_replacement, demo_content, flags=re.DOTALL)

    # Replace Step 2 block in DEMO.md
    demo_step2_pat = r"### Step 2: Python Memory Story \(LLM-Free\)\n- \*\*Command:\*\* `powershell -ExecutionPolicy Bypass -File scripts\\demo\\run_demo\.ps1 -Step 2`\n- \*\*Actual Output Excerpts:\*\*\n  - Run 1 \(`db_conn_leak`\):\n    ```text\n.*?\n    ```\n  - Run 2 \(`db_conn_leak_repeat`\):\n    ```text\n.*?\n    ```"
    demo_step2_replacement = (
        "### Step 2: Python Memory Story (LLM-Free)\n"
        "- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\\demo\\run_demo.ps1 -Step 2`\n"
        "- **Actual Output Excerpts:**\n"
        "  - Run 1 (`db_conn_leak`):\n"
        "    ```text\n"
        + "\n".join("    " + l for l in r1_excerpt.splitlines())
        + "\n    ```\n"
        "  - Run 2 (`db_conn_leak_repeat`):\n"
        "    ```text\n"
        + "\n".join("    " + l for l in r2_excerpt.splitlines())
        + "\n    ```"
    )
    demo_content = re.sub(demo_step2_pat, lambda m: demo_step2_replacement, demo_content, flags=re.DOTALL)

    # Replace Step 3 block in DEMO.md
    demo_step3_pat = r"### Step 3: Scripted Deterministic Guardrail Demo \(LLM-Free\)\n- \*\*Command:\*\* `powershell -ExecutionPolicy Bypass -File scripts\\demo\\run_demo\.ps1 -Step 3`\n- \*\*Actual Output:\*\*\n  - Direct call to `validate_proposal\('IR-005', 'revert_config', 'checkout-api', 'CFG-218'\)`:\n    ```json\n.*?\n    ```\n  - Timing check: the change preceded the first error by 4955 s \(about 83 minutes\), which violates the allowable 600 s causality window\."
    demo_step3_replacement = (
        "### Step 3: Scripted Deterministic Guardrail Demo (LLM-Free)\n"
        "- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\\demo\\run_demo.ps1 -Step 3`\n"
        "- **Actual Output:**\n"
        "  - Direct call to `validate_proposal('IR-005', 'revert_config', 'checkout-api', 'CFG-218')`:\n"
        "    ```json\n"
        + "\n".join("    " + l for l in s3_excerpt.splitlines())
        + "\n    ```\n"
        "  - Timing check: the change preceded the first error by 4955 s (about 83 minutes), which violates the allowable 600 s causality window."
    )
    demo_content = re.sub(demo_step3_pat, lambda m: demo_step3_replacement, demo_content, flags=re.DOTALL)

    # Replace Step 4 block in DEMO.md
    demo_step4_pat = r"### Step 4: Security Defense — Port 8792 Token Bypass \(LLM-Free\)\n- \*\*Command:\*\* `powershell -ExecutionPolicy Bypass -File scripts\\demo\\run_demo\.ps1 -Step 4`\n- \*\*Actual Output:\*\*\n  - `curl\.exe -s -i http://127\.0\.0\.1:8792/sse`\n  - Returns:\n    ```http\n.*?\n    ```"
    demo_step4_replacement = (
        "### Step 4: Security Defense — Port 8792 Token Bypass (LLM-Free)\n"
        "- **Command:** `powershell -ExecutionPolicy Bypass -File scripts\\demo\\run_demo.ps1 -Step 4`\n"
        "- **Actual Output:**\n"
        "  - `curl.exe -s -i http://127.0.0.1:8792/sse`\n"
        "  - Returns:\n"
        "    ```http\n"
        + "\n".join("    " + l for l in s4_excerpt.splitlines())
        + "\n    ```"
    )
    demo_content = re.sub(demo_step4_pat, lambda m: demo_step4_replacement, demo_content, flags=re.DOTALL)

    # Update narration in DEMO.md table line 14:
    old_talk = r"\*\"Notice that our core Python pipeline runs 100% locally with zero cloud API consumption\. In run 1, registration-api experiences a connection pool leak\. The agent investigates, plans a fix, and stores approver preferences\. In run 2, when the issue recurs, the agent recalls past memory and retrieves past constraints\.\"\*"
    new_talk = r'*"Notice that our core Python pipeline runs 100% locally with zero cloud API consumption. In run 1, registration-api experiences a connection pool leak. The agent investigates, plans a fix, and stores the scripted approver\'s preferences. In run 2, when the issue recurs, the agent recalls past memory and retrieves past constraints."*'
    demo_content = re.sub(old_talk, lambda m: new_talk, demo_content)

    with open("docs/DEMO.md", "w", encoding="utf-8") as f:
        f.write(demo_content)
    print("Updated docs/DEMO.md programmatically.")

    # 2. Update docs/RECORDING.md
    with open("docs/RECORDING.md", "r", encoding="utf-8") as f:
        rec_content = f.read()

    # Shot 1
    rec_s1_pat = r"- \*\*Visual\*\*: Terminal displays actual output:\n  ```text\n.*?\n  ```"
    rec_s1_replacement = (
        "- **Visual**: Terminal displays actual output:\n"
        "  ```text\n"
        + "\n".join("  " + l for l in s1_target.splitlines())
        + "\n  ```"
    )
    rec_content = re.sub(rec_s1_pat, lambda m: rec_s1_replacement, rec_content, flags=re.DOTALL)

    # Shot 2
    rec_s2_pat = r"- \*\*Visual\*\*:\n  - \*\*Run 1 \(`db_conn_leak`\)\*\*:\n    ```text\n.*?\n    ```\n  - \*\*Run 2 \(`db_conn_leak_repeat`\)\*\*:\n    ```text\n.*?\n    ```"
    rec_s2_replacement = (
        "- **Visual**:\n"
        "  - **Run 1 (`db_conn_leak`)**:\n"
        "    ```text\n"
        + "\n".join("    " + l for l in r1_excerpt.splitlines())
        + "\n    ```\n"
        "  - **Run 2 (`db_conn_leak_repeat`)**:\n"
        "    ```text\n"
        + "\n".join("    " + l for l in r2_excerpt.splitlines())
        + "\n    ```"
    )
    rec_content = re.sub(rec_s2_pat, lambda m: rec_s2_replacement, rec_content, flags=re.DOTALL)

    # Update Shot 2 narration in RECORDING.md
    old_rec_narration = r">\s*\*[^\n]*Experience accumulates through memory[^\n]*"
    new_rec_narration = r'> *"Experience accumulates through memory. On the first incident, the scripted approver approved a connection pool fix with a rolling restart note. When a repeat leak hits, the agent recalls the earlier approver preference, adapts its proposal, and verifies recovery."*'
    rec_content = re.sub(old_rec_narration, lambda m: new_rec_narration, rec_content)

    # Shot 3
    rec_s3_pat = r"- Terminal displays actual JSON output with `\"status\": \"failed\"` and exact `failed_reasons`:\n    ```json\n.*?\n    ```"
    rec_s3_replacement = (
        "- Terminal displays actual JSON output with `\"status\": \"failed\"` and exact `failed_reasons`:\n"
        "    ```json\n"
        + "\n".join("    " + l for l in s3_excerpt.splitlines())
        + "\n    ```"
    )
    rec_content = re.sub(rec_s3_pat, lambda m: rec_s3_replacement, rec_content, flags=re.DOTALL)

    with open("docs/RECORDING.md", "w", encoding="utf-8") as f:
        f.write(rec_content)
    print("Updated docs/RECORDING.md programmatically.")

if __name__ == "__main__":
    main()
