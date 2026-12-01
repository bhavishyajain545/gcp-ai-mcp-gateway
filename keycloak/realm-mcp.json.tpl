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
  "clientScopes": [
    {
      "name": "openid", "protocol": "openid-connect",
      "description": "Marker scope: dynamic registration requests that list `openid` must name an existing scope or the Allowed Client Scopes policy rejects them",
      "attributes": {"include.in.token.scope": "false", "display.on.consent.screen": "false"}
    },
    {
      "name": "mcp-audience", "protocol": "openid-connect",
      "description": "Realm-default scope: every client, including dynamically registered MCP clients, mints aud=agentgateway",
      "attributes": {"include.in.token.scope": "false", "display.on.consent.screen": "false"},
      "protocolMappers": [
        {
          "name": "agentgateway-audience", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper",
          "consentRequired": false,
          "config": {"included.client.audience": "agentgateway", "id.token.claim": "false", "access.token.claim": "true"}
        }
      ]
    }
  ],
  "defaultDefaultClientScopes": ["role_list", "profile", "email", "roles", "web-origins", "acr", "basic", "mcp-audience"],
  "components": {
    "org.keycloak.services.clientregistration.policy.ClientRegistrationPolicy": [
      {
        "name": "Trusted Hosts", "providerId": "trusted-hosts", "subType": "anonymous",
        "config": {
          "host-sending-registration-request-must-match": ["false"],
          "client-uris-must-match": ["true"],
          "trusted-hosts": ["localhost", "127.0.0.1", "claude.ai", "claude.com", "www.claude.ai"]
        }
      },
      {"name": "Consent Required", "providerId": "consent-required", "subType": "anonymous", "config": {}},
      {"name": "Max Clients Limit", "providerId": "max-clients", "subType": "anonymous", "config": {"max-clients": ["200"]}},
      {"name": "Allowed Protocol Mapper Types", "providerId": "allowed-protocol-mappers", "subType": "anonymous",
       "config": {"allowed-protocol-mapper-types": ["oidc-full-name-mapper", "oidc-sha256-pairwise-sub-mapper", "oidc-address-mapper", "saml-user-property-mapper", "oidc-usermodel-property-mapper", "saml-role-list-mapper", "saml-user-attribute-mapper", "oidc-usermodel-attribute-mapper"]}},
      {"name": "Allowed Client Scopes", "providerId": "allowed-client-templates", "subType": "anonymous",
       "config": {"allow-default-scopes": ["true"], "allowed-client-scopes": ["openid", "offline_access", "profile", "email", "roles", "web-origins", "acr", "basic", "mcp-audience", "address", "phone", "microprofile-jwt", "organization"]}},
      {"name": "Allowed Protocol Mapper Types", "providerId": "allowed-protocol-mappers", "subType": "authenticated",
       "config": {"allowed-protocol-mapper-types": ["oidc-full-name-mapper", "oidc-sha256-pairwise-sub-mapper", "oidc-address-mapper", "saml-user-property-mapper", "oidc-usermodel-property-mapper", "saml-role-list-mapper", "saml-user-attribute-mapper", "oidc-usermodel-attribute-mapper"]}},
      {"name": "Allowed Client Scopes", "providerId": "allowed-client-templates", "subType": "authenticated", "config": {"allow-default-scopes": ["true"]}}
    ]
  },
  "roles": {
    "realm": [
      {"name": "mcp-user", "description": "May call read tools through the gateway"},
      {"name": "mcp-admin", "description": "May call destructive tools (still behind an approval) and approve requests in the console"},
      {"name": "mcp-remediator", "description": "Service role of the incident copilot: may request restart_deployment and rollback_deployment (each still needs an admin approval)"}
    ]
  },
  "users": [
    {
      "username": "alice", "enabled": true, "emailVerified": true,
      "email": "alice@${DOMAIN}", "firstName": "Alice", "lastName": "Admin",
      "credentials": [{"type": "password", "value": "${ALICE_PASSWORD}", "temporary": false}],
      "realmRoles": ["default-roles-mcp", "mcp-user", "mcp-admin"]
    },
    {
      "username": "bob", "enabled": true, "emailVerified": true,
      "email": "bob@${DOMAIN}", "firstName": "Bob", "lastName": "Builder",
      "credentials": [{"type": "password", "value": "${BOB_PASSWORD}", "temporary": false}],
      "realmRoles": ["default-roles-mcp", "mcp-user"]
    },
    {
      "username": "service-account-ci", "enabled": true, "serviceAccountClientId": "ci",
      "realmRoles": ["default-roles-mcp", "mcp-user"]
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
