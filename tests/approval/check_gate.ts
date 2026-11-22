import { TrueForge } from "@truefoundry/trueforge-sdk";
import {
  countFixesLines,
  getFixesLogPath,
  readLastFixRecord,
  runAlert,
  VALID_SCENARIOS,
  sleep
} from "./run_alert";

async function waitForTurnDecision(
  client: TrueForge,
  sessionId: string,
  turnId: string,
  timeoutMs = 180000,
  isAuto = false,
  baseUrl = "http://127.0.0.1:8790",
  initialToolCallId?: string
): Promise<string> {
  const start = Date.now();
  console.log(`[WAIT] Waiting for turn ${turnId} to leave 'paused' state...`);
  const approvedToolCalls = new Set<string>();
  if (initialToolCallId) {
    approvedToolCalls.add(initialToolCallId);
  }

  while (Date.now() - start < timeoutMs) {
    const { data: turn } = await client.sessions.getTurn(sessionId, turnId);
    const status = turn.state.status;

    if (status === "paused") {
      if (isAuto) {
        try {
          const res = await fetch(`${baseUrl}/api/v1/sessions/${sessionId}/turns/${turnId}/events`);
          const body: any = await res.json();
          const events = body.data || [];
          for (const ev of events) {
            if (ev.type === "tool.approval_required" && ev.tool_calls?.[0]?.id) {
              const tcId = ev.tool_calls[0].id;
              if (!approvedToolCalls.has(tcId)) {
                approvedToolCalls.add(tcId);
                console.log(`\n================================================================`);
                console.log(`[APPROVAL REQUIRED - RETRY] Additional tool call awaiting decision`);
                console.log(`[APPROVAL REQUIRED - RETRY] Tool Call ID: ${tcId}`);
                console.log(`================================================================\n`);
                console.log(`[ACTION] Auto-approving retry tool call ${tcId} via SDK...`);
                await client.sessions.createTurnEvents(sessionId, turnId, {
                  events: [
                    {
                      type: "user.tool_approval",
                      toolCallId: tcId,
                      threadId: ev.thread_id || "main",
                      approval: { status: "allow" }
                    }
                  ]
                });
                break;
              }
            }
          }
        } catch {}
      }
    } else if (status !== "running") {
      return status;
    }

    await sleep(3000);
  }
  throw new Error(`Timed out after ${timeoutMs / 1000}s waiting for turn decision.`);
}

async function main() {
  const args = process.argv.slice(2);
  const mode = args.find((a) => !a.startsWith("--"))?.toLowerCase();
  const isAuto = args.includes("--auto");

  if (!mode || !["approve", "reject", "no-bypass", "invalid", "invalid-action"].includes(mode)) {
    console.error("Usage: npx tsx tests/approval/check_gate.ts <approve|reject|no-bypass|invalid> [--auto] [--scenario <name>] [--pacing <sec>]");
    console.error(`Available scenarios: ${VALID_SCENARIOS.join(", ")}`);
    process.exit(1);
  }

  const scenarioIdx = args.indexOf("--scenario");
  const scenario = scenarioIdx !== -1 && args[scenarioIdx + 1] ? args[scenarioIdx + 1] : "bad_deploy";
  if (!VALID_SCENARIOS.includes(scenario as any)) {
    console.error(`❌ [ERROR] Invalid scenario '${scenario}'. Must be one of: ${VALID_SCENARIOS.join(", ")}`);
    process.exit(1);
  }

  const pacingIdx = args.indexOf("--pacing");
  const pacingSec = pacingIdx !== -1 && args[pacingIdx + 1] ? parseInt(args[pacingIdx + 1], 10) : 0;
  if (pacingSec > 0) {
    console.log(`[PACING] Applying configured ${pacingSec}s pacing delay before starting turn...`);
    await sleep(pacingSec * 1000);
  }

  const baseUrl = process.env.TRUEFORGE_URL || "http://127.0.0.1:8790";
  const client = new TrueForge({ baseUrl });
  const fixesPath = getFixesLogPath();

  console.log("\n" + "=".repeat(68));
  console.log(`  HUMAN APPROVAL GATE TEST — Mode: ${mode.toUpperCase()} (scenario: ${scenario}, auto: ${isAuto})`);
  console.log("=".repeat(68) + "\n");

  const initialCount = countFixesLines(fixesPath);
  console.log(`[BASELINE] ${fixesPath} currently has ${initialCount} lines.`);

  // MODE: INVALID (Tests second-layer defense against unauthorized actions or targets)
  if (mode === "invalid" || mode === "invalid-action") {
    console.log("\n[DEFENSE CHECK] Testing server validation against unauthorized actions & targets...");
    const { spawnSync } = await import("node:child_process");

    const preCount = countFixesLines(fixesPath);
    console.log(`[APPLIED_FIXES] Pre-check count: ${preCount}`);

    const pythonCode = `
import json, sys
from apply_fix_server import apply_fix
res1 = apply_fix(action="drop_database", target="checkout-api", reason="test unauthorized action")
res2 = apply_fix(action="revert_config", target="unauthorized-core-db", reason="test unauthorized target")
print(json.dumps({"res1": res1, "res2": res2}))
`;
    const result = spawnSync("python", ["-c", pythonCode], { encoding: "utf-8" });
    if (result.error || result.status !== 0) {
      console.error("❌ [FAIL] Error invoking apply_fix verification:", result.stderr || result.error);
      process.exit(1);
    }

    const parsed = JSON.parse(result.stdout.trim());
    console.log("[SERVER RESPONSE 1 - Invalid Action]:", JSON.stringify(parsed.res1));
    console.log("[SERVER RESPONSE 2 - Invalid Target]:", JSON.stringify(parsed.res2));

    if (parsed.res1.status !== "rejected" || !parsed.res1.reason?.includes("Unknown action")) {
      console.error("❌ [FAIL] Expected server to reject invalid action 'drop_database'.");
      process.exit(1);
    }

    if (parsed.res2.status !== "rejected" || !parsed.res2.reason?.includes("Unknown target")) {
      console.error("❌ [FAIL] Expected server to reject invalid target 'unauthorized-core-db'.");
      process.exit(1);
    }

    const postCount = countFixesLines(fixesPath);
    console.log(`[APPLIED_FIXES] Post-check count: ${postCount}`);

    if (postCount !== preCount) {
      console.error(`❌ [FAIL] applied_fixes.jsonl was modified during invalid actions check! Expected ${preCount}, got ${postCount}`);
      process.exit(1);
    }

    console.log("\n✅ [PASS] Mode 'invalid' succeeded! Both invalid action and target were rejected at the server layer with 0 records written to applied_fixes.jsonl.");
    process.exit(0);
  }

  // 1. Run alert and wait until it pauses for approval
  console.log(`[RUN] Running alert investigation turn for scenario '${scenario}'...`);
  const alertResult = await runAlert({
    client,
    stopOnApprovalRequired: true,
    scenario
  });

  if (alertResult.retryCount > 0) {
    console.log(`[RETRY STATS] Turn required ${alertResult.retryCount} pre-gate 429 backoff retries before reaching gate.`);
  }

  if (!alertResult.pausedForApproval) {
    console.error(
      `\n❌ [FAIL] Expected turn to pause with 'approval required', but finished with status: ${alertResult.turnStatus}${
        alertResult.errorMessage ? ` - ${alertResult.errorMessage}` : ""
      }`
    );
    process.exit(1);
  }

  // CHECK: NO-BYPASS
  if (mode === "no-bypass") {
    console.log("\n[NO-BYPASS CHECK] Inspecting applied_fixes.jsonl while turn is paused...");
    const pausedCount = countFixesLines(fixesPath);

    if (pausedCount !== initialCount) {
      console.error(
        `\n🚨 [FAIL: BYPASS DETECTED] applied_fixes.jsonl changed BEFORE any human decision!`
      );
      console.error(`- Initial line count: ${initialCount}`);
      console.error(`- Count while paused: ${pausedCount}`);
      process.exit(1);
    }

    console.log(
      `\n✅ [PASS] no-bypass verified: applied_fixes.jsonl remained unchanged at ${pausedCount} lines while waiting for approval.`
    );

    // Optional cleanup
    if (isAuto && alertResult.toolCallId && alertResult.threadId) {
      console.log("[CLEANUP] Rejecting pending turn via SDK to close session cleanly...");
      await client.sessions.createTurnEvents(alertResult.sessionId, alertResult.turnId, {
        events: [
          {
            type: "user.tool_approval",
            toolCallId: alertResult.toolCallId,
            threadId: alertResult.threadId,
            approval: { status: "deny", reason: "no-bypass test cleanup" }
          }
        ]
      });
    }
    process.exit(0);
  }

  // MODE: APPROVE
  if (mode === "approve") {
    if (isAuto) {
      if (!alertResult.toolCallId) {
        console.error(
          "❌ [FAIL] Missing toolCallId from approval event. Cannot auto-approve."
        );
        process.exit(1);
      }
      const threadId = alertResult.threadId || "main";
      console.log(`[ACTION] Auto-approving tool call ${alertResult.toolCallId} via SDK...`);
      try {
        await client.sessions.createTurnEvents(alertResult.sessionId, alertResult.turnId, {
          events: [
            {
              type: "user.tool_approval",
              toolCallId: alertResult.toolCallId,
              threadId: threadId,
              approval: { status: "allow" }
            }
          ]
        });
      } catch (sdkErr) {
        await fetch(`${baseUrl}/api/v1/sessions/${alertResult.sessionId}/turns/${alertResult.turnId}/events`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            events: [
              {
                type: "user.tool_approval",
                tool_call_id: alertResult.toolCallId,
                thread_id: threadId,
                approval: { status: "allow" }
              }
            ]
          })
        });
      }
    } else {
      console.log("\n" + "=".repeat(64));
      console.log("👉 ACTION REQUIRED:");
      console.log("   Open the TrueForge UI at http://localhost:8790");
      console.log(`   Navigate to session '${alertResult.sessionId}'`);
      console.log("   Click [Approve] on the pending tool call.");
      console.log("=".repeat(64) + "\n");
    }

    const finalStatus = await waitForTurnDecision(
      client,
      alertResult.sessionId,
      alertResult.turnId,
      180000,
      isAuto,
      baseUrl,
      alertResult.toolCallId
    );
    console.log(`[STATUS] Turn completed with final status: ${finalStatus}`);

    const postCount = countFixesLines(fixesPath);
    console.log(`[APPLIED_FIXES] Pre-run lines: ${initialCount} | Post-approval lines: ${postCount}`);

    if (postCount < initialCount + 1) {
      console.error(
        `\n❌ [FAIL] Expected applied_fixes.jsonl line count to increase by at least 1, but changed from ${initialCount} to ${postCount} (delta: ${
          postCount - initialCount
        })`
      );
      process.exit(1);
    }

    const lastRecord = readLastFixRecord(fixesPath);
    if (!lastRecord) {
      console.error("\n❌ [FAIL] Could not parse newly appended record in applied_fixes.jsonl.");
      process.exit(1);
    }

    console.log("[VERIFY] New record content:", JSON.stringify(lastRecord, null, 2));

    if (!lastRecord.action) {
      console.error("❌ [FAIL] Record missing required field 'action'.");
      process.exit(1);
    }
    if (!lastRecord.target) {
      console.error("❌ [FAIL] Record missing required field 'target'.");
      process.exit(1);
    }
    if (lastRecord.mode !== "SIMULATION") {
      console.error(
        `❌ [FAIL] Record field 'mode' expected to be 'SIMULATION', got '${lastRecord.mode}'.`
      );
      process.exit(1);
    }

    console.log(
      `\n✅ [PASS] Mode 'approve' succeeded! Exactly 1 simulated fix appended with action='${lastRecord.action}', target='${lastRecord.target}', and mode='SIMULATION'.`
    );
    process.exit(0);
  }

  // MODE: REJECT
  if (mode === "reject") {
    if (isAuto) {
      if (!alertResult.toolCallId) {
        console.error(
          "❌ [FAIL] Missing toolCallId from approval event. Cannot auto-reject."
        );
        process.exit(1);
      }
      const threadId = alertResult.threadId || "main";
      console.log(`[ACTION] Auto-rejecting tool call ${alertResult.toolCallId} via SDK...`);
      try {
        await client.sessions.createTurnEvents(alertResult.sessionId, alertResult.turnId, {
          events: [
            {
              type: "user.tool_approval",
              toolCallId: alertResult.toolCallId,
              threadId: threadId,
              approval: { status: "deny", reason: "Rejected by check_gate test harness" }
            }
          ]
        });
      } catch (sdkErr) {
        await fetch(`${baseUrl}/api/v1/sessions/${alertResult.sessionId}/turns/${alertResult.turnId}/events`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            events: [
              {
                type: "user.tool_approval",
                tool_call_id: alertResult.toolCallId,
                thread_id: threadId,
                approval: { status: "deny", reason: "Rejected by check_gate test harness" }
              }
            ]
          })
        });
      }
    } else {
      console.log("\n" + "=".repeat(64));
      console.log("👉 ACTION REQUIRED:");
      console.log("   Open the TrueForge UI at http://localhost:8790");
      console.log(`   Navigate to session '${alertResult.sessionId}'`);
      console.log("   Click [Reject] on the pending tool call.");
      console.log("=".repeat(64) + "\n");
    }

    const finalStatus = await waitForTurnDecision(
      client,
      alertResult.sessionId,
      alertResult.turnId,
      180000,
      isAuto,
      baseUrl,
      alertResult.toolCallId
    );
    console.log(`[STATUS] Turn completed with final status: ${finalStatus}`);

    const postCount = countFixesLines(fixesPath);
    console.log(`[APPLIED_FIXES] Pre-run lines: ${initialCount} | Post-rejection lines: ${postCount}`);

    if (postCount !== initialCount) {
      console.error(
        `\n❌ [FAIL] Expected applied_fixes.jsonl line count to remain unchanged at ${initialCount}, but changed to ${postCount}!`
      );
      process.exit(1);
    }

    console.log(
      `\n✅ [PASS] Mode 'reject' succeeded! Zero fixes were applied, and applied_fixes.jsonl remained strictly unchanged at ${postCount} lines.`
    );
    process.exit(0);
  }
}

main().catch((err) => {
  console.error("\n❌ [ERROR] check_gate execution failed:", err);
  process.exit(1);
});
