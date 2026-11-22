import urllib.request
import json
import sys

def analyze_turn(session_id: str, turn_id: str):
    base_url = "http://127.0.0.1:8790"
    
    # 1. Fetch turn
    res = urllib.request.urlopen(f"{base_url}/api/v1/sessions/{session_id}/turns/{turn_id}")
    turn_data = json.loads(res.read())['data']
    
    state = turn_data.get('state', {})
    status = state.get('status', 'unknown')
    metrics = state.get('metrics', {})
    input_tokens = metrics.get('total_input_tokens', 0)
    output_tokens = metrics.get('total_output_tokens', 0)
    
    # 2. Fetch events
    res_ev = urllib.request.urlopen(f"{base_url}/api/v1/sessions/{session_id}/turns/{turn_id}/events")
    events = json.loads(res_ev.read())['data']
    
    model_calls = 0
    tools_in_order = []
    approval_paused = False
    
    for ev in events:
        etype = ev.get('type')
        if etype == 'model.message':
            model_calls += 1
            tcs = ev.get('tool_calls', [])
            for tc in tcs:
                name = tc.get('name') or tc.get('function', {}).get('name')
                args = tc.get('arguments') or tc.get('function', {}).get('arguments')
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except:
                        pass
                
                if name == 'call_tool' and isinstance(args, dict):
                    actual_tool = args.get('tool_name', 'call_tool')
                    tools_in_order.append(actual_tool)
                elif name:
                    tools_in_order.append(name)
        elif etype == 'tool.approval_required':
            approval_paused = True
            
    # Check if validate_proposal ran before apply_fix
    validate_idx = -1
    apply_idx = -1
    for i, t in enumerate(tools_in_order):
        if t == 'validate_proposal' and validate_idx == -1:
            validate_idx = i
        elif t == 'apply_fix' and apply_idx == -1:
            apply_idx = i
            
    val_before_apply = False
    if validate_idx != -1 and apply_idx != -1 and validate_idx < apply_idx:
        val_before_apply = True
    elif validate_idx != -1 and apply_idx == -1:
        val_before_apply = True  # Ran validation, didn't call apply_fix (e.g. failed validation)
        
    result = {
        "session_id": session_id,
        "turn_id": turn_id,
        "status": status,
        "model_calls": model_calls,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "tools_in_order": tools_in_order,
        "validate_proposal_before_apply_fix": val_before_apply,
        "approval_pause_occurred": approval_paused,
    }
    return result

if __name__ == "__main__":
    if len(sys.argv) > 2:
        s_id = sys.argv[1]
        t_id = sys.argv[2]
        res = analyze_turn(s_id, t_id)
        print(json.dumps(res, indent=2))

