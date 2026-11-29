# Demo transcript: demo

## 00:00  Architecture

Every MCP client in this company, Claude Code, Claude Desktop, n8n, the CI, talks to one endpoint and never to a server directly. Behind that door, agentgateway multiplexes four MCP servers: three in-house ones for the database, the cluster and the cloud project, and GitHub's official server. Four checks stand in front of them. Identity: the gateway is an OAuth 2.1 resource server, and Keycloak is the authorization server. Authorisation: CEL rules per tool and per role. Approval: destructive tools park the exact call until an admin decides. And record: personal data is masked on the way out, and every decision lands in a ledger, with a trace. It all runs on one GKE Autopilot cluster behind a Cloudflare Tunnel, so nothing here has a public IP.

## 00:54  Connect

Let me connect the real client. Claude Code gets the URL and nothing else. The first call is refused with a four-oh-one that carries the protected-resource metadata; the client discovers Keycloak, and opens the browser. I sign in as alice. Keycloak returns the code with its issuer, Claude Code checks it, exchanges it with PKCE, and the gateway sees a token with the right audience and alice's roles. From here on, the tools are just there: I ask Claude Code about the operations database, and the answer comes through the door, under alice's name.

## 01:38  RBAC

Second check, authorisation. Same gateway, two identities. Bob has the user role: he sees thirty-three tools, and the four destructive ones are not among them; the list itself is filtered. Alice, the admin, sees thirty-seven. When bob calls a destructive tool anyway, the gateway refuses before any server hears about it. The rules are CEL, four lines, next to the configuration that names the servers.

## 02:11  PII

The model should get answers, not personal data. Bob asks for customer rows; the server answers; the redactor masks e-mail, phone, PAN and card numbers before the text leaves the server, and counts what it masked. The database still holds the real values, as the query from inside the cluster shows. The masks are a column in the ledger, so the number is not a claim, it is a count.

## 02:34  Approval request

Third check, the human. Alice asks for a rolling restart of a deployment. The tool is destructive, so the server parks the exact call as a request, with its arguments, and tells the model to wait instead of retrying.

## 02:48  Approve in the console

The console shows the request to the admins exactly as it was sent: who, which tool, which arguments. I approve it here. A different argument would have been a different request, and a denial is recorded the same way.

## 03:04  Same call again

The same call, with the same arguments, now executes once, and the approval is consumed. The seconds from the first call to the execution are printed, and they are the real ones, including the human.

## 03:18  Ledger

Fourth check, the record. The console reads the servers' ledger: calls by decision, by tool, by user, the latency percentiles, the masks, the approvals and how long they waited. Next to it, the gateway's own access log, which Cloud Logging routes into BigQuery: every method, every target, every duration, written by a different component than the servers. When the two counts agree you can trust both. And every call is a span in Cloud Trace.

## 03:50  Platform

The rest of the platform. GitHub's official MCP server runs as a stdio process inside the gateway pod and answers behind the same identity. Headlamp is the cluster's UI, reached through the tunnel like everything else, because Rancher cannot run on Autopilot. And the pipeline: on every push and every morning, GitHub Actions runs the unit tests and then nine live conformance checks against the door: the challenge, the metadata, the filtered tool lists, the masking, the refusal, the approval loop, the ledger.

## 04:26  Latency

What does the door cost? Measured from inside the cluster, a cheap tool call takes about fifty milliseconds straight to the server and about seventy through the gateway: identity, authorisation, header injection and tracing cost around twenty milliseconds at the median. From a laptop in India, through Cloudflare and the tunnel to Iowa, the same call is about a second; that is geography, not the gateway.

## 04:51  Wrap-up

Everything shown is in the repository: the gateway configuration with its rules, the Keycloak realm, the three servers with the approval and redaction library and its tests, the console, the Terraform for the cluster, the tunnel, the drills with their numbers, the conformance pipeline, and the teardown. The next projects of this series, the LLM router, the n8n hub, the incident copilot, all enter through this door. Thanks for watching.
