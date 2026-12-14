# Testing a self-hosted Inbox Zero mailbox

P3-03 starts with monitoring. The initial test uses the existing connection, OAuth and sync framework. Live verification awaits a deployed instance. The [communication roadmap](communication.md) keeps replies in Inbox Zero and defers drafting.

## When you deploy

1. Follow the [Inbox Zero MCP setup](https://docs.getinboxzero.com/api-reference/mcp). Apply the Inbox Zero migrations. Set `NEXT_PUBLIC_BASE_URL` to the canonical HTTPS origin, enable `MCP_SERVER_ENABLED=true` and `MCP_MAILBOX_TOOLS_ENABLED=true`, and restart Inbox Zero. Enable MCP for the signed-in user and link the mailbox. Tumnis does not need an external API key.
2. Run the Tumnis API and worker with real adapters. Set Tumnis's `PUBLIC_BASE_URL` to its browser-facing URL. The worker needs access to the HTTPS origin under its existing network policy. Sign in to Inbox Zero with the connected provider.
3. In **Settings → Connections → Connect account**, select **Inbox Zero**. Enter the server origin or its `/mcp` URL, the exact mailbox email and a descriptive account name. Start with one day. Use one connection per mailbox.
4. Confirm the host and the read and offline permissions. Inbox Zero grants access across linked mailboxes, including future ones. Tumnis restricts each connection to the address you entered. It checks the account ID again on each page and stops if the mailbox changes. To switch server or mailbox, disconnect and make a new connection.
5. After returning, click **Test connection**. This imports mail into Tumnis. A successful test enables automatic sync every five minutes by default. **Messages** only shows incoming messages from linked project clients. Add a person or company domain to a project if needed. Verify a known message and its project, mark it read in Tumnis, run the import again and check that it stays read and appears once. Check that your mailbox read status did not change.
6. Disconnect in Tumnis to stop syncing. Stored content remains subject to the usual purge policy. Revoke the app in Inbox Zero to invalidate its refresh tokens.

## Provider contract

We checked [Context7](https://context7.com/elie222/inbox-zero), the [OAuth configuration](https://github.com/elie222/inbox-zero/blob/e8e4c67028902bf35cc64607b153685a42f1bb12/apps/web/utils/mcp/oauth-provider.ts), the [tool registrations](https://github.com/elie222/inbox-zero/blob/e8e4c67028902bf35cc64607b153685a42f1bb12/apps/web/utils/mcp/server.ts) and the [mail tool implementation](https://github.com/elie222/inbox-zero/blob/e8e4c67028902bf35cc64607b153685a42f1bb12/apps/web/utils/mcp/email-tools.ts). Confirm the following against the deployed version.

- Use the [MCP authorization flow](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization) with dynamic registration, S256 PKCE and the canonical `/mcp` resource. Ask for `mcp:read` and `offline_access`. Check token rotation and reconnect after revocation.
- Call only `list_email_accounts`, `search_inbox` and `read_thread`. Ignore rules, attachments and sending tools. Verify provider-specific search syntax and page tokens against a busy mailbox. The reviewed server limits each search to 20 hits and each thread read to 20 recent messages. It shortens message content and may omit Message-ID and labels. A saved thread can be incomplete.
- Search omissions, partial threads and tool errors cannot establish deletion. Keep local data until a confirmed removal or a purge. Verify actual removal semantics and Reply Zero availability separately before adding automation. A Tumnis read receipt never proves a reply.
- All committed fixtures are synthetic. Record only scrubbed examples using invented IDs and example addresses. Never share authorization URLs, tokens, raw mail or message text in a diagnostic report.
