#!/usr/bin/env bash
# Two ledgers, one truth: the gateway's access log (Cloud Logging -> BigQuery) vs the servers' Postgres ledger.
set -uo pipefail
cd "$(dirname "$0")"
PROJECT_ID="${PROJECT_ID:-bj-ai-platform}"
echo "--- servers' ledger (console):"; python3 mcpctl.py stats | grep -E '"ledger_rows"|"executed"|"redactions"|"approvals_decided"|"latency_p'
echo "--- gateway log in BigQuery (last 24 h, tools/call):"
bq query --project_id="$PROJECT_ID" --use_legacy_sql=false --format=pretty \
  "SELECT SAFE.STRING(jsonPayload.mcp.method) method, COUNT(*) n FROM \`$PROJECT_ID.audit.stdout\` WHERE timestamp > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR) AND jsonPayload.mcp IS NOT NULL GROUP BY 1 ORDER BY 2 DESC" 2>&1 | head -20
