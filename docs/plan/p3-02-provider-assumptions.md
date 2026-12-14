# P3-02 provider assumptions (for P3-01 to check)

P3-02 built the connector framework against fakes, before P3-01's live provider learning tests (Scott decision 71; decision 80 defers P3-01 and the provider connectors P3-03 to P3-07 and P3-11). Wherever the framework depends on how Inbox Zero or Granola behave, it assumes the behaviour below. Each item names where the assumption lives in code, so P3-01 can confirm it against a recording or change it in one place.

The account-level checks remain open until P3-01 runs with Scott's accounts.

## P3-03 Inbox Zero account test

The [read-only test guide](p3-03-inbox-zero.md) links the reviewed provider source and lists the checks that require a deployed instance. The selected mailbox is checked against the provider's account list on every page. Gmail uses [epoch seconds](https://developers.google.com/workspace/gmail/api/guides/filtering) and Microsoft uses the provider's [received-date filter](https://github.com/elie222/inbox-zero/blob/e8e4c67028902bf35cc64607b153685a42f1bb12/apps/web/app/%28app%29/%5BemailAccountId%5D/mail/outlook-search-query.ts). The tests use synthetic replies. Check both against real mailbox data before relying on completeness.

## P3-04 Granola account test

The connector uses the [Granola guide indexed by Context7](https://context7.com/websites/granola_ai), [Granola's MCP documentation](https://docs.granola.ai/help-center/sharing/integrations/mcp), [MCP authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization) and [MCP tool discovery](https://modelcontextprotocol.io/specification/2025-11-25/server/tools). On 2026-12-13 the worker discovered the public resource at `https://mcp.granola.ai/mcp`. Its issuer was `https://mcp-auth.granola.ai`, advertising client registration, S256 PKCE and refresh grants.

The first account test is opt-in. Verify the intended account and active workspace in Granola, acknowledge the recording notice and authorize the browser redirect. Start with one day. **Test connection** imports accessible meeting summaries, private notes, attendee addresses and action items. Once it succeeds, scheduled sync begins. Check **Messages → Meeting notes** against a known meeting and run the test again to check for duplicates. A changed account or workspace stops subsequent reads for that cursor.

The test fixtures are synthetic. Confirm the actual tool schemas and returned fields, including empty results and pagination, on an authorized account. The reader supports structured JSON and JSON in text blocks, plus a labeled account summary. Unrecognized formats fail the test with a fixed message. Never include raw provider replies, meeting text, OAuth URLs, codes or tokens in an issue. Verify redirect acceptance, permissions, refresh rotation, edits, deletions and rate limits separately. All accounts currently use the 30-day cap until plan detection is verified.

## Signing in (OAuth, `adapters/oauth.py`, `api.prepare_oauth`, `api.complete_oauth`)

| # | Assumption | Source of the assumption | Where it lives | If wrong |
| --- | --- | --- | --- | --- |
| 1 | Both MCP servers follow the MCP authorization spec: protected-resource metadata (RFC 9728) at the path-based or root well-known URL names one authorization server, whose RFC 8414 metadata names the authorize, token and registration endpoints. | MCP authorization spec; Granola MCP help page (browser sign-in with dynamic client registration) | `McpOAuthClient.discover` (the MCP SDK 1.30.0 discovery order) | Add the provider's endpoints to its `ProviderSpec` and skip discovery. |
| 2 | Dynamic client registration (RFC 7591) accepts a public client: `token_endpoint_auth_method: "none"`, grants `authorization_code` and `refresh_token`, our callback as the only redirect URI. | MCP authorization spec | `api.client_metadata` | Store a client secret sealed with the grant and send it on token calls. |
| 3 | The authorize endpoint takes PKCE S256 and the RFC 8707 `resource` parameter (the MCP server URL); the token endpoint takes `resource` too. | MCP authorization spec | `api.prepare_oauth`, `McpOAuthClient._token` | Drop `resource` for that provider. |
| 4 | The token endpoint issues a refresh token, and may rotate it on refresh (we store the new one before using the new access token; one we do not get back stays valid, RFC 6749 section 6). Granola does not document refresh-token issuance: the open question P3-01's probe answers. | Plan P3-01; RFC 6749 | `api.access_token` | Without refresh tokens a connection goes `auth_required` when its access token expires (about hourly), and the user signs in again: the status and review item already handle it. |
| 5 | A revoked or spent grant answers HTTP 400 with `{"error": "invalid_grant"}` (RFC 6749 section 5.2). Only the `error` code is kept, never the description. | RFC 6749 | `McpOAuthClient._token`, `OAuthRefused` | Map the provider's answer to `OAuthRefused` in the client. |
| 6 | The callback may or may not carry `iss` (RFC 9207); it is stored when present and not required. | RFC 9207 | `api.accept_connection_callback` | Require it for a provider that sends it. |
| 7 | Neither provider reports the account's identity at sign-in, so a connection's `account` is its own id (a placeholder) and the user's `account_label` names it. Rate limits are keyed per connection, so two connections of one real account would each get the whole limit. | No identity endpoint in the MCP tool lists the plan names | `api.create_connection`, `api.provider_limit_key` | Read the identity from the token response or a profile tool, and key the limit on it. |

## Reading (MCP tools, `adapters/mcp_client.py`)

| # | Assumption | Source of the assumption | Where it lives | If wrong |
| --- | --- | --- | --- | --- |
| 8 | Both servers speak Streamable HTTP and accept the access token as `Authorization: Bearer`. An expired or revoked token answers HTTP 401. | MCP transports and authorization specs | `McpSource.call` (401 raises `ReauthRequired`) | Map the provider's signal in the connector. |
| 9 | Inbox Zero monitoring allows only `list_email_accounts`, `search_inbox` and `read_thread`. | Plan P3-03 (the client exposes no send) | `TOOL_ALLOWLISTS["inbox_zero"]` | Rename in the allow-list; T-P3-02-13 keeps it free of send tools. |
| 10 | Granola exposes `get_account_info`, `list_meetings` and `get_meetings`. These are the only tools the connector calls. | Plan P3-01; Granola MCP help page | `TOOL_ALLOWLISTS["granola"]` | Rename in the allow-list. |
| 11 | A server answers a 5xx or drops the connection when it is down: `AdapterUnavailable`, the connection goes `degraded` and backs off. | Plan | `McpSource.call` | Map the provider's error result in the connector. |

## Limits, cadence and history (`rules.py`)

| # | Assumption | Source of the assumption | Where it lives | If wrong |
| --- | --- | --- | --- | --- |
| 12 | Granola allows about 100 requests a minute across tools; Tumnis uses 90 a minute per account to leave headroom. | Granola MCP help page; plan | `PROVIDER_LIMITS["granola"]` | Change the number. |
| 13 | Inbox Zero's limit is undocumented; Tumnis uses 60 a minute (plan default). | Plan default | `PROVIDER_LIMITS["inbox_zero"]` | Change the number. |
| 14 | Inbox Zero syncs every 5 minutes (PRD) and Granola every 30 (plan default). | PRD, plan | `DEFAULT_SYNC_MIN` | Change the number. |
| 15 | Granola Basic keeps 30 days of meetings, so its backfill cap is 30 days whatever the connection asks for. | Granola MCP help page | the `backfill_cap_days` of Granola's `ProviderSpec` (P3-04 registers it) | Change the cap. |
| 16 | Both providers can list by time from a `since` instant, so the framework's first cursor `{"schema_version", "scope", "since"}` is enough to start a backfill; each connector keeps its own page token inside the cursor. | Plan P3-03 and P3-04 cursor sections | `api.begin_sync`, the connectors | The connector translates `since` into the provider's own paging. |

## Not assumed

- Granola and Inbox Zero are registered for user testing. The demo mail provider is available only with fake adapters.
- `ingest_items` / `POST /ingest` (the P3-01 fallback for a provider that cannot sync) is not built: it stays pending with P3-01 (decision 80).
