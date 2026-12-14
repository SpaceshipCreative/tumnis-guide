# ADR-0014 · Discord as the first chat source

Status — Chosen for implementation, December 14, 2026. Live verification remains open.

## Context

The [approved remaining-work plan](../plan/easy-setup-and-remaining-work.md) and [owner checklist](../OWNER-ACTIONS.md) name Discord for P3-05. The earlier implementation plan also considered Slack. [Slack's clarification](https://docs.slack.dev/changelog/2025/06/03/rate-limits-clarity/) exempts customer-built internal apps from its new history limits. The choice here follows the approved provider order.

## Decision

Use a dedicated Discord bot and the [REST API](https://docs.discord.com/developers/reference) to read selected work conversations. Keep the bot token sealed per workspace. The worker makes GET requests only. The master profile keeps its existing Hermes notification channel and credential under FR-8.2. There is no login with a personal token and no posting through this connector.

One connection belongs to one server. Begin with nothing selected. Refresh channel names and IDs in the worker. Only an explicit ID enables history. A selected guild channel includes its public threads, with a seven-day follow-up window. An explicitly entered DM ID must resolve to a one-to-one DM accessible to the bot. The bot has no access to the user's other direct messages.

Discord authors do not supply email addresses. Match a project's `chat_channel` link by channel ID. Keep ambiguous links in Messages once and require a project choice. Treat all imported text as untrusted. Keep replies in Discord.

## Consequences and evidence

Follow the [message endpoint](https://docs.discord.com/developers/resources/message#get-channel-messages), [message content intent](https://docs.discord.com/developers/events/gateway#message-content-intent), [active guild threads](https://docs.discord.com/developers/resources/guild#list-active-guild-threads) and [rate limits](https://docs.discord.com/developers/topics/rate-limits). Missing permissions can produce empty history or empty content. Never infer deletion from those results. Require [unknown message error 10008](https://docs.discord.com/developers/topics/opcodes-and-status-codes#json-json-error-codes) on an individual lookup.

The contract fixtures are synthetic. Confirm one permitted work channel against a real bot before claiming live verification. Check a rename, a permission change, thread replies, edits, deletions and credential rotation. This decision makes no claim about live Inbox Zero or Granola access.
