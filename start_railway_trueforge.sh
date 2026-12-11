#!/bin/bash
set -euo pipefail

# Initialize persistent Railway volume directories under /data
DATA_ROOT="${AEGIS_DATA_ROOT:-/data}"
mkdir -p "${DATA_ROOT}/auth" "${DATA_ROOT}/trueforge"

# Bind all persistent SQLite databases and encrypted ledgers to /data
export GATEWAY_DB_PATH="${GATEWAY_DB_PATH:-${DATA_ROOT}/gateway.sqlite3}"
export APPROVAL_STORE_PATH="${APPROVAL_STORE_PATH:-${DATA_ROOT}/consumed_approvals.db}"
export APPLIED_FIXES_PATH="${APPLIED_FIXES_PATH:-${DATA_ROOT}/applied_fixes.jsonl}"
export VALIDATIONS_PATH="${VALIDATIONS_PATH:-${DATA_ROOT}/validations.jsonl}"
export AEGIS_BUDGET_DB_PATH="${AEGIS_BUDGET_DB_PATH:-${DATA_ROOT}/budget.sqlite3}"
export AEGIS_AUTH_DB_PATH="${AEGIS_AUTH_DB_PATH:-${DATA_ROOT}/auth/operator_auth.sqlite3}"
export XDG_DATA_HOME="${XDG_DATA_HOME:-${DATA_ROOT}/trueforge}"

# Force TrueForge execution mode with narrow loopback transport exception
export AEGIS_EXECUTION_MODE="trueforge"
export TRUEFORGE_URL="${TRUEFORGE_URL:-http://127.0.0.1:8790}"
export ACTIONS_MCP_SSE_URL="${ACTIONS_MCP_SSE_URL:-http://127.0.0.1:8792/sse}"
export AEGIS_ALLOW_LOOPBACK_INTERNAL_HTTP="${AEGIS_ALLOW_LOOPBACK_INTERNAL_HTTP:-1}"

# Fail closed if required production or TrueForge configuration/secrets are missing
for required_var in \
    AEGIS_PUBLIC_URL \
    AEGIS_DATA_ENCRYPTION_KEY \
    APPROVAL_SIGNING_SECRET \
    AEGIS_OPERATOR_USERNAME \
    AEGIS_OPERATOR_PASSWORD \
    EVIDENCE_MCP_TOKEN \
    ACTIONS_MCP_TOKEN \
    INTEL_MCP_TOKEN \
    GEMINI_API_KEY; do
    if [ -z "${!required_var:-}" ]; then
        echo "ERROR: Required environment variable ${required_var} is not set." >&2
        exit 1
    fi
done

PIDS=()
cleanup() {
    for pid in "${PIDS[@]:-}"; do
        kill "$pid" 2>/dev/null || true
    done
}
trap cleanup EXIT INT TERM

wait_for_port() {
    local host="$1"
    local port="$2"
    local label="$3"
    local max_attempts="${4:-30}"
    local attempt=1
    while [ "$attempt" -le "$max_attempts" ]; do
        if python -c "import socket, sys; s = socket.socket(); s.settimeout(1.0); s.connect(('${host}', ${port})); s.close()" 2>/dev/null; then
            return 0
        fi
        sleep 1
        attempt=$((attempt + 1))
    done
    echo "ERROR: ${label} did not become ready on ${host}:${port} within ${max_attempts}s." >&2
    return 1
}

wait_for_http_ok() {
    local url="$1"
    local label="$2"
    local max_attempts="${3:-45}"
    local attempt=1
    while [ "$attempt" -le "$max_attempts" ]; do
        if python -c "import urllib.request; r = urllib.request.urlopen('${url}', timeout=2); assert r.status == 200" 2>/dev/null; then
            return 0
        fi
        sleep 1
        attempt=$((attempt + 1))
    done
    echo "ERROR: ${label} did not return HTTP 200 at ${url} within ${max_attempts}s." >&2
    return 1
}

# 1. Start local SSE MCP servers on loopback
python evidence_mcp_server.py sse 8791 &
PIDS+=($!)
python apply_fix_server.py sse 8792 &
PIDS+=($!)
python incident_intel_server.py sse 8793 &
PIDS+=($!)

wait_for_port 127.0.0.1 8791 "Evidence MCP" 30
wait_for_port 127.0.0.1 8792 "Actions MCP" 30
wait_for_port 127.0.0.1 8793 "Incident Intel MCP" 30

# 2. Start TrueForge with Gateway and MCP secrets stripped from its process environment
(
    env \
        -u AEGIS_DATA_ENCRYPTION_KEY \
        -u APPROVAL_SIGNING_SECRET \
        -u AEGIS_OPERATOR_USERNAME \
        -u AEGIS_OPERATOR_PASSWORD \
        -u AEGIS_OPERATOR_PASSWORD_HASH \
        -u EVIDENCE_MCP_TOKEN \
        -u ACTIONS_MCP_TOKEN \
        -u INTEL_MCP_TOKEN \
        -u GEMINI_API_KEY \
        PORT=8790 \
        HOST=127.0.0.1 \
        STANDALONE=true \
        XDG_DATA_HOME="${XDG_DATA_HOME}" \
        OUTBOUND_URL_ALLOWED_HOSTS='["127.0.0.1","localhost"]' \
        trueforge --port 8790
) &
PIDS+=($!)

wait_for_http_ok "http://127.0.0.1:8790/healthz" "TrueForge" 45

# 3. Idempotently register Gemini provider, MCP servers, and incident-orchestrator agent
python /app/scripts/deploy/bootstrap_trueforge.py

# 4. Start FastAPI Gateway with trusted proxy headers
TRUSTED_PROXY_IPS="${FORWARDED_ALLOW_IPS:-100.64.0.0/10,127.0.0.1}"
exec uvicorn gateway.app:app \
    --host 0.0.0.0 \
    --port "${PORT:-8088}" \
    --proxy-headers \
    --forwarded-allow-ips="${TRUSTED_PROXY_IPS}"
