#!/usr/bin/env bash
# Two ledgers, one truth: the gateway's access log (Cloud Logging -> BigQuery) vs the servers' Postgres ledger.
set -uo pipefail
cd "$(dirname "$0")"
PROJECT_ID="${PROJECT_ID:-bj-ai-platform}"
PY="${PY:-python3}"
echo "--- servers' ledger (console):"; $PY mcpctl.py stats | grep -E '"ledger_rows"|"executed"|"redactions"|"approvals_decided"|"latency_p'
echo "--- gateway log in BigQuery (last 24 h, tools/call):"
bq query --project_id="$PROJECT_ID" --use_legacy_sql=false --format=pretty \
  "SELECT jsonPayload.mcp_method_name method, jsonPayload.mcp_target target, COUNT(*) n, ROUND(AVG(CAST(REGEXP_EXTRACT(jsonPayload.duration, r'^(\\d+)ms') AS INT64))) avg_ms FROM \`$PROJECT_ID.audit.stdout\` WHERE timestamp > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR) AND jsonPayload.mcp_method_name IS NOT NULL GROUP BY 1,2 ORDER BY 3 DESC" 2>&1 | head -24
