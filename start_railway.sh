#!/usr/bin/env bash
set -euo pipefail

# Start local MCP servers on loopback if tokens or dev opt-in are configured
python evidence_mcp_server.py sse 8791 &
python apply_fix_server.py sse 8792 &
python incident_intel_server.py sse 8793 &

# Brief pause so MCP SSE servers bind before Gateway health probes
sleep 2

# Railway terminates TLS at its edge proxy and forwards over private ingress.
# Restrict --proxy-headers trust to loopback + RFC1918/RFC6598 private proxy CIDRs
# (override via FORWARDED_ALLOW_IPS if your ingress proxy uses a narrower CIDR).
TRUSTED_PROXY_IPS="${FORWARDED_ALLOW_IPS:-127.0.0.1,10.0.0.0/8,100.64.0.0/10,172.16.0.0/12,192.168.0.0/16}"

exec python -m uvicorn gateway.app:app \
  --host 0.0.0.0 \
  --port "${PORT:-8088}" \
  --proxy-headers \
  --forwarded-allow-ips="${TRUSTED_PROXY_IPS}"
