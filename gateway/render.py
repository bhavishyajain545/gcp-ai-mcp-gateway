"""Render the agentgateway config: stdin = config with ${DOMAIN} already substituted, stdout = final config.

The n8n hub of project 3 is inserted as MCP target `hub` (with its header token) only when HUB_TOKEN is set, so this
project still deploys on its own.
"""
import os
import sys

cfg = sys.stdin.read()
tok = os.environ.get("HUB_TOKEN", "").strip()
block = ""
if tok:
    block = (
        "      - name: hub\n"
        "        mcp:\n"
        "          host: http://n8n.n8n.svc.cluster.local:5678/mcp/hub\n"
        "        policies:\n"
        "          tcp:\n"
        "            connectTimeout: 3s   # with failOpen: a hub that is down drops out of tools/list fast\n"
        "          requestHeaderModifier:\n"
        "            add:\n"
        f'              x-hub-token: "{tok}"\n'
    )
out = [block if "@@HUB_TARGET@@" in line else line for line in cfg.splitlines(keepends=True)]
sys.stdout.write("".join(out))
