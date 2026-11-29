# CineForge Facebook Page MCP — read-only phase

Status: implementation branch, not deployed. Both MCP entry points expose read-only operations only.

## Available tools

- `facebook_page_info`: reads the configured Page ID and name.
- `facebook_page_published_posts`: reads published Page posts with available share, comment, and reaction counts. It supports a bounded page size and an opaque Graph API cursor.

The server is bound to one configured Page ID. It does not accept arbitrary Graph API paths, publish or delete posts, manage ads, read messages, or expose the Page access token.

## Reels and trend limitations

The current Meta Graph API reference says the Page `video_reels` edge cannot be read. Meta also states that `published_posts` does not return Reels. This MCP therefore does **not** list Facebook Reels and does **not** search global or viral Reel trends. Do not describe its published-post results as Reels.

Meta does offer Page video/Reels insights for known video IDs, but that requires additional permissions such as `pages_manage_engagement` and `read_insights`. This branch does not request those permissions. Revisit that capability only after the app's permission status is verified.

## Configuration

Keep credentials outside Git in a file readable only by the service account, for example `/home/ubuntu/.config/cineforge/meta-readonly.env`:

```text
META_PAGE_ID=<numeric Page ID>
META_PAGE_ACCESS_TOKEN=<Page access token>
META_APP_SECRET=<secret for the same Meta app that issued the token>
META_READONLY_GRAPH_VERSION=v27.0
```

The Page token and App Secret must belong to the same Meta app; the token must be authorized to read the configured Page. Restrict the secret file to the service account (for example, Unix mode 0600). Do not put credentials in chat, command history, GitHub, or request logs. The client signs requests with Meta's `appsecret_proof`, uses only HTTPS GET calls to the fixed `graph.facebook.com` host, and removes the token and Graph API `next` URL from tool output.

## Local MCP

Install the project, then configure the MCP host to run:

```text
python -m meta_facebook_mcp_publisher.facebook_readonly_mcp_server
```

Set `META_ENV_FILE` to the secrets file path in the MCP host's environment. Publishing stays outside this server.

## Remote MCP

The separate Streamable HTTP entry point defaults to `127.0.0.1:8767/mcp` and is disabled unless `FACEBOOK_MCP_HTTP_ENABLED=true`. Its Host and Origin checks are not caller authentication. Keep it bound to loopback and place a verified owner-only Cloudflare Access policy in front of a Cloudflare Tunnel route before making it reachable remotely. Do not configure a public bypass route.

This branch does not configure Cloudflare, change systemd, alter tunnel routes, or deploy to the VPS. The ChatGPT custom MCP authorization and plan eligibility also remain to be verified.

## Permission boundary

The current app's Page scopes should be confirmed in Meta App Dashboard before use. Listing accessible Pages and reading Page-owned content generally requires appropriate Page access plus permissions such as `pages_show_list` and `pages_read_engagement`; Meta may require app review/Advanced Access for users outside app roles. No write scopes are used by this MCP.
