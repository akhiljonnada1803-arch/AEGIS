import json
import sys
import urllib.request

session_id = sys.argv[1] if len(sys.argv) > 1 else "01m810tdpffth4ts55z63kzma5"
base_url = "http://127.0.0.1:8790"
url = f"{base_url}/api/v1/sessions/{session_id}/events"

try:
    res = json.loads(urllib.request.urlopen(url).read())
    events = res["data"]
    events.reverse()
except Exception as e:
    print(f"Error fetching session events for {session_id}: {e}")
    sys.exit(1)

print(f"=== TRANSCRIPT FOR SESSION: {session_id} ===")
for item in events:
    ev = item["event"]
    etype = ev.get("type")
    if etype == "turn.created":
        print("\n=== [EVENT: TURN CREATED] ===")
        print("Input:", json.dumps(ev.get("input"), indent=2))
    elif etype == "model.message":
        if "tool_calls" in ev and ev["tool_calls"]:
            for tc in ev["tool_calls"]:
                fname = tc.get("function", {}).get("name")
                fargs = tc.get("function", {}).get("arguments")
                print(f"--> [MODEL TOOL CALL] {fname}({fargs})")
        if ev.get("content"):
            print(f"--> [MODEL MESSAGE]:\n{ev['content']}")
    elif etype == "tool.result":
        print(f"<-- [TOOL RESULT] ID: {ev.get('tool_call_id')}")
        print(json.dumps(ev.get("result"), indent=2))
    elif etype == "tool.response":
        print(f"<-- [TOOL RESPONSE] ID: {ev.get('tool_call_id')}")
        print(ev.get("content", ""))
    elif etype == "tool.approval_required":
        print("\n=== [EVENT: TOOL APPROVAL REQUIRED] ===")
        print(json.dumps(ev.get("tool_calls"), indent=2))
    elif etype == "turn.update":
        state = ev.get("state", {})
        print(f"=== [EVENT: TURN UPDATE] Status: {state.get('status')} ===")
    elif etype == "turn.done":
        print("\n=== [EVENT: TURN DONE] ===")
        print("Final Status:", ev.get("state", {}).get("status"))
        if ev.get("state", {}).get("message"):
            print("Message:", ev.get("state", {}).get("message"))

