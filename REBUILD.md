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
- **Do not let the gateway pose as the authorization server.** agentgateway can proxy Keycloak's metadata and hand out
  a pre-registered client from its own registration endpoint, but then the metadata says `issuer: https://mcp…/mcp`
  while Keycloak returns `iss=https://auth…/realms/mcp` on the authorization response, and Claude Code stops with
  "Issuer mismatch (RFC 9207)". Fix: `resourceMetadata.authorizationServers: [<Keycloak issuer>]`, so clients talk to
  Keycloak directly, plus two realm settings so *dynamically registered* clients work too: a realm-default client scope
  (`mcp-audience`) carrying the audience mapper, and the anonymous "Trusted Hosts" registration policy with
  `host-sending-registration-request-must-match=false`, `client-uris-must-match=true` and the client hosts
  (`localhost`, `127.0.0.1`, `claude.ai`, `claude.com`) listed. Keycloak insists that at least one of the two checks stays on.
  Third setting: the anonymous "Allowed Client Scopes" policy must list `offline_access` (Claude Code registers with
  `scope: openid profile email offline_access`; otherwise "Not permitted to use specified clientScope", HTTP 403).
- **Imported users lose the default role.** Users created from the realm JSON with explicit `realmRoles` do not get
  `default-roles-mcp`, which carries `offline_access`; Claude Code asks for `offline_access` and the token exchange fails
  with "Offline tokens not allowed for the user or client". List `default-roles-mcp` in every user's roles.
- **Keycloak SSO hides the login form.** A second OAuth flow in the same browser profile skips straight to the callback;
  for a recording that should show the form, clear the `auth.<domain>` cookies first (the demo does).
- **MCP sessions live in one gateway replica.** With two agentgateway pods behind the tunnel, Claude Code (several
  connections per session) got `404 session not found` on the pod that had not seen its `initialize`; the drills never
  did because one keep-alive connection sticks to one pod. One replica for now; for HA use agentgateway's stateless
  mode (no stdio targets) or session affinity in front of it.
- **"Full Scope Disabled" strips the roles.** Keycloak's default anonymous registration policies include "Full Scope
  Disabled", so a dynamically registered client's tokens carry no `realm_access.roles`; the gateway then filters every
  tool away ("the server exposed zero tools"). The realm template drops that policy (no `providerId: scope` component).
- **Keycloak consent for registered clients.** Dynamically registered clients get a consent screen ("Grant access to
  Claude Code (ops)"); the Yes button is `input[name=accept]` in the Keycloak 26 theme.
- **Claude Code specifics.** `claude mcp login <name>` needs a console (not a pipe) and opens the default browser;
  non-interactive `claude -p` needs `--allowedTools "mcp__<name>__*"` or every tool is refused by permission.
- **Autopilot nodes cannot pull from Artifact Registry by default.** The org policy strips the default compute
  identity's grants, so `ErrImagePull` until `roles/artifactregistry.reader` is granted on the repo (now in Terraform).
- **Rancher does not run on Autopilot.** Its leader election creates a Lease in `kube-system`; GKE Warden denies
  writes to managed namespaces, so the pod never becomes ready (after the 1 GiB ephemeral-storage eviction and the
  2-minute startup probe were already fixed). Headlamp is the cluster UI instead; token in Secret Manager `headlamp-token`.
- **Negative DNS caching.** Probing `auth.<domain>` seconds before its CNAME existed cached NXDOMAIN at the office
  resolver for the SOA minimum (30 min); Cloudflare's own resolver was fine. Create the records, then probe.
- **Cloudflare returns 403 to python-urllib.** Set a User-Agent on scripted calls to the console (httpx was fine).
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
