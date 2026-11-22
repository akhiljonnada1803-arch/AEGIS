import fs from "node:fs";
import path from "node:path";
import {
  TrueForge,
  TrueForgeApi,
  isEventDelta,
  mergeEventDelta
} from "@truefoundry/trueforge-sdk";

export const VALID_SCENARIOS = [
  "bad_deploy",
  "db_conn_leak",
  "memory_leak",
  "db_conn_leak_repeat",
  "decoy_deploy",
  "retry_path"
] as const;

export type ScenarioName = (typeof VALID_SCENARIOS)[number];

export const DEFAULT_PACING_SECONDS = 45;

export function loadScenarioAlert(scenarioName: string = "bad_deploy"): any {
  if (!VALID_SCENARIOS.includes(scenarioName as ScenarioName)) {
    throw new Error(
      `Invalid scenario '${scenarioName}'. Must be one of: ${VALID_SCENARIOS.join(", ")}`
    );
  }
  const rootDir = process.cwd();
  let alertPath = path.resolve(rootDir, "data", "incidents", scenarioName, "alert.json");
  if (!fs.existsSync(alertPath)) {
    alertPath = path.resolve(__dirname, "../../data/incidents", scenarioName, "alert.json");
  }
  if (!fs.existsSync(alertPath)) {
    throw new Error(`Scenario alert file not found at: ${alertPath}`);
  }
  const raw = fs.readFileSync(alertPath, "utf-8");
  return JSON.parse(raw);
}

export function getFixesLogPath(): string {
  const rootPath = path.resolve(process.cwd(), "applied_fixes.jsonl");
  if (fs.existsSync(rootPath)) return rootPath;
  const relativePath = path.resolve(__dirname, "../../applied_fixes.jsonl");
  return relativePath;
}

export function countFixesLines(filePath: string = getFixesLogPath()): number {
  if (!fs.existsSync(filePath)) return 0;
  const content = fs.readFileSync(filePath, "utf-8").trim();
  if (!content) return 0;
  return content.split("\n").filter((line) => line.trim().length > 0).length;
}

export function readLastFixRecord(filePath: string = getFixesLogPath()): any | null {
  if (!fs.existsSync(filePath)) return null;
  const content = fs.readFileSync(filePath, "utf-8").trim();
  if (!content) return null;
  const lines = content.split("\n").filter((line) => line.trim().length > 0);
  if (lines.length === 0) return null;
  try {
    return JSON.parse(lines[lines.length - 1]);
  } catch {
    return null;
  }
}

export interface AlertRunResult {
  sessionId: string;
  turnId: string;
  agentId: string;
  scenario: string;
  pausedForApproval: boolean;
  toolCallId?: string;
  threadId?: string;
  toolName?: string;
  toolArgs?: string;
  initialLines: number;
  finalLines: number;
  turnStatus: string;
  errorMessage?: string;
  retryCount: number;
}

export interface RunAlertOptions {
  client?: TrueForge;
  stopOnApprovalRequired?: boolean;
  scenario?: string;
  maxRetries?: number;
  pacingSeconds?: number;
}

export async function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export async function runAlert(options?: RunAlertOptions): Promise<AlertRunResult> {
  const baseUrl = process.env.TRUEFORGE_URL || "http://127.0.0.1:8790";
  const client = options?.client ?? new TrueForge({ baseUrl });
  const stopOnApproval = options?.stopOnApprovalRequired ?? true;
  const fixesPath = getFixesLogPath();

  // Parse CLI args if not explicitly provided
  const args = process.argv.slice(2);
  const scenarioArgIdx = args.indexOf("--scenario");
  const cliScenario = scenarioArgIdx !== -1 && args[scenarioArgIdx + 1] ? args[scenarioArgIdx + 1] : undefined;
  const scenario = options?.scenario || cliScenario || "bad_deploy";

  const alertPayload = loadScenarioAlert(scenario);
  const maxRetries = options?.maxRetries ?? 3;
  let retryCount = 0;

  console.log(`[INIT] Connecting to TrueForge at ${baseUrl}`);
  console.log(`[SCENARIO] Selected scenario: '${scenario}' (${alertPayload.service || "unknown service"})`);
  const initialLines = countFixesLines(fixesPath);
  console.log(`[APPLIED_FIXES] Initial line count: ${initialLines} (${fixesPath})`);

  // 1. Find the incident-orchestrator agent by name
  console.log("[AGENT] Locating 'incident-orchestrator' agent...");
  const agentsPage = await client.agents.list();
  const orchestrator = agentsPage.data.find(
    (agent) => agent.name === "incident-orchestrator"
  );

  if (!orchestrator) {
    throw new Error(
      "Agent 'incident-orchestrator' not found in TrueForge registry at " + baseUrl
    );
  }
  console.log(`[AGENT] Found 'incident-orchestrator' (ID: ${orchestrator.id})`);

  while (true) {
    // 2. Create session
    console.log("[SESSION] Creating session for incident-orchestrator...");
    const { data: session } = await client.sessions.create({
      agent: { name: "incident-orchestrator" }
    });
    console.log(`[SESSION] Created session: ${session.id}`);

    // 3. Send scenario alert as a turn
    console.log(`[TURN] Sending alert payload for scenario '${scenario}':\n${JSON.stringify(alertPayload, null, 2)}`);
    const stream = await client.sessions.createTurnStream(session.id, {
      input: [
        {
          type: "user.message",
          content: JSON.stringify(alertPayload)
        }
      ]
    });

    const events = new Map<string, TrueForgeApi.TurnStreamingEvent>();
    let turnId = "";
    let pausedForApproval = false;
    let toolCallId: string | undefined;
    let threadId: string | undefined;
    let toolName: string | undefined;
    let toolArgs: string | undefined;
    let turnStatus = "running";
    let errorMessage: string | undefined;

    // 4. Stream events
    console.log("[STREAM] Streaming execution events...");
    for await (const event of stream) {
      if (event.type === "turn.created") {
        turnId = (event as any).turnId || event.id;
        console.log(`[STREAM] Turn initialized: ${turnId}`);
      }

      if (isEventDelta(event)) {
        const base = events.get(event.id);
        if (base) mergeEventDelta(base, event);
      } else {
        events.set(event.id, event);
      }

      if (event.type === "thread.created") {
        console.log(`[SUB-AGENT] Analyst investigation thread launched (ID: ${event.id})`);
      }

      if (event.type === "thread.done") {
        console.log(`[SUB-AGENT] Analyst investigation thread finished (ID: ${(event as any).threadId || event.id})`);
      }

      if (event.type === "model.message" && (event as any).toolCalls) {
        const tcs = (event as any).toolCalls;
        for (const tc of tcs) {
          if (tc.function?.name) {
            console.log(`[AGENT ACTION] Tool call requested: ${tc.function.name}`);
          }
        }
      }

      if (event.type === "tool.approval_required") {
        const apprEvent = event as TrueForgeApi.ToolApprovalRequiredEvent;
        pausedForApproval = true;
        turnStatus = "paused";
        threadId = apprEvent.threadId || (apprEvent as any).thread_id || "main";

        if (apprEvent.toolCalls && apprEvent.toolCalls.length > 0) {
          const ref = apprEvent.toolCalls[0];
          toolCallId = ref.id;

          let matchedToolCall: any = null;
          for (const ev of events.values()) {
            if (ev.type === "model.message" && (ev as any).toolCalls) {
              const found = (ev as any).toolCalls.find((tc: any) => tc.id === ref.id);
              if (found) {
                matchedToolCall = found;
                break;
              }
            }
          }

          toolName = matchedToolCall?.function?.name || "apply_fix";
          toolArgs = matchedToolCall?.function?.arguments || "{}";

          console.log("\n" + "=".repeat(64));
          console.log(`[APPROVAL REQUIRED] Tool: ${toolName}`);
          console.log(`[APPROVAL REQUIRED] Arguments: ${toolArgs}`);
          console.log(`[APPROVAL REQUIRED] Tool Call ID: ${toolCallId}`);
          console.log(`[APPROVAL REQUIRED] Thread ID: ${threadId}`);
          console.log("=".repeat(64) + "\n");
        }

        if (stopOnApproval) {
          break;
        }
      }

      if (event.type === "turn.update" && (event as any).state?.status === "paused") {
        pausedForApproval = true;
        turnStatus = "paused";
        console.log("[STREAM] Turn entered PAUSED state awaiting human decision.");
        if (stopOnApproval) {
          break;
        }
      }

      if (event.type === "turn.done") {
        turnStatus = (event as any).state?.status || "done";
        errorMessage = (event as any).state?.message;
        console.log(`[STREAM] Turn completed with status: ${turnStatus}`);
        break;
      }
    }

    // Double check turn status from API if turnId is known
    if (turnId) {
      try {
        const { data: latestTurn } = await client.sessions.getTurn(session.id, turnId);
        turnStatus = latestTurn.state.status;
        if (latestTurn.state.status === "paused") {
          pausedForApproval = true;
        }
        if (latestTurn.state.status === "error" && !errorMessage) {
          errorMessage = (latestTurn.state as any).message;
        }
      } catch {
        // ignore
      }
    }

    // Check if failed before approval gate due to HTTP 429 quota exhaustion
    const isRateLimit =
      turnStatus === "error" &&
      !pausedForApproval &&
      Boolean(
        errorMessage &&
          (errorMessage.includes("429") ||
            errorMessage.toLowerCase().includes("quota") ||
            errorMessage.toLowerCase().includes("resource has been exhausted"))
      );

    if (isRateLimit && retryCount < maxRetries) {
      retryCount++;
      const backoffSec = retryCount * 20; // 20s, 40s, 60s
      console.warn(
        `\n⚠️ [RATE LIMIT 429] Encountered quota exhaustion before reaching approval gate (attempt ${retryCount}/${maxRetries}).`
      );
      console.warn(`[RETRY] Backing off for ${backoffSec}s before retrying session...`);
      await sleep(backoffSec * 1000);
      continue;
    }

    const finalLines = countFixesLines(fixesPath);
    console.log(`[APPLIED_FIXES] Final line count: ${finalLines} (${fixesPath})`);

    return {
      sessionId: session.id,
      turnId,
      agentId: orchestrator.id,
      scenario,
      pausedForApproval,
      toolCallId,
      threadId,
      toolName,
      toolArgs,
      initialLines,
      finalLines,
      turnStatus,
      errorMessage,
      retryCount
    };
  }
}

// Standalone execution
if (require.main === module || process.argv[1]?.endsWith("run_alert.ts")) {
  runAlert()
    .then((result) => {
      console.log("\n[RUN SUMMARY]");
      console.log(`- Scenario:   ${result.scenario}`);
      console.log(`- Session ID: ${result.sessionId}`);
      console.log(`- Turn ID:    ${result.turnId}`);
      console.log(`- Status:     ${result.turnStatus}`);
      console.log(`- Retries:    ${result.retryCount}`);
      console.log(`- Paused for approval: ${result.pausedForApproval}`);
      if (result.pausedForApproval) {
        console.log(`- Tool:       ${result.toolName}`);
        console.log(`- Arguments:  ${result.toolArgs}`);
      }
      console.log(
        `- Fixes Log Delta: ${result.initialLines} -> ${result.finalLines} (delta: ${
          result.finalLines - result.initialLines
        })`
      );
      process.exit(0);
    })
    .catch((err) => {
      console.error("[ERROR] Alert run failed:", err);
      process.exit(1);
    });
}
