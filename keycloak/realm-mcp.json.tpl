{
  "realm": "mcp",
  "displayName": "MCP platform",
  "enabled": true,
  "sslRequired": "external",
  "registrationAllowed": false,
  "loginWithEmailAllowed": true,
  "bruteForceProtected": true,
  "accessTokenLifespan": 1800,
  "ssoSessionIdleTimeout": 7200,
  "roles": {
    "realm": [
      {"name": "mcp-user", "description": "May call read tools through the gateway"},
      {"name": "mcp-admin", "description": "May call destructive tools (still behind an approval) and approve requests in the console"}
    ]
  },
  "users": [
    {
      "username": "alice", "enabled": true, "emailVerified": true,
      "email": "alice@${DOMAIN}", "firstName": "Alice", "lastName": "Admin",
      "credentials": [{"type": "password", "value": "${ALICE_PASSWORD}", "temporary": false}],
      "realmRoles": ["mcp-user", "mcp-admin"]
    },
    {
      "username": "bob", "enabled": true, "emailVerified": true,
      "email": "bob@${DOMAIN}", "firstName": "Bob", "lastName": "Builder",
      "credentials": [{"type": "password", "value": "${BOB_PASSWORD}", "temporary": false}],
      "realmRoles": ["mcp-user"]
    },
    {
      "username": "service-account-ci", "enabled": true, "serviceAccountClientId": "ci",
      "realmRoles": ["mcp-user"]
    }
  ],
  "clients": [
    {
      "clientId": "agentgateway",
      "name": "MCP clients (via agentgateway)",
      "description": "Public PKCE client handed to every MCP client by the gateway's registration endpoint",
      "enabled": true, "publicClient": true, "protocol": "openid-connect",
      "standardFlowEnabled": true, "directAccessGrantsEnabled": true, "implicitFlowEnabled": false,
      "redirectUris": [
        "http://localhost:*", "http://127.0.0.1:*",
        "https://claude.ai/api/mcp/auth_callback", "https://claude.com/api/mcp/auth_callback",
        "https://mcp.${DOMAIN}/*", "https://console.${DOMAIN}/*",
        "vscode://*", "cursor://*", "windsurf://*"
      ],
      "webOrigins": ["+"],
      "attributes": {"pkce.code.challenge.method": "S256", "post.logout.redirect.uris": "+"},
      "protocolMappers": [
        {
          "name": "agentgateway-audience", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper",
          "consentRequired": false,
          "config": {"included.client.audience": "agentgateway", "id.token.claim": "false", "access.token.claim": "true"}
        }
      ]
    },
    {
      "clientId": "console",
      "name": "Approvals console",
      "enabled": true, "publicClient": false, "protocol": "openid-connect",
      "secret": "${CONSOLE_CLIENT_SECRET}",
      "standardFlowEnabled": true, "directAccessGrantsEnabled": false,
      "redirectUris": ["https://console.${DOMAIN}/auth/callback", "http://localhost:8080/auth/callback"],
      "webOrigins": ["+"]
    },
    {
      "clientId": "ci",
      "name": "GitHub Actions conformance test",
      "enabled": true, "publicClient": false, "protocol": "openid-connect",
      "secret": "${CI_CLIENT_SECRET}",
      "serviceAccountsEnabled": true, "standardFlowEnabled": false, "directAccessGrantsEnabled": false,
      "protocolMappers": [
        {
          "name": "agentgateway-audience", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper",
          "consentRequired": false,
          "config": {"included.client.audience": "agentgateway", "id.token.claim": "false", "access.token.claim": "true"}
        }
      ]
    }
  ]
}
