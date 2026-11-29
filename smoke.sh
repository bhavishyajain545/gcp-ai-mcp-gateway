#!/usr/bin/env bash
# Is the door up? Unauthenticated MCP must be refused with the OAuth challenge, metadata must be served, the realm,
# console and Rancher must answer.
set -uo pipefail
cd "$(dirname "$0")"
DOMAIN="$(grep -E '^domain' terraform/terraform.tfvars | cut -d'"' -f2)"
fail=0
chk() { local want="$1" url="$2"; local code; code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$url")"; printf '%-62s %s (want %s)\n' "$url" "$code" "$want"; [ "$code" = "$want" ] || fail=1; }
chk 401 "https://mcp.$DOMAIN/mcp"
echo -n "  www-authenticate: "; curl -s -D - -o /dev/null --max-time 20 "https://mcp.$DOMAIN/mcp" | grep -i '^www-authenticate' | tr -d '\r' || echo "(missing)"
chk 200 "https://mcp.$DOMAIN/.well-known/oauth-protected-resource/mcp"
chk 200 "https://mcp.$DOMAIN/.well-known/oauth-authorization-server/mcp"
chk 200 "https://auth.$DOMAIN/realms/mcp/.well-known/openid-configuration"
chk 200 "https://console.$DOMAIN/health"
chk 200 "https://console.$DOMAIN/api/stats"
chk 200 "https://rancher.$DOMAIN/healthz"
[ $fail = 0 ] && echo "SMOKE OK" || { echo "SMOKE FAILED"; exit 1; }
