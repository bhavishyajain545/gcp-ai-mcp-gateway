#!/usr/bin/env bash
# What does the door cost? End-to-end from this machine (Cloudflare -> tunnel -> gateway -> server) for a cheap
# tool, plus the gateway's own upstream timing from its metrics, so the gateway overhead can be read off.
set -uo pipefail
cd "$(dirname "$0")"
PY="${PY:-python3}"
N="${1:-40}"
$PY mcpctl.py latency --as bob --n "$N" list_tables
echo "--- gateway metrics (one pod): request vs upstream durations"
POD="$(kubectl -n mcp get pod -l app=agentgateway -o jsonpath='{.items[0].metadata.name}')"
kubectl -n mcp exec "$POD" -c agentgateway -- sh -c 'wget -qO- http://127.0.0.1:15020/metrics 2>/dev/null || curl -s http://127.0.0.1:15020/metrics' 2>/dev/null \
  | grep -E '^agentgateway_(requests_total|request_duration|upstream_call_duration|mcp)' | grep -vE '_bucket' | head -20 \
  || kubectl -n mcp run -it --rm metrics-peek --image=curlimages/curl:8.11.1 --restart=Never -- -s "http://agentgateway.mcp.svc.cluster.local:15020/metrics" | grep -E '^agentgateway_' | grep -vE '_bucket' | head -20
