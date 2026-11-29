#!/usr/bin/env bash
# Same gateway, two identities: bob (mcp-user) must not even SEE destructive tools; alice (mcp-admin) sees them.
set -uo pipefail
cd "$(dirname "$0")"
PY="${PY:-python3}"
echo "--- bob (mcp-user)"; $PY mcpctl.py tools --as bob
echo; echo "--- alice (mcp-admin)"; $PY mcpctl.py tools --as alice | grep -E "destructive|sees"
echo; echo "--- bob calls a destructive tool anyway"
$PY mcpctl.py call --as bob run_migration "sql=alter table customers add column note text" || echo "(refused by the gateway: HTTP 403 before any server saw it)"
