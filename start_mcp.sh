#!/usr/bin/env bash
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

# Load .env if present and any required MCP token is not already set
if { [ -z "${EVIDENCE_MCP_TOKEN:-}" ] || [ -z "${ACTIONS_MCP_TOKEN:-}" ] || [ -z "${INTEL_MCP_TOKEN:-}" ]; } && [ -f "$DIR/.env" ]; then
    set -a
    # shellcheck disable=SC1091
    source "$DIR/.env"
    set +a
fi

# Operator login credentials must never be inherited by MCP server processes.
unset AEGIS_OPERATOR_USERNAME AEGIS_OPERATOR_PASSWORD AEGIS_AUTH_DB_PATH AEGIS_CORS_ORIGINS AEGIS_PUBLIC_URL

PLACEHOLDER_EVIDENCE="your_evidence_mcp_token_here"
PLACEHOLDER_ACTIONS="your_actions_mcp_token_here"
PLACEHOLDER_INTEL="your_intel_mcp_token_here"

if [ -z "${EVIDENCE_MCP_TOKEN:-}" ] || [ "${EVIDENCE_MCP_TOKEN}" = "$PLACEHOLDER_EVIDENCE" ] || \
   [ -z "${ACTIONS_MCP_TOKEN:-}" ] || [ "${ACTIONS_MCP_TOKEN}" = "$PLACEHOLDER_ACTIONS" ] || \
   [ -z "${INTEL_MCP_TOKEN:-}" ] || [ "${INTEL_MCP_TOKEN}" = "$PLACEHOLDER_INTEL" ]; then
    echo "[SECURITY ERROR] Cannot start MCP servers: EVIDENCE_MCP_TOKEN, ACTIONS_MCP_TOKEN, or INTEL_MCP_TOKEN is unset, empty, or still set to the placeholder in .env.example." >&2
    echo "Please set genuine secret tokens in your .env file or environment before starting servers." >&2
    exit 1
fi

_EV_TOK="$EVIDENCE_MCP_TOKEN"
_ACT_TOK="$ACTIONS_MCP_TOKEN"
_INT_TOK="$INTEL_MCP_TOKEN"
_APPR_SECRET="${APPROVAL_SIGNING_SECRET:-}"
unset EVIDENCE_MCP_TOKEN ACTIONS_MCP_TOKEN INTEL_MCP_TOKEN APPROVAL_SIGNING_SECRET

export ENFORCE_VALIDATION=1
export ENFORCE_APPROVAL=1
export PRODUCTION_MODE=1
export VALIDATIONS_PATH="${VALIDATIONS_PATH:-$DIR/validations.jsonl}"
export APPLIED_FIXES_PATH="${APPLIED_FIXES_PATH:-$DIR/applied_fixes.jsonl}"

# Force terminate any existing server processes by pattern and bound port
pkill -9 -f 'evidence_mcp_server.py|apply_fix_server.py|incident_intel_server.py' 2>/dev/null || true
fuser -k -9 8791/tcp 8792/tcp 8793/tcp 2>/dev/null || true
sleep 1

# Launch each MCP server with only the credentials it actually requires
setsid env EVIDENCE_MCP_TOKEN="$_EV_TOK" python3 evidence_mcp_server.py sse 8791 </dev/null >/tmp/evidence.log 2>&1 &
setsid env ACTIONS_MCP_TOKEN="$_ACT_TOK" APPROVAL_SIGNING_SECRET="$_APPR_SECRET" python3 apply_fix_server.py sse 8792 </dev/null >/tmp/actions.log 2>&1 &
setsid env INTEL_MCP_TOKEN="$_INT_TOK" python3 incident_intel_server.py sse 8793 </dev/null >/tmp/intel.log 2>&1 &

unset _EV_TOK _ACT_TOK _INT_TOK _APPR_SECRET
sleep 2
