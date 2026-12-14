# Neutrinos community MCP setup

The Neutrinos community forum exposes a remote **Streamable HTTP** MCP server with OAuth 2.1 authentication:

- **URL:** `https://community.neutrinos.com/mcp`
- **Transport:** Streamable HTTP (`http` / `streamable-http` — legacy SSE is not used)
- **Auth:** OAuth 2.1 with PKCE (`S256`) and Client ID Metadata Documents (CIMD)

Do not add API keys, cookies, or manual `Authorization` headers to client config. Let the MCP client complete the browser OAuth flow.

## Client configuration

### Pi

```bash
pi mcp add neutrinos-community --url https://community.neutrinos.com/mcp
pi mcp login neutrinos-community
pi mcp list
```

Inside an interactive session, run `/mcp` (or `/mcp login neutrinos-community`) to sign in or reconnect. Equivalent entry in `~/.pi/agent/mcp.json`:

```json
{
  "mcpServers": {
    "neutrinos-community": {
      "url": "https://community.neutrinos.com/mcp"
    }
  }
}
```

### Claude Code

```bash
claude mcp add --transport http --scope user neutrinos-community https://community.neutrinos.com/mcp
```

Omit `--scope user` to configure it only for the current project. Inside Claude Code, open `/mcp` to complete OAuth sign-in.

### Codex

Add the server to `~/.codex/config.toml`:

```toml
[mcp_servers.neutrinos-community]
url = "https://community.neutrinos.com/mcp"
```

Then authenticate using Codex's MCP login command (`codex mcp login neutrinos-community`) or `/mcp` in the interactive TUI.

### Cursor

Add to `~/.cursor/mcp.json` (user-level) or `.cursor/mcp.json` (project-level), then sign in when prompted:

```json
{
  "mcpServers": {
    "neutrinos-community": {
      "url": "https://community.neutrinos.com/mcp"
    }
  }
}
```

### VS Code

Add to `.vscode/mcp.json` (or user MCP settings), then start the server and complete OAuth sign-in:

```json
{
  "servers": {
    "neutrinos-community": {
      "type": "http",
      "url": "https://community.neutrinos.com/mcp"
    }
  }
}
```

## OAuth scopes and troubleshooting

The server advertises these scope groups (actual access also depends on the user's Discourse trust level and role):

- **Content:** `mcp:content:read`, `mcp:content:write`
- **Drafts:** `mcp:drafts:read`, `mcp:drafts:write`
- **Private messages:** `mcp:private-messages:read`, `mcp:private-messages:write`
- **Profile:** `mcp:profile:read`, `mcp:profile:write`
- **Chat:** `chat:read`, `chat:write`
- **Forum plugins:** `discourse-calendar:read`, `discourse-reactions:write`, `discourse-solved:write`, `discourse-topic-voting:write`
- **Staff / admin:** `mcp:data-explorer:read`, `mcp:moderation:read`, `mcp:moderation:write`, `mcp:site-settings:read`, `mcp:site-settings:write`, `mcp:themes:read`, `mcp:themes:write`

Common issues:

- **401 / Authorization required:** The client has not signed in yet, or the OAuth token expired/was revoked. Sign out and sign in again through the client's MCP menu or `mcp login` command.
- **Client registration fails:** `community.neutrinos.com` supports OAuth Client ID Metadata Documents (`client_id_metadata_document_supported: true`) and does not expose a Dynamic Client Registration endpoint. Ensure your MCP client is updated to a version with CIMD support (or configure a pre-registered OAuth client ID if your client requires one).
- **Missing tools or permission errors:** Some tools only appear or succeed when the granted OAuth scopes and Discourse account permissions allow them. Re-authenticate to refresh scopes, or verify account permissions on the forum.
