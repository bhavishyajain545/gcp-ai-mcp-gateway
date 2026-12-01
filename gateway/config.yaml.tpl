# yaml-language-server: $schema=https://agentgateway.dev/schema/config
# agentgateway: one MCP endpoint (https://mcp.${DOMAIN}/mcp) in front of four servers, OAuth 2.1 resource server
# (Keycloak realm `mcp`), CEL authorisation per tool/role, identity headers for the servers, traces to Cloud Trace.
config:
  logging:
    format: json

frontendPolicies:
  tracing:
    host: otel.mcp.svc.cluster.local:4317
    protocol: grpc
    randomSampling: true
    resources:
      service.name: '"agentgateway"'

gateways:
  default:
    port: 3000
  ui:
    port: 15010   # agentgateway's own UI (config, MCP playground); cluster-internal only

ui:
  gateways: [ui]

routes:
- name: mcp
  gateways: [default]
  matches:
  - path:
      exact: /mcp
  - path:
      pathPrefix: /.well-known/
  backends:
  - mcp:
      # one target down (e.g. the n8n hub restarting) must not take every tool down: its tools drop out of the list
      failureMode: failOpen
      targets:
      - name: ops-db
        mcp:
          host: http://ops-db.mcp.svc.cluster.local:8000/mcp
      - name: ops-k8s
        mcp:
          host: http://ops-k8s.mcp.svc.cluster.local:8000/mcp
      - name: ops-cloud
        mcp:
          host: http://ops-cloud.mcp.svc.cluster.local:8000/mcp
      - name: github
        stdio:
          cmd: /usr/local/bin/github-mcp-server
          args: ["stdio", "--read-only", "--toolsets", "repos,issues,pull_requests"]
      # @@HUB_TARGET@@  (project 3, n8n hub: inserted by deploy.sh only when the hub is deployed)
  policies:
    cors:
      allowOrigins: ["*"]
      allowHeaders: [mcp-protocol-version, content-type, cache-control, mcp-session-id, authorization]
      exposeHeaders: ["Mcp-Session-Id"]
    mcpAuthentication:
      mode: strict
      issuer: https://auth.${DOMAIN}/realms/mcp
      audiences: [agentgateway]
      jwks:
        url: http://keycloak.mcp.svc.cluster.local:8080/realms/mcp/protocol/openid-connect/certs
      provider:
        keycloak: {}
      clientId: agentgateway
      resourceMetadata:
        resource: https://mcp.${DOMAIN}/mcp
        # Point clients straight at Keycloak (RFC 9207: the `iss` Keycloak returns must equal the metadata issuer the
        # client discovered; the gateway's proxied metadata would claim to be the issuer itself and Claude Code refuses).
        authorizationServers: ["https://auth.${DOMAIN}/realms/mcp"]
        scopesSupported: [openid, profile, email]
        bearerMethodsSupported: [header]
    mcpAuthorization:
      rules:
      # read tools: anyone with a platform role
      - '("mcp-user" in jwt.realm_access.roles || "mcp-admin" in jwt.realm_access.roles) && !(mcp.tool.name in ["run_migration", "restart_deployment", "scale_deployment", "rollback_deployment", "stop_instance"])'
      # destructive tools: admins only (and the server still asks for an approval)
      - '"mcp-admin" in jwt.realm_access.roles && mcp.tool.name in ["run_migration", "restart_deployment", "scale_deployment", "rollback_deployment", "stop_instance"]'
      # the incident copilot (project 4): may request only a restart or a rollback; a human still approves each one
      - '"mcp-remediator" in jwt.realm_access.roles && mcp.tool.name in ["restart_deployment", "rollback_deployment"]'
    transformations:
      request:
        add:
          x-user-sub: jwt.sub
          x-user-email: jwt.email
          x-user-name: jwt.preferred_username
