import os
import glob
import json
import urllib.request

print("=== 1. SEARCH FOR SCORECARD / EVALUATION FILES ===")
matches = []
for root, dirs, files in os.walk("."):
    if ".git" in root or "node_modules" in root:
        continue
    for f in files:
        f_lower = f.lower()
        if any(w in f_lower for w in ["score", "eval", "rubric", "stability", "checklist", "matrix"]):
            matches.append(os.path.join(root, f))
for m in matches:
    print("Found scorecard/eval file:", m)

print("\n=== 2. TRUEFORGE EXISTING SESSIONS AUDIT ===")
try:
    # Dynamically look up incident-orchestrator agent ID
    agent_id = "01m7wsht671qdme8d3sc9g0px0"
    try:
        ag_data = json.loads(urllib.request.urlopen("http://127.0.0.1:8790/api/v1/agents").read().decode("utf-8")).get("data", [])
        for ag in ag_data:
            if ag.get("name") == "incident-orchestrator":
                agent_id = ag.get("id")
                break
    except Exception:
        pass
    url = f"http://127.0.0.1:8790/api/v1/sessions?agent_id={agent_id}&limit=10"
    req = urllib.request.urlopen(url)
    data = json.loads(req.read().decode("utf-8"))
    sessions = data.get("data", [])
    print(f"Retrieved {len(sessions)} sessions.")
    for s in sessions[:5]:
        sess_id = s["id"]
        t_url = f"http://127.0.0.1:8790/api/v1/sessions/{sess_id}/turns"
        t_data = json.loads(urllib.request.urlopen(t_url).read().decode("utf-8")).get("data", [])
        created = s.get("created_at", "")
        print(f"\n--- Session {sess_id} (Created: {created}) ---")
        for t in t_data:
            turn_id = t["id"]
            ev_url = f"http://127.0.0.1:8790/api/v1/sessions/{sess_id}/turns/{turn_id}/events"
            ev_data = json.loads(urllib.request.urlopen(ev_url).read().decode("utf-8")).get("data", [])
            model_msgs = [e for e in ev_data if e.get("type") == "model.message"]
            tool_resps = [e for e in ev_data if e.get("type") == "tool.response"]
            approvals = [e for e in ev_data if e.get("type") in ("tool.approval_required", "user.tool_approval")]

            tot_in = 0
            tot_out = 0
            tot_cache = 0
            for mm in model_msgs:
                usage = mm.get("usage") or {}
                tot_in += usage.get("input_tokens", 0)
                tot_out += usage.get("output_tokens", 0)
                tot_cache += usage.get("cache_read_tokens", 0)

            first_input = ""
            for ev in ev_data:
                if ev.get("type") == "turn.created":
                    first_input = ev.get("input", "")
                    break

            # Find tool names called in this turn
            tool_names = []
            for ev in ev_data:
                if ev.get("type") == "model.message":
                    tc = ev.get("tool_calls") or []
                    for c in tc:
                        if isinstance(c, dict):
                            fn = c.get("function") or {}
                            tool_names.append(fn.get("name", ""))

            print(f"Turn: {turn_id} | Status: {t.get('status')} | Model calls: {len(model_msgs)} | Tool calls: {len(tool_names)}")
            print(f"Tools called: {tool_names}")
            print(f"Tokens -> Input: {tot_in} | Output: {tot_out} | CacheRead: {tot_cache}")
            print(f"Turn input preview: {repr(str(first_input)[:140])}")
except Exception as e:
    print("TrueForge error:", e)

