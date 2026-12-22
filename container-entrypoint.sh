#!/bin/sh
set -eu

: "${MCP_DEMO_TOKEN:?Set a private demo bearer token at runtime}"
: "${MCP_STATE_KEY:?Set a 32-byte key as 64 hexadecimal characters at runtime}"
export PORT="${PORT:-8000}"

# Render supplies the actual public URL, including any assigned hostname suffix.
# Derive values here: Blueprint YAML does not interpolate environment variables.
if [ -n "${RENDER_EXTERNAL_HOSTNAME:-}" ] && [ -n "${RENDER_EXTERNAL_URL:-}" ]; then
    export PUBLIC_MCP_URL="${PUBLIC_MCP_URL:-${RENDER_EXTERNAL_URL%/}/mcp}"
    export ALLOWED_HOSTS="${ALLOWED_HOSTS:-${RENDER_EXTERNAL_HOSTNAME},${RENDER_EXTERNAL_HOSTNAME}:*}"
    export ALLOWED_ORIGINS="${ALLOWED_ORIGINS:-${RENDER_EXTERNAL_URL%/}}"
else
    export PUBLIC_MCP_URL="${PUBLIC_MCP_URL:-http://127.0.0.1:${PORT}/mcp}"
    export ALLOWED_HOSTS="${ALLOWED_HOSTS:-127.0.0.1:*,localhost:*}"
    export ALLOWED_ORIGINS="${ALLOWED_ORIGINS:-http://127.0.0.1:*,http://localhost:*}"
fi
export INSTANCE_ID="${INSTANCE_ID:-${RENDER_INSTANCE_ID:-container}}"

exec python -m uvicorn server:app --host 0.0.0.0 --port "$PORT"
