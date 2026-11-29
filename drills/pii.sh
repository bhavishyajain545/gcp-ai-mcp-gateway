#!/usr/bin/env bash
# The model asks for customer rows; the server answers, the redactor masks e-mail, phone and PAN before it leaves.
set -uo pipefail
cd "$(dirname "$0")"
PY="${PY:-python3}"
$PY mcpctl.py call --as bob query_readonly "sql=select id, name, email, phone, pan, city from customers order by id limit 5"
echo; echo "--- what the database really holds (first row, via the read-only role, from inside the cluster):"
kubectl -n mcp exec statefulset/postgres -- psql -U postgres -d demo -tAc "select id, name, email, phone, pan from customers order by id limit 1"
echo; echo "--- ledger counted the masks:"; $PY mcpctl.py stats | grep -E '"redactions"|"ledger_rows"'
