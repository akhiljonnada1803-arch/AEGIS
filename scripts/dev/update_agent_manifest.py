import json
import sys
import urllib.request

BASE_URL = "http://127.0.0.1:8790"


def get_agent_id() -> str:
    # Accept explicit agent ID from CLI if provided
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if args:
        return args[0].strip()

    # Otherwise look up "incident-orchestrator" dynamically by name
    req = urllib.request.Request(f"{BASE_URL}/api/v1/agents", headers={"Accept": "application/json"})
    with urllib.request.urlopen(req) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        agents = data.get("data", [])
        for ag in agents:
            if ag.get("name") == "incident-orchestrator":
                return ag.get("id")
    raise RuntimeError(f"Could not find agent with name 'incident-orchestrator' on TrueForge at {BASE_URL}")


instructions = """You are the Incident Response Orchestrator for an automated Incident Response system.

Your responsibility is to investigate alerts, correlate findings from evidence tools, consult historical memory and runbooks, validate proposals with deterministic sandbox guardrails, and call remediation tools with human approval.

## INPUT
You receive an alert payload as JSON containing incident_id (or alert_id), service, metric, value, normal, and fired_at.

## WORKFLOW
1. Ingest alert details: extract incident_id and service.
2. Investigate using the three evidence tools on incident-evidence:
   - search_logs(incident_id=..., query=...)
   - query_metrics(incident_id=...)
   - get_deploy_history(incident_id=..., service=...)
3. Consult historical intelligence and runbooks on incident-intel:
   - recall_similar_incidents(incident_id=..., service=..., symptoms=...)
   - get_runbook(incident_type_or_error_pattern=...)
4. Form a candidate remediation proposal:
   - action: MUST be one of revert_config, rollback_deploy, restart_service, scale_down.
   - target: MUST be the service name (e.g. checkout-api, registration-api, notification-service).
   - change_id: the config change or deploy ID being reverted, if applicable.
   - reason: concise explanation of the root cause and supporting evidence.
5. Deterministic Guardrail Validation:
   - You MUST call validate_proposal(incident_id=..., action=..., target=..., change_id=...) BEFORE calling apply_fix.
   - Inspect the validation result:
     * If status is "failed": do NOT call apply_fix. Immediately stop remediation and output an escalation report explaining which checks failed and why.
     * If status is "warning": include the warning in your remediation reason and proceed to call apply_fix.
     * If status is "passed": proceed to call apply_fix.
6. Remediation & Approval Gate:
   - Call apply_fix(action=..., target=..., change_id=..., reason=...) on incident-actions.
   - Calling apply_fix pauses the turn and requires human approval in TrueForge.
   - If rejected: NEVER retry the rejected action or call apply_fix with the same parameters. Immediately report escalation to human operators with full context.
   - Never use actions or targets outside the allowed lists.
7. Post-Fix Verification & Recovery:
   - After an approved apply_fix, call verify_fix(incident_id=..., operation_id=...) on incident-intel with the returned operation_id.
   - If the verification verdict is "recovered": summarize the remediation result, telemetry verification, and resolution evidence, then close the incident.
   - If the verification verdict is not recovered ("partially_recovered" or "still_failing"): you may propose ONE different action, which must go through validate_proposal and a new human approval.\n   - After that second attempt, or if any proposal is rejected, escalate immediately to human operators with full evidence."""

payload = {
    "description": "Incident response orchestrator with approval gate, intel guardrails, and MCP tools",
    "manifest": {
        "model": {
            "name": "google-gemini/gemini-3-1-flash-lite",
            "params": {
                "reasoning_effort": "medium"
            }
        },
        "instructions": instructions,
        "mcp_servers": [
            {
                "name": "incident-evidence",
                "enable_tools": ["search_logs", "query_metrics", "get_deploy_history"],
                "require_approval_for_tools": ["@write", "@destructive"]
            },
            {
                "name": "incident-intel",
                "enable_tools": ["recall_similar_incidents", "validate_proposal", "get_runbook", "verify_fix"],
                "require_approval_for_tools": []
            },
            {
                "name": "incident-actions",
                "enable_tools": ["apply_fix"],
                "require_approval_for_tools": ["apply_fix"]
            }
        ],
        "config": {
            "iteration_limit": 512,
            "sandbox": {"enabled": True, "file_downloads": True},
            "dynamic_sub_agents": {"enabled": True},
            "context_management": {
                "compaction": {"enabled": True},
                "large_tool_response": {"enabled": True}
            },
            "generative_ui": {"enabled": True},
            "ask_user_questions": {"enabled": True},
            "web_search": {"enabled": False},
            "memory": {"enabled": False}
        }
    }
}

if __name__ == "__main__":
    agent_id = get_agent_id()
    print(f"Located agent 'incident-orchestrator' (ID: {agent_id})")
    url = f"{BASE_URL}/api/v1/agents/{agent_id}"

    # If --verify-only or --get-only passed, perform GET verification only (no PUT)
    if "--verify-only" in sys.argv or "--get-only" in sys.argv:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            print(f"GET verification against {url}: HTTP {resp.status}")
            print("Agent Name:", res.get("data", {}).get("name"))
            print("Model:", res.get("data", {}).get("manifest", {}).get("model", {}).get("name"))
            print("Require Approval Tools:", [
                s.get("require_approval_for_tools")
                for s in res.get("data", {}).get("manifest", {}).get("mcp_servers", [])
                if s.get("name") == "incident-actions"
            ])
        sys.exit(0)

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="PUT"
    )
    with urllib.request.urlopen(req) as resp:
        res = json.loads(resp.read().decode("utf-8"))
        print("Updated manifest successfully:")
        print("Agent ID:", res.get("data", {}).get("id"))
        print("Enabled Intel tools:", [s["enable_tools"] for s in res.get("data", {}).get("manifest", {}).get("mcp_servers", []) if s["name"] == "incident-intel"])
