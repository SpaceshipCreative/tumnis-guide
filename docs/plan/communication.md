# Communication implementation plan

**Goal** — Start each workday knowing who needs an answer, what you promised and what you need from someone else. Arrive at a meeting with the evidence for those answers. Leave it with agreed next steps.

**Starting point** — P3-15 and P3-16 provide project clients, dated tasks, incoming messages, personal read state and saved meeting notes. The first increment here is P3-17. It works on records already in Tumnis. Live Granola and Inbox Zero access still requires account verification.

## How the pieces fit

| User question | Entry point | What changes it |
| --- | --- | --- |
| What haven’t I read? | Messages → Unread | Open a message or mark it read. Each user has a separate count. |
| What needs my judgment? | Review or project Inbox | Accept, link to existing work, assign a project or dismiss. |
| What have I promised? | Project Inbox → Follow-ups | Create or confirm a human task, then complete or reschedule it. |
| Who owes me an answer? | Waiting for client | Set an expectation and a check-in date. Confirm the response or change the reminder. |
| What do I need for this call? | Calendar → Meeting brief | Read the latest decisions, open requests and commitments, with sources. |
| What needs attention today? | Dashboard → Communication | The digest reflects changes to the underlying threads, tasks and reminders. |

Reading, replying and completing a task are independent. A message can be read, need a reply and describe two commitments. The unread badge counts that message once. An email address takes precedence over its company domain. An ambiguous sender stays in Messages without an automatic project assignment.

## Delivery order

The estimates are engineering effort for planning, excluding sign-in sessions and observation time. Revisit them after the first live recording. Future work packages are scoped below. Land their detailed red specs on their own branches before each implementation.

| Order | Work | Prerequisites | Estimate | Release evidence |
| --- | --- | --- | --- | --- |
| 1 | P3-17 · Track a saved meeting action | P3-16 | 1–2 days | Create from a note, reload, reopen the single linked task on phone and laptop. |
| 2 | P3-18 · Waiting for client | P3-17 | 2–3 days | A dated reminder survives a reload, can be postponed or resolved, and has no effect on task completion. |
| 3 | P3-19 · Daily communication digest | P3-18 | 1–2 days | A fixed-clock workday rolls over correctly. No stale or disconnected account looks caught up. |
| 4 | P3-20 · Pre-meeting briefs | P1-10, P3-18 | 2–3 days | A calendar event opens a sourced brief. An ambiguous event exposes no unrelated project context. |
| When sign-in is available | P3-01 → P3-04 Granola and P3-03 Inbox Zero, using P3-02 | One account session per provider, scrubbed recordings and decision records | 3–5 days | A real note and a real client thread arrive once, survive re-sync and reflect deletions. |
| After live inputs are verified | P3-06, P3-07 → P3-21 · Reconcile commitments | Verified connectors, Review and project agents | 4–6 days | One confirmed task can cite both a note and a thread. No proposal writes work before approval. |

The account work can start while the local pieces ship. A delay getting one account should leave the other provider's verification and all local workflows usable. The existing [provider work packages](../IMPLEMENTATION-PLAN-DETAILED.md#p3-01--provider-learning-tests-and-decisions) and [assumptions register](p3-02-provider-assumptions.md) remain the source of truth for connection details.

## 1 · Meeting actions become tracked work

In **Messages → Meeting notes**, open a saved note. A matched action offers **Follow up**. Show the suggested project, let the user select a matched client, prefill an editable title and require an explicit date. Cancelling writes nothing. Confirming creates a human task in the project Inbox and attaches the original note as untrusted context. The action then offers **Open task**.

- Match attendee addresses against active project clients. Ignore unknown guests, give an exact person priority over a domain and require all matches to agree. Show the note without a creation shortcut if a match is ambiguous. Never select an absent client.
- Normalize whitespace, omit empty items and collapse identical action text within one note. Use the note ID and normalized original action to derive a stable ID. A task rename, list reorder or repeated sync keeps the association. A materially edited line needs fresh review. A repeated phrase in another meeting has its own identity.
- Re-read the source and validate the project, action and contact inside the create transaction. Serialize confirmations on the note. An idempotent retry returns its original response. A second deliberate submission surfaces the existing task. A missing, disconnected or reassigned source cannot create a task from an old screen.
- Store the action identity on the task's context link. Reuse the existing task events, taint propagation, live updates and retention rules. Hard purging the note leaves the task and its purged-source marker. The action identity contains no recoverable copy of the note.

See [P3-17's implementation contract](../IMPLEMENTATION-PLAN-DETAILED.md#p3-17--meeting-actions-to-client-follow-ups) for the files, API and locked test order.

## 2 · Waiting for client

See the [P3-18 interface and tests](../IMPLEMENTATION-PLAN-DETAILED.md#p3-18--waiting-for-client).

In a project Inbox, record **Waiting for client** against an existing follow-up or a new request. Capture the contact, expected response, date requested, next check-in and optional task and source. Store these as project-scoped expectations in the tasks module. A promise to a client and a request to that client can coexist on the same task.

- Offer **Received**, **Check later** and **Cancel**. Preserve the original request date when the next check-in changes. Show age in days and the next date. Resolving one expectation leaves other expectations and the task unchanged.
- When mail is connected, a later inbound message on the same verified thread can flag a possible reply. Require confirmation before closing the expectation. A different thread from the same sender is insufficient.
- Use versioned, idempotent writes, workspace isolation and events. Exclude cancelled, resolved and archived work from current lists. Test two clients on one project, a removed contact, repeated clicks, simultaneous edits and an unrelated reply.

## 3 · A daily digest that leads to action

Add an in-app Dashboard section and a full list under Messages. Build a read model from the source records each time. Show **Needs my reply**, **Promises due** and **Check in with clients**. Sort overdue items first, then oldest request, with project and contact names. Open the relevant thread, task or expectation directly. Offer a next action from there.

Consider open commitments due on or before today and active expectations whose check-in has arrived. Use the workspace timezone and workday settings, refresh on source changes and when the day changes. Only verified reply state or an explicit human flag can add a thread to Needs my reply. If no reply feed is available, show that limitation while the other groups continue to work. Keep the unread count separate. Start with an in-app view. Optional scheduled delivery would require opt-in, counts-only previews and deduplication per workspace, user and local day.

**Check** — Test midnight, daylight saving transitions, weekends, rescheduling, completed tasks, archived projects, duplicate source records and a stale sync. Compare each total with its full filtered list.

## 4 · A brief before the meeting

Open **Meeting brief** from the dashboard calendar strip and project week. Use the event's verified project link or a single clear attendee match. Otherwise ask the person to choose a project before returning any client material. The planning module composes the view using public module APIs. Load it on demand.

Show the meeting time, participants, last approved decisions, recent relevant threads, open questions, unfulfilled promises and outstanding client requests. Link each item to its original and date it. Include the existing project brief even for a first meeting. Suppress inaccessible, removed and purged content. Begin with sourced excerpts. Any later model-written summary must honor local-only processing and cite every claim.

**Check** — Cover a first meeting, a recurring series, a rescheduled meeting, conflicting attendees, a cancelled event, stale sources and deletion while a brief is open.

## 5 · Bring in Granola and Inbox Zero

1. **Prove access first.** Run the P3-01 learning session for the chosen account. Confirm the signed-in identity, workspace, available tools, consent, refresh behavior, pagination and deletion semantics. Record only scrubbed examples with invented contacts. Document unsupported behavior before enabling a schedule. Keep any alternate ingestion route subject to the existing architecture decision.
2. **Granola.** Use the existing worker and connection framework with [Granola MCP](https://www.granola.ai/blog/granola-mcp). Begin with notes and action items from the active workspace, an explicit recording-consent notice and a short backfill. Basic covers the last 30 days of notes. Leave transcript ingestion off. Verify that post-meeting pulls and the periodic poll converge on one note. Prefer a stable calendar event reference, then check time and attendees. Route uncertainty to Review.
3. **Inbox Zero.** Start with read access to the selected mailbox and verify the self-hosted instance's actual [MCP permissions and tools](https://docs.getinboxzero.com/api-reference/mcp). Check whether Reply Zero status is exposed. Keep replies in Inbox Zero. Never request send access. Keep draft access separate and disabled unless explicitly chosen. Preserve the in-app workflow if automated reply data is unavailable.
4. **Reliability.** Test each real or recorded adapter and fake with the same contract suite. Verify token rotation, revoked access, rate limits, cursor recovery across a worker kill, deduplication and purge. Surface last successful sync and reconnect actions. Record no raw bodies in logs, sockets, notifications or diagnostics.

## 6 · One commitment with multiple sources

Use the existing matching and proposal workflow (P3-06 and P3-07) to bring candidates into Review. Show the supporting sentence, proposed owner, contact, requested deliverable, due date if stated, source links and any matching open tasks. Preserve unresolved details as unknown. Present **Link existing**, **Create**, **Dismiss** and **Choose project**. Require an explicit decision even for high-confidence matches.

Start by checking exact source identities, then suggest same-project candidates by contact, deliverable and dates. Attach new evidence through ContextItems. Keep both originals and never merge work across projects. Preserve a person's previous decisions through repeat imports. Surface changed dates, conflicting owners and substantially edited actions for review. An accepted bulk review should reuse the same single-item rules.

**End-to-end example** — Jo asks for a print proof on a call and repeats it by email. Track the action, then link the email to the same task. Jo also owes artwork, so set a separate check-in for Monday. On Monday the digest shows both obligations. Completing the proof leaves the artwork reminder active. Confirming Jo's reply clears only that reminder. The next meeting brief shows what happened and links to the evidence.

## Release checks

Keep the local spec and implementation branches separate until publishing is requested. Regenerate contracts, run spec guard, test workspace and project isolation, and check 375 px and laptop layouts with keyboard and screen-reader labels. Exercise client data only with synthetic or scrubbed records. Track median review time against the existing Phase 3 target of under 30 seconds per accepted task, duplicate tasks per confirmed source, and the age of overdue follow-ups. Measure from timestamps and IDs without storing extra message contents.
