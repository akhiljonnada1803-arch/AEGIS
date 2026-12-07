#!/usr/bin/env bash
set -euo pipefail

# Start local MCP servers on loopback if tokens or dev opt-in are configured
python evidence_mcp_server.py sse 8791 &
python apply_fix_server.py sse 8792 &
python incident_intel_server.py sse 8793 &

# Brief pause so MCP SSE servers bind before Gateway health probes
sleep 2

exec python -m uvicorn gateway.app:app --host 0.0.0.0 --port "${PORT:-8088}"
