# Rebuild from scratch

Time: ~40 minutes (cluster 4 min, images 4 min, Keycloak 1 min, Rancher 5 min, the rest is waiting on rollouts).
Needs: `gcloud` (project owner), `terraform`, `kubectl` + `gke-gcloud-auth-plugin`, `helm`, `cloudflared`, Python 3.12,
a Cloudflare zone for the domain, a GitHub fine-grained token (read-only) for the GitHub MCP server.

```bash
git clone https://github.com/bhavishyajain545/gcp-ai-mcp-gateway && cd gcp-ai-mcp-gateway
# 1. project + billing (5 linked projects max on this billing account) + org-policy override for gmail principals
gcloud projects create bj-ai-platform --organization <org>; gcloud billing projects link bj-ai-platform --billing-account <acct>
# 2. Cloudflare: authorise cloudflared once for the zone (the browser flow writes ~/.cloudflared/cert.pem)
cloudflared tunnel login
# 3. GitHub token for the GitHub MCP server (never in the repo): Secret Manager `github-token`
printf '%s' "$GITHUB_TOKEN" | gcloud secrets create github-token --project bj-ai-platform --data-file -
# 4. everything
./deploy.sh            # terraform -> secrets -> images -> base -> apps -> tunnel -> rancher -> smoke
# 5. CI secrets on the GitHub repo: CI_CLIENT_SECRET + ALICE_PASSWORD (from Secret Manager platform-secrets), WIF_PROVIDER, WIF_SERVICE_ACCOUNT (terraform outputs)
```

All generated passwords/secrets live in ONE Secret Manager secret, `platform-secrets` (JSON); `deploy.sh` reuses it
on every run, so a rebuild keeps the same alice/bob passwords, client secrets and session keys. `teardown.sh` keeps it.

## Gotchas (each one cost time once)

- **Workload Identity bindings race the cluster.** `serviceAccount:<project>.svc.id.goog[ns/ksa]` members fail with
  "Identity Pool does not exist" if applied before the cluster exists; `depends_on = [google_container_cluster]`.
- **No load balancer at all.** The first design had a GKE Gateway + global IP + Certificate Manager wildcard (two
  registrar records). Cloudflare Tunnel made all of that unnecessary: outbound-only `cloudflared` pods, hostnames routed
  with `cloudflared tunnel route dns`, TLS at the edge. The cluster has no public entry point.
- **`cloudflared tunnel login` can fail to fetch the certificate** after the browser authorised ("Failed to fetch
  resource"); just run it again, or copy the `cert.pem` the browser downloaded to `~/.cloudflared/`.
- **Keycloak audience.** Without the audience protocol mapper, `aud` is `account` and agentgateway rejects the token
  (`audiences: [agentgateway]`). The mapper goes on every client whose tokens hit the gateway (`agentgateway`, `ci`).
- **Keycloak needs `KC_PROXY_HEADERS=xforwarded` + `KC_HOSTNAME=https://auth.<domain>`** behind the tunnel, else the
  issuer flips between internal and public URLs and tokens fail verification.
- **JWKS over the cluster network, issuer public.** `mcpAuthentication.jwks.url` points at the in-cluster Keycloak
  service while `issuer` stays `https://auth.<domain>/realms/mcp`: no hairpin through Cloudflare, same keys.
- **Dynamic client registration is proxied, not real.** The gateway's registration endpoint hands every MCP client the
  pre-registered public PKCE client (`clientId: agentgateway`), so the audience mapper applies to all of them and
  Keycloak's "Trusted Hosts"/"Consent Required" registration policies never get in the way. Redirect URIs
  `http://localhost:*` and `http://127.0.0.1:*` are prefix matches in Keycloak, which covers Claude Code's random port.
- **FastMCP identity.** Servers read `x-user-sub/email/name` that the gateway adds with a `transformations.request.add`
  policy (CEL `jwt.sub` etc.) and fall back to decoding the forwarded bearer token for roles; they never verify
  signatures themselves because the gateway already did and nothing else can reach them.
- **Cloud Build `COPY *.py .`** fails ("destination must be a directory and end with a /"): `COPY *.py ./`.
- **Autopilot scheduling** takes ~90 s for the first pod of a new shape (node provisioning); Postgres `Pending` with
  "no nodes available" is normal for the first two minutes.
- **Rancher chart `kubeVersion: < 1.37`**; REGULAR channel is 1.36.x today. `tls=external`, `ingress.enabled=false`,
  one replica; it is reached only through the tunnel.
- **Aadhaar vs card regex order.** A 16-digit card contains a 12-digit "Aadhaar"; run the card pattern first and bound
  both with look-arounds.
