# agentgateway + GitHub's official MCP server as a stdio target (a real third-party server behind the same door).
ARG AGENTGATEWAY_VERSION=v1.7.0
ARG GITHUB_MCP_VERSION=2.3.0

FROM alpine:3.21 AS dl
ARG GITHUB_MCP_VERSION
RUN wget -qO /tmp/gh.tgz "https://github.com/github/github-mcp-server/releases/download/v${GITHUB_MCP_VERSION}/github-mcp-server_Linux_x86_64.tar.gz" \
 && tar -xzf /tmp/gh.tgz -C /tmp && mv /tmp/github-mcp-server /github-mcp-server && chmod +x /github-mcp-server

FROM cr.agentgateway.dev/agentgateway:${AGENTGATEWAY_VERSION}
COPY --from=dl /github-mcp-server /usr/local/bin/github-mcp-server
