#!/usr/bin/env bash
# A third-party server (GitHub's official MCP server, stdio inside the gateway pod) behind the same identity.
set -uo pipefail
cd "$(dirname "$0")"
PY="${PY:-python3}"
REPO_OWNER="${1:-bhavishyajain545}"; REPO="${2:-gcp-ai-mcp-gateway}"
$PY mcpctl.py call --as bob list_commits "owner=$REPO_OWNER" "repo=$REPO" perPage=3 | head -40
