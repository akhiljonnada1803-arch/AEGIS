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


instructions = (
    __import__("json").loads(
        __import__("pathlib").Path(__file__).resolve().parents[2].joinpath("config", "trueforge", "agent_manifest.json").read_text(encoding="utf-8")
    )["manifest"]["instructions"]
)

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
                "preload_tools": ["search_logs", "query_metrics", "get_deploy_history"],
                "require_approval_for_tools": ["@write", "@destructive"],
                "preload": True
            },
            {
                "name": "incident-intel",
                "enable_tools": ["recall_similar_incidents", "validate_proposal", "rank_root_causes", "get_runbook", "verify_fix"],
                "preload_tools": ["recall_similar_incidents", "validate_proposal", "rank_root_causes", "get_runbook", "verify_fix"],
                "require_approval_for_tools": [],
                "preload": True
            },
            {
                "name": "incident-actions",
                "enable_tools": ["apply_fix"],
                "preload_tools": ["apply_fix"],
                "require_approval_for_tools": ["apply_fix"],
                "preload": True
            }
        ],
        "config": {
            "iteration_limit": 512,
            "sandbox": {"enabled": False, "file_downloads": False},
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
        
        # Re-export sanitized manifest
        agent_data = res.get("data", {})
        sanitized = {
            "id": agent_data.get("id"),
            "name": agent_data.get("name"),
            "description": agent_data.get("description"),
            "manifest": agent_data.get("manifest")
        }
        with open("config/trueforge/agent_manifest.json", "w", encoding="utf-8") as f:
            json.dump(sanitized, f, indent=2)
        print("Re-exported sanitized manifest to config/trueforge/agent_manifest.json")
