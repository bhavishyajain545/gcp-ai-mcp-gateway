#!/usr/bin/env bash
# Bring-up of the MCP gateway platform on the shared GKE Autopilot cluster (run from WSL/Linux).
#   ./deploy.sh                 # everything: terraform -> secrets -> images v1 -> base apps -> tunnel -> gateway apps -> rancher -> smoke
#   ./deploy.sh base            # namespaces, secrets, postgres, keycloak, otel, demo app
#   ./deploy.sh images [TAG]    # build the 3 images with Cloud Build and roll the deployments to TAG
#   ./deploy.sh tunnel          # create/route the Cloudflare tunnel (needs `cloudflared tunnel login` once) and run its pods
#   ./deploy.sh apps            # MCP servers, agentgateway, console (re-templates config, rolls on change)
#   ./deploy.sh headlamp        # cluster UI (Headlamp) at https://headlamp.<domain>
set -euo pipefail
cd "$(dirname "$0")"
MODE="${1:-full}"
tfv() { grep -E "^$1" terraform/terraform.tfvars | cut -d'"' -f2; }
export PROJECT_ID="$(tfv project_id)" REGION="$(tfv region)" DOMAIN="$(tfv domain)"
export REGISTRY="${REGION}-docker.pkg.dev/${PROJECT_ID}/apps"
export IMAGE_TAG="$(cat .image_tag 2>/dev/null || echo v1)"
CLOUDFLARED="${CLOUDFLARED:-$HOME/bin/cloudflared}"
TUNNEL_NAME="ai-platform"
SUB_VARS='${PROJECT_ID} ${REGION} ${DOMAIN} ${REGISTRY} ${IMAGE_TAG} ${TUNNEL_ID} ${CONFIG_SHA} ${TUNNEL_CONFIG_SHA}'

say() { printf '\n== %s\n' "$*"; }
k() { kubectl "$@"; }
apply_tpl() { envsubst "$SUB_VARS" < "$1" | k apply -f -; }

creds() {
  gcloud container clusters get-credentials ai-platform --region "$REGION" --project "$PROJECT_ID" >/dev/null 2>&1
}

# All generated secrets live in ONE Secret Manager secret (JSON) so a re-run is idempotent and a rebuild reuses them.
secrets() {
  say "secrets"
  local json
  if gcloud secrets describe platform-secrets --project "$PROJECT_ID" >/dev/null 2>&1; then
    json="$(gcloud secrets versions access latest --secret platform-secrets --project "$PROJECT_ID")"
  else
    json="$(python3 - <<'EOF'
import json, secrets
keys = ["POSTGRES_PASSWORD","KEYCLOAK_DB_PASSWORD","MCP_DB_PASSWORD","DEMO_RO_PASSWORD","KC_ADMIN_PASSWORD","ALICE_PASSWORD",
        "BOB_PASSWORD","CONSOLE_CLIENT_SECRET","CI_CLIENT_SECRET","SESSION_SECRET","RANCHER_BOOTSTRAP"]
d = {k: secrets.token_urlsafe(18) for k in keys}
d["SESSION_KEY"] = secrets.token_hex(32)
print(json.dumps(d))
EOF
)"
    gcloud secrets create platform-secrets --project "$PROJECT_ID" --replication-policy automatic --data-file <(printf '%s' "$json") >/dev/null
  fi
  eval "$(printf '%s' "$json" | python3 -c 'import json,sys,shlex; [print(f"export {k}={shlex.quote(v)}") for k,v in json.load(sys.stdin).items()]')"
  export GITHUB_TOKEN="${GITHUB_TOKEN:-$(gcloud secrets versions access latest --secret github-token --project "$PROJECT_ID" 2>/dev/null || true)}"
  local PGHOST="postgres.mcp.svc.cluster.local:5432"
  k -n mcp create secret generic postgres-secrets --dry-run=client -o yaml \
    --from-literal=POSTGRES_PASSWORD="$POSTGRES_PASSWORD" --from-literal=KEYCLOAK_DB_PASSWORD="$KEYCLOAK_DB_PASSWORD" \
    --from-literal=MCP_DB_PASSWORD="$MCP_DB_PASSWORD" --from-literal=DEMO_RO_PASSWORD="$DEMO_RO_PASSWORD" | k apply -f - >/dev/null
  k -n mcp create secret generic keycloak-secrets --dry-run=client -o yaml --from-literal=ADMIN_PASSWORD="$KC_ADMIN_PASSWORD" | k apply -f - >/dev/null
  k -n mcp create secret generic mcp-secrets --dry-run=client -o yaml \
    --from-literal=MCP_DSN="postgres://mcp:${MCP_DB_PASSWORD}@${PGHOST}/mcp" \
    --from-literal=DEMO_RO_DSN="postgres://demo_ro:${DEMO_RO_PASSWORD}@${PGHOST}/demo" \
    --from-literal=DEMO_RW_DSN="postgres://mcp:${MCP_DB_PASSWORD}@${PGHOST}/demo" | k apply -f - >/dev/null
  k -n mcp create secret generic gateway-secrets --dry-run=client -o yaml --from-literal=SESSION_KEY="$SESSION_KEY" --from-literal=GITHUB_TOKEN="$GITHUB_TOKEN" | k apply -f - >/dev/null
  k -n mcp create secret generic console-secrets --dry-run=client -o yaml --from-literal=CLIENT_SECRET="$CONSOLE_CLIENT_SECRET" --from-literal=SESSION_SECRET="$SESSION_SECRET" | k apply -f - >/dev/null
  envsubst '${DOMAIN} ${ALICE_PASSWORD} ${BOB_PASSWORD} ${CONSOLE_CLIENT_SECRET} ${CI_CLIENT_SECRET}' < keycloak/realm-mcp.json.tpl > /tmp/realm-mcp.json
  k -n mcp create secret generic keycloak-realm --dry-run=client -o yaml --from-file=realm-mcp.json=/tmp/realm-mcp.json | k apply -f - >/dev/null
  rm -f /tmp/realm-mcp.json
  echo "secrets applied (platform-secrets in Secret Manager; GitHub token: $([ -n "$GITHUB_TOKEN" ] && echo set || echo none))"
}

base() {
  say "base: namespaces, postgres, keycloak, otel, demo app"
  k apply -f k8s/00-namespaces.yaml >/dev/null
  secrets
  apply_tpl k8s/10-postgres.yaml >/dev/null
  apply_tpl k8s/20-keycloak.yaml >/dev/null
  apply_tpl k8s/60-otel.yaml >/dev/null
  apply_tpl k8s/80-demo-apps.yaml >/dev/null
  k -n mcp rollout status statefulset/postgres --timeout=10m
  k -n mcp rollout status deploy/keycloak --timeout=15m
}

images() {
  local TAG="${1:-v$(date -u +%m%d%H%M)}"
  say "images $TAG (Cloud Build)"
  gcloud builds submit --project "$PROJECT_ID" --region "$REGION" --config cloudbuild.yaml --substitutions="_TAG=${TAG},_REGION=${REGION}" . --quiet | tail -2
  echo "$TAG" > .image_tag
  export IMAGE_TAG="$TAG"
}

apps() {
  say "apps: MCP servers, agentgateway, console (images $IMAGE_TAG)"
  secrets
  apply_tpl k8s/30-mcp-servers.yaml >/dev/null
  gateway_config
  apply_tpl k8s/40-agentgateway.yaml >/dev/null
  apply_tpl k8s/50-console.yaml >/dev/null
  for d in ops-db ops-k8s ops-cloud agentgateway console; do k -n mcp rollout status deploy/$d --timeout=10m; done
}

# Render the gateway config into a Secret (it may carry the hub's token). The n8n hub (project 3) is added as target
# `hub` only when it is deployed; its token comes from HUB_MCP_TOKEN or platform-secrets.N8N_MCP_TOKEN.
gateway_config() {
  local tok="${HUB_MCP_TOKEN:-}"
  if [ -z "$tok" ] && k -n n8n get svc n8n >/dev/null 2>&1; then
    tok="$(gcloud secrets versions access latest --secret platform-secrets --project "$PROJECT_ID" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("N8N_MCP_TOKEN",""))')"
  fi
  envsubst '${DOMAIN}' < gateway/config.yaml.tpl | HUB_TOKEN="$tok" python3 gateway/render.py > /tmp/agentgateway.yaml
  export CONFIG_SHA="$(sha256sum /tmp/agentgateway.yaml | cut -c1-16)"
  k -n mcp delete configmap agentgateway-config --ignore-not-found >/dev/null
  k -n mcp create secret generic agentgateway-config --dry-run=client -o yaml --from-file=config.yaml=/tmp/agentgateway.yaml | k apply -f - >/dev/null
  rm -f /tmp/agentgateway.yaml
  echo "gateway config: targets ops-db ops-k8s ops-cloud github$([ -n "$tok" ] && echo ' hub')"
}

gateway() {
  say "gateway config"
  gateway_config
  apply_tpl k8s/40-agentgateway.yaml >/dev/null
  k -n mcp rollout status deploy/agentgateway --timeout=5m
}

tunnel() {
  say "cloudflare tunnel"
  [ -f "$HOME/.cloudflared/cert.pem" ] || { echo "run: $CLOUDFLARED tunnel login  (authorize $DOMAIN) first"; exit 1; }
  local TID
  TID="$($CLOUDFLARED tunnel list -o json 2>/dev/null | python3 -c "import json,sys; print(next((t['id'] for t in (json.load(sys.stdin) or []) if t['name']=='$TUNNEL_NAME'),''))")"
  if [ -z "$TID" ]; then
    $CLOUDFLARED tunnel create "$TUNNEL_NAME" >/dev/null
    TID="$($CLOUDFLARED tunnel list -o json | python3 -c "import json,sys; print(next(t['id'] for t in (json.load(sys.stdin) or []) if t['name']=='$TUNNEL_NAME'))")"
  fi
  export TUNNEL_ID="$TID"
  local CRED="$HOME/.cloudflared/${TID}.json"
  if [ -f "$CRED" ]; then
    k -n mcp create secret generic tunnel-credentials --dry-run=client -o yaml --from-file=credentials.json="$CRED" | k apply -f - >/dev/null
  else
    k -n mcp get secret tunnel-credentials >/dev/null 2>&1 || { echo "no credentials file $CRED and no secret: delete the tunnel and re-run"; exit 1; }
  fi
  for h in mcp auth console headlamp llm chat ledger n8n incident refunds temporal voice gate; do $CLOUDFLARED tunnel route dns --overwrite-dns "$TUNNEL_NAME" "$h.$DOMAIN" 2>&1 | grep -oE "(Added|already) .*|.*CNAME.*" | tail -1 || true; done
  export TUNNEL_CONFIG_SHA="$(envsubst "$SUB_VARS" < k8s/70-cloudflared.yaml | sha256sum | cut -c1-16)"
  apply_tpl k8s/70-cloudflared.yaml >/dev/null
  k -n mcp rollout status deploy/cloudflared --timeout=5m
  echo "tunnel $TID -> mcp/auth/console/headlamp/llm/chat/ledger/n8n/incident.$DOMAIN"
}

# Cluster UI. Rancher cannot run on GKE Autopilot (its leader election creates a Lease in kube-system, which Autopilot's
# managed-namespace policy denies), so the UI is Headlamp (CNCF), read through the same tunnel; sign in with the
# service-account token kept in Secret Manager `headlamp-token`.
headlamp() {
  say "headlamp (https://headlamp.$DOMAIN)"
  helm repo add headlamp https://kubernetes-sigs.github.io/headlamp/ >/dev/null 2>&1 || true
  helm repo update >/dev/null
  helm upgrade --install headlamp headlamp/headlamp -n headlamp --create-namespace \
    --set replicaCount=1 --set resources.requests.cpu=100m --set resources.requests.memory=128Mi --wait --timeout 10m | tail -1
  if ! gcloud secrets describe headlamp-token --project "$PROJECT_ID" >/dev/null 2>&1; then
    k -n headlamp apply -f - >/dev/null <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: headlamp-admin-token
  annotations:
    kubernetes.io/service-account.name: headlamp
type: kubernetes.io/service-account-token
EOF
    sleep 3
    k -n headlamp get secret headlamp-admin-token -o jsonpath='{.data.token}' | base64 -d | gcloud secrets create headlamp-token --project "$PROJECT_ID" --replication-policy automatic --data-file - >/dev/null
  fi
  echo "headlamp sign-in token: gcloud secrets versions access latest --secret headlamp-token --project $PROJECT_ID"
}

case "$MODE" in
  base)     creds; base ;;
  images)   images "${2:-}" ; creds; apps ;;
  apps)     creds; apps ;;
  tunnel)   creds; tunnel ;;
  gateway)  creds; gateway ;;
  headlamp) creds; headlamp ;;
  full)
    say "terraform"
    terraform -chdir=terraform init -input=false >/dev/null
    terraform -chdir=terraform apply -input=false -auto-approve | tail -1
    creds; base; images v1; apps; headlamp; tunnel; ./smoke.sh ;;
  *) echo "unknown mode $MODE"; exit 2 ;;
esac
