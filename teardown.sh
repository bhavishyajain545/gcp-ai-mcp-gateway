#!/usr/bin/env bash
# Destroy everything that bills: workloads + PVCs, the tunnel and its DNS, then Terraform (cluster, VPC, NAT, registry,
# BigQuery, IAM). Secret Manager `platform-secrets` is kept (free) so a rebuild gets the same passwords.
set -uo pipefail
cd "$(dirname "$0")"
tfv() { grep -E "^$1" terraform/terraform.tfvars | cut -d'"' -f2; }
PROJECT_ID="$(tfv project_id)" REGION="$(tfv region)" DOMAIN="$(tfv domain)"
CLOUDFLARED="${CLOUDFLARED:-$HOME/bin/cloudflared}"
echo "== workloads"
if gcloud container clusters get-credentials ai-platform --region "$REGION" --project "$PROJECT_ID" >/dev/null 2>&1; then
  helm uninstall rancher -n cattle-system --wait --timeout 5m 2>/dev/null || true
  kubectl delete namespace mcp demo-apps cattle-system cattle-fleet-system --ignore-not-found --timeout=5m 2>/dev/null || true
fi
echo "== cloudflare tunnel + dns"
if [ -x "$CLOUDFLARED" ] && [ -f "$HOME/.cloudflared/cert.pem" ]; then
  for h in mcp auth console rancher; do
    $CLOUDFLARED tunnel route dns --overwrite-dns ai-platform "$h.$DOMAIN" >/dev/null 2>&1 || true   # make sure the record exists so we can find it
  done
  $CLOUDFLARED tunnel cleanup ai-platform >/dev/null 2>&1 || true
  $CLOUDFLARED tunnel delete -f ai-platform 2>&1 | tail -1 || true
  echo "  (the 4 CNAME records in Cloudflare DNS can be removed in the dashboard; they point at a deleted tunnel)"
fi
echo "== terraform destroy"
terraform -chdir=terraform destroy -input=false -auto-approve 2>&1 | grep -E "Destroy complete|Error" || true
echo "== audit"
./audit-billing.sh "$PROJECT_ID"
