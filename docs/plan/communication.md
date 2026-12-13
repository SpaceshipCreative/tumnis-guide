# Communication across projects

## Daily communication

| Question | Where to look | What clears it |
| --- | --- | --- |
| What have I missed? | Messages shows incoming client email and chat across active projects. | Reading a message in Tumnis clears its unread flag for that user. |
| What did we agree on? | Messages → Meeting notes shows stored summaries, attendees and action items. | Viewing a note leaves it available and never changes the unread count. |
| What needs a decision? | Review holds proposals and approvals. | A person decides. |
| What have I promised? | The project Inbox lists dated follow-ups. | Complete the task. Reading a message leaves the task open. |

A sender linked to two projects appears once in Messages. A person linked by address takes priority over a company domain. With multiple equally good matches, leave the message unassigned. No client content belongs in a sidebar count, push notification or socket payload.

Meeting notes shows all saved canonical notes, including ones with no project. Attendee addresses suggest a project only when all matched attendees point to the same project. Unrelated attendees contribute no match. A shared address blocks the suggestion. Opening the project takes you to its Inbox to record a follow-up. This view makes no external calls.

## Proposed Granola workflow

1. **Before the meeting**, show the last approved decisions, open questions and follow-ups for the project next to the calendar event. Include dates and links to the sources. A project with no previous meeting still has its brief.
2. **After the meeting**, fetch the Granola summary through the worker. Match the calendar event by time and attendees, then use linked clients to suggest the project. Ask in Review when the match is unclear. A meeting is one timeline entry, even when it appears in both Calendar and Granola.
3. **Review commitments** as separate items with owner, due date, source and the supporting sentence. Leave missing dates blank. Check existing tasks first. Offer to link a matching task, create a follow-up or dismiss. Re-fetching an edited note should preserve prior decisions.
4. **Close the loop** with a digest for the next workday. Group requests that still need a reply, promises due, and replies expected from clients. Show the age of each and offer a next action. Inbox Zero can own mailbox reply tracking and drafts. Sending stays with the user.

For example, if Jo asks for a print proof by Tuesday during a call and then emails the same request, show one proposed task with two sources. If Jo also promises updated artwork, offer a separate reminder to check back with Jo. Completing the proof should leave that reminder open.

## Connection and privacy

Live sync is a separate step under P3-01 and P3-04. [Granola's MCP guide](https://www.granola.ai/blog/granola-mcp) describes browser authorization at `https://mcp.granola.ai/mcp`. Access follows the signed-in user's active workspace. Basic covers the last 30 days of notes. Paid plans include transcripts and longer history. Start with summaries, an explicit consent screen, and a short backfill. Keep transcripts off by default. Confirm actual tools, account scope and refresh behavior with a scrubbed test meeting before scheduling unattended syncs.

Keep original recordings in Granola. Treat imported text as untrusted and follow the project's local processing and retention settings. [Inbox Zero](https://github.com/elie222/inbox-zero) already tracks replies through Reply Zero. Check which reply states its [MCP tools](https://docs.getinboxzero.com/api-reference/mcp) expose before designing a sync for them.
