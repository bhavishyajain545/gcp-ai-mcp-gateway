# MCP gateway with identity: one door, four checks, every call on the record

> **Live environment: offline.** The cluster behind this project has been cleaned up; the narrated demo and the docs show it running, and [REBUILD.md](REBUILD.md) recreates it on your own domain.

[![architecture](docs/architecture.png)](demo/demo.mp4)

Every MCP client in the company (Claude Code, Claude Desktop, n8n, CI) talks to **one endpoint**,
`https://mcp.<your-domain>/mcp`, and never to a server directly. Behind that door, [agentgateway](https://agentgateway.dev)
multiplexes four MCP servers (three in-house FastMCP servers for the database, the cluster and the cloud project, plus
GitHub's official server) and puts four checks in front of them:

1. **Identity.** The gateway is an OAuth 2.1 resource server: an unauthenticated call gets a `401` with the
   protected-resource metadata, the client discovers **Keycloak** (realm `mcp`), signs the user in with PKCE and comes
   back with a JWT whose issuer, audience and expiry the gateway verifies against the JWKS.
2. **Authorisation.** CEL rules per tool and realm role. A plain user (`mcp-user`) does not even see the destructive tools
   in `tools/list`; calling one anyway is a `403` before any server is involved.
3. **Approval.** Destructive tools (`run_migration`, `restart_deployment`, `scale_deployment`, `stop_instance`) park the
   exact call as a request; an admin approves or denies it in the **console** (or over its API); the same call executes
   once, within 15 minutes.
4. **Record.** Personal data in tool output is masked before the model sees it; every decision lands in a Postgres
   **ledger** (who, roles, tool, arguments, decision, latency, masks) and every tool call in a **Cloud Trace** span and the
   gateway's own access log in **BigQuery**, so the two ledgers can be compared.

Everything runs on one **GKE Autopilot** cluster shared by the AI-platform series, published through a **Cloudflare
Tunnel** (no load balancer, no public IP, no certificate to renew). Headlamp sits next to it as the cluster UI (Rancher
cannot run on Autopilot, see REBUILD.md).
A keyless GitHub Actions workflow runs the unit tests and a **live conformance test** against the gateway every day.

- Demo video: [`demo/demo.mp4`](demo/demo.mp4) · captions [`demo/captions.srt`](demo/captions.srt) · transcript [`demo/transcript.md`](demo/transcript.md)
- Docs site: [`docs/index.html`](docs/index.html) · gateway config: [`gateway/config.yaml.tpl`](gateway/config.yaml.tpl) · rules + ledger: [`servers/common.py`](servers/common.py)
- Project: `bj-ai-platform` · region `us-central1` · hostnames `mcp`, `auth`, `console`, `headlamp` `.jainosoft.com`
- **Rebuild from scratch, with the gotchas: [`REBUILD.md`](REBUILD.md)**

## Connect a client

```bash
claude mcp add --transport http ops https://mcp.<your-domain>/mcp     # then /mcp in Claude Code -> sign in as alice or bob
```

Claude Desktop / Cursor: add a custom connector with the same URL; the browser sign-in is the same Keycloak page.

## The four checks, where

| Check | Mechanism | Where |
|---|---|---|
| Identity | `mcpAuthentication` (issuer, audience `agentgateway`, JWKS, Keycloak provider; `authorization_servers` points straight at Keycloak, whose realm-default scope stamps the audience on every client, pre-registered or dynamically registered) | [`gateway/config.yaml.tpl`](gateway/config.yaml.tpl), [`keycloak/realm-mcp.json.tpl`](keycloak/realm-mcp.json.tpl) |
| Authorisation | `mcpAuthorization` CEL rules on `jwt.realm_access.roles` × `mcp.tool.name`; `tools/list` filtered | [`gateway/config.yaml.tpl`](gateway/config.yaml.tpl) |
| Approval | `@guarded` decorator: request row → console decision → consumed on the identical call | [`servers/common.py`](servers/common.py), [`console/app.py`](console/app.py) |
| Record | `@audited`: redaction (e-mail, phone, PAN, Aadhaar, card) + `audit_log` row; gateway OTel traces → Cloud Trace; JSON access log → BigQuery `audit.stdout` | [`servers/common.py`](servers/common.py), [`k8s/60-otel.yaml`](k8s/60-otel.yaml), [`terraform/main.tf`](terraform/main.tf) |

## Drills

| Drill | Command | Expect |
|---|---|---|
| RBAC | `drills/rbac.sh` | bob's `tools/list` has no destructive tools; alice's does; bob's call to `run_migration` is refused by the gateway |
| Approval | `drills/approval.sh` | alice's `restart_deployment` → `APPROVAL REQUIRED A-…` → approve → same call executes; seconds printed |
| PII | `drills/pii.sh` | customer rows come back with `a***@example.in`, `+91 ***** 1234`, `ABXXXXXXXF`; the database holds the real values; the ledger counted the masks |
| Latency | `drills/latency.sh` | p50/p95 of a cheap tool through Cloudflare → tunnel → gateway → server, plus the gateway's own metrics |
| Audit | `drills/audit.sh` | ledger rows (Postgres) next to `tools/call` rows in BigQuery |
| GitHub | `drills/github.sh` | a third-party server behind the same identity: last commits of this repo |

## Measured (recorded run, 2026-11-29)

| | |
|---|---|
| OAuth sign-in → first tool call | **19 s** from `claude mcp login` to the token (Keycloak form + consent in the browser), **19 s** more to the first answer from `claude -p` through the door, recorded as alice in the ledger |
| Destructive tool, plain user | **0 servers** involved: bob's `tools/list` has 33 tools (alice: 37), the four destructive ones are absent and a call to one is refused by the gateway |
| Approval round-trip | **37 s** from the first call (parked as a request) through the console approval to the executed second call, same arguments |
| Tool call through the door | in-cluster p50 **52 ms** / p95 265 ms through the gateway vs ~45 ms straight to the server (≈ **7 ms** of identity + CEL + headers + tracing in the recorded run; 20–35 ms in earlier runs of the same drill); ~912 ms p50 from a laptop in India via Cloudflare |
| PII masked / ledger completeness | **168** personal values masked in the recorded calls; **721** ledger rows (Postgres) next to **504** `tools/call` rows in the gateway's BigQuery log (the log sink lands a few minutes behind the ledger, so the gateway count trails) |

## What is where

```
gateway/        config.yaml.tpl (agentgateway: targets, auth, CEL, headers, tracing), Dockerfile (+ GitHub MCP server)
servers/        common.py (identity, redaction, ledger, approvals), ops_db.py, ops_k8s.py, ops_cloud.py, test_common.py
console/        app.py (FastAPI + Keycloak OIDC: approvals, audit, stats API), templates/
keycloak/       realm-mcp.json.tpl (roles, users, PKCE client + audience mapper, console + ci clients)
k8s/            postgres, keycloak, mcp servers (+RBAC, Workload Identity), agentgateway, console, otel, cloudflared, demo app (Headlamp via Helm)
terraform/      project APIs, VPC + NAT, GKE Autopilot, Artifact Registry, BigQuery audit + log sink, service accounts, WIF
drills/         mcpctl.py (tiny MCP client), rbac.sh, approval.sh, pii.sh, latency.sh, audit.sh, github.sh
e2e/            test_gateway.py: live conformance (CI, daily)
deploy.sh       full | base | images TAG | apps | tunnel | headlamp;  smoke.sh;  teardown.sh;  audit-billing.sh
docs/           index.html (GitHub Pages), architecture.html (live diagram), architecture.png
demo/           scenes.py + recorder.py, demo.mp4, captions, transcript
```

## Cost while it runs

Autopilot bills pods, not nodes: this platform idles at roughly 2 vCPU / 4 GiB of requests (Keycloak is the heavy one), a few dollars a day, and Cloudflare Tunnel is free. `./teardown.sh` removes the workloads, the tunnel
and then the cluster, VPC, NAT, registry and dataset, and audits the project.
