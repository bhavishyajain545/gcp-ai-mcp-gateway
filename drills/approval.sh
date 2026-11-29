#!/usr/bin/env bash
# The human-in-the-loop path: alice asks for a rolling restart -> pending request -> admin approves (API or console)
# -> same call executes -> ledger has the trail. Prints the seconds from request to execution.
set -uo pipefail
cd "$(dirname "$0")"
PY="${PY:-python3}"
TOOL="${1:-restart_deployment}"; shift || true
ARGS=("${@:-namespace=demo-apps name=shop-web}")
[ $# -eq 0 ] && ARGS=(namespace=demo-apps name=shop-web)
T0=$(date +%s.%N)
OUT="$($PY mcpctl.py call --as alice "$TOOL" "${ARGS[@]}")"; echo "$OUT"
AID="$(echo "$OUT" | grep -oE 'A-[0-9a-f]{6}' | head -1)"
[ -n "$AID" ] || { echo "no approval id in the answer"; exit 1; }
echo; echo "--- pending in the console:"; $PY mcpctl.py pending | head -12
echo; echo "--- admin approves $AID"; $PY mcpctl.py approve --as alice "$AID"
echo; echo "--- same call again"; $PY mcpctl.py call --as alice "$TOOL" "${ARGS[@]}"
T1=$(date +%s.%N)
printf -- "--- request -> approved -> executed in %.1f s\n" "$(echo "$T1 - $T0" | bc)"
