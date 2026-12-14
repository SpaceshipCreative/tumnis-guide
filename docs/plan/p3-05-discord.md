# Connect Discord to a project

Use a dedicated bot for work conversations you are authorized to import. The connector reads from Discord. Reply in Discord. The Hermes notification bot and its settings stay separate.

## Setup

1. In the [Discord Developer Portal](https://discord.com/developers/applications), create a bot for this purpose. Enable [Message Content Intent](https://docs.discord.com/developers/events/gateway#message-content-intent). Install the bot on your server with **View Channels** and **Read Message History** only where needed. Check permission overrides in the channel itself. Keep the bot token private.
2. Enable Developer Mode in Discord and copy the **server ID**. In Tumnis open **Settings → Connections → Connect account**, choose **Discord**, enter the server ID, bot token and a name, and review the import notice. Start with one day of history. Use a separate connection for each server.
3. Choose **Connect**. The worker retrieves the list of channels. The first discovery imports no messages. In **Details**, check the work channels to read. To include a one-to-one conversation with this bot, enter its exact **DM channel ID** and choose **Add DM**. Personal conversations between other users are unavailable.
4. Choose **Save settings**. Use **Sync now** to start immediately. The default interval is five minutes. Check that the channel permits the bot to read message history if a known message is missing. Missing permissions can produce empty responses.
5. Copy the channel ID shown under its name. In the project's **Connections**, edit **Discord channel IDs**, enter one ID per line and save. The project Inbox shows matching incoming messages. **Messages** counts unread messages from shared channels once and leaves their project unassigned. Reading a message in Tumnis affects only your Tumnis read state.

## Manage access

- Remove a selection to stop new imports. Removing a project link changes matching only. Use the existing purge controls to remove stored content.
- Rotate the bot token in Discord and replace it under **Details → Manage bot token**. Disconnect to remove the stored credential and stop syncing. Revoke the bot's Discord access separately.
- Keep message content, tokens and personal information out of diagnostics. A token is entered only in the Tumnis form and stored encrypted with the workspace key.

## What to verify on the first live connection

The implementation uses synthetic recordings and the [Discord REST API](https://docs.discord.com/developers/resources/message#get-channel-messages). The [provider decision](../adr/0014-discord-chat.md) lists the remaining account checks. On a test server, compare a selected channel and an unselected channel. Verify that only the selected message appears, an edit updates it in place and a repeat sync keeps its read state. Try a reply, a deletion and a revoked token.

- Text and announcement channels include public threads. Recent threads remain eligible for seven days after their latest activity. Private threads and group DMs are excluded.
- The initial import covers up to 30 days per selected channel. After an outage, sync resumes from each channel's saved position even if the outage lasted longer than the initial import window.
- A sync checks the newest 100 messages per conversation and fetches further pages for backfill and new history. Older edits and deletions can be missed. A missing item alone cannot establish deletion. The worker checks the individual message for Discord's unknown-message response.
- The connector ignores the bot's own messages, system notices, attachments and forwarded payloads. Imported text is untrusted and may be considered for task proposals. Review remains a human decision.
