# Tumnis Guide application audit

12 December 2026 · Snapshot `90f7c7b2` on `fix/audit-findings` · [Verification and limits](#verification-and-limits)

**Recommendation — continue controlled testing and hold the v1 release.** The core manual workflow is useful and responsive on the seeded workload. The main risks are recoverability, duplicate captures and inaccurate views of outstanding work. The same user who relies on Today to decide what to do next also needs to trust that a task was saved once, that archived work stays out of the way, and that a restore will bring back their files.

This is a repository and runtime audit of the single-owner, self-hosted product described in the [PRD](PRD.md) and [architecture](ARCHITECTURE.md). It covers the web app, API, worker, data paths, integrations, runner, profiles, deployment and release checks. Findings refer to the snapshot above. Some overlap with [owner decisions already on file](OWNER-ACTIONS.md). The audit adds runtime checks and separates product failures from missing test evidence.

## SWOT

| | What matters for this product | Implication |
| --- | --- | --- |
| **Strengths** | One deployable application, explicit module boundaries, tenant-scoped Postgres, a transactional outbox, versioned contracts and real database tests. The phone and laptop share quick add, review and planning. The warm dashboard met its one-second target in the sample. | Preserve these interfaces and use the existing fixtures to make the failure cases below permanent regression tests. |
| **Weaknesses** | The offline queue can duplicate work. Plan reads, individual edits and bulk actions disagree on which tasks exist. Purge can leave active tasks behind. The file backup path and the UI's retention message give more confidence than current evidence supports. | Close the reliability gaps before adding more automated inputs. |
| **Opportunities** | A single working source-to-review journey would make the connector framework useful. Document-aware retrieval could improve agent decisions. Paging and incremental rendering could make large workspaces feel as fast as the dashboard. | Ship one end-to-end connector with real recordings, give users a way to verify citations, and make list cost depend on what they see. |
| **Threats** | An operator can discover a missing backup only during recovery. Larger imports can amplify event lag and refetches. Changes to providers, models or workflow libraries can invalidate assumptions that pass with fakes. | Rehearse file and database recovery, monitor lag and run the pinned real dependencies on release candidates. |

## What to fix first

| Order | Work | Completion test |
| --- | --- | --- |
| 1 | Protect data and correct retention claims (01–03) | Restore a previous version and an SFTP-only file. Prove actual expiry and flag missing or stale backup evidence. |
| 2 | Make capture and purge reliable (04–05) | One capture survives the loss of a successful response and a long disconnect. Purged projects no longer drive active work. |
| 3 | Make Today and Review trustworthy (06–09) | Every saved block is reachable. Bulk acceptance works after trashing a task. Stale edits fail safely and a deep link focuses only its intended item. |
| 4 | Close knowledge, API, deployment and release gaps (10–14) | Retrieve the real PDF passage, enforce API contracts in the packaged app, exercise an approval across deployment and prove recovery on a release candidate. Publish an accurate feature list. |
| 5 | Reduce list cost and monitor background capacity (15–18) | Render a bounded first page and measure event, connection and replay behavior under load. |

**Evidence key.** *Reproduced* means the behavior occurred with synthetic data in this audit. *Code review* describes a path found in the snapshot without reproducing every consequence. *Known* indicates an existing decision, deferred feature or expected failure. Priority reflects user impact and urgency. A high-priority risk can be conditional on the storage backend or feature in use.

## Data protection and task integrity

### 01 · High · A folder backup can overwrite the last good copy

**Reproduced.** I ran the repository's script with its pinned rclone image against a local folder and an isolated MinIO bucket. Both destinations contained 15 bytes after the first copy. Emptying the source file and repeating the copy left **zero bytes** at the same name in both destinations. The separate [deletion check](../scripts/drill/rclone_copy_check.sh) passed against MinIO. A missing filename and a changed file behave differently. The [backup script, lines 6–19](../deploy/rclone/folders-backup.sh) claims that both deletion and emptying are protected. [rclone copy](https://rclone.org/commands/rclone_copy/) retains destination-only files but updates changed ones. A versioned remote may still have recoverable older bytes.

**Action.** Require a verified version history or dated snapshots for the promised recovery window. Document how to select an older version, including when the source has been overwritten or truncated. Exercise absent, truncated and replaced files through [the nightly job](../scripts/backup/folders.sh) and verify the restored bytes against the original checksum.

### 02 · High · The folder manifest loses the SFTP host

**Code review.** [Backup source generation, lines 2207–2247](../backend/tumnis/modules/knowledge/api.py) creates an rclone remote for S3. It emits a plain path for everything else, including [SFTP, lines 548–558](../backend/tumnis/modules/knowledge/adapters/sftp.py). The [copy loop, lines 24–42](../scripts/backup/folders.sh) passes that path through. Without a matching mount the backup can fail, or read an unrelated local folder of the same name. The [manifest test](../backend/tumnis/modules/knowledge/tests/integration/test_backup_sources.py) exercises server paths.

**Action.** Resolve each SFTP location to a configured [rclone SFTP remote](https://rclone.org/sftp/) or another explicit transfer mapping. Fail clearly if the mapping is absent. Restore a remote-only marker file while a same-named local decoy exists. Verify the selected project and contents for every supported storage type.

### 03 · High · The 35-day expiry and backup health indicators are unreliable

**Known and code review.** The [purge dialog, lines 13 and 65–70](../frontend/src/components/settings/connections/PurgeDialog.tsx) gives a fixed 35 days. [Repository 2 configuration, lines 17–28](../deploy/pgbackrest/pgbackrest.conf) deliberately leaves expiry disabled. The [operator instructions](OPERATIONS.md#backups) describe deletion after an object is hidden or replaced. A current object that remains visible never starts that countdown under the specified [Backblaze lifecycle rules](https://www.backblaze.com/docs/cloud-storage-lifecycle-rules). The nightly folder job is separate again. No live bucket was inspected.

[Readiness, lines 43–57](../backend/tumnis/core/ops_status.py) returns healthy when no status row exists and does not check the age of a successful result. This is expected for some previews. In production a check that never runs or stops updating can also appear healthy. The [worker](../backend/tumnis/worker.py) schedules backup checks only in production. A fresh install starts with backups off.

**Action.** Describe actual retention in the UI until expiry is proven. Reconcile the offsite design with [ADR-0006](adr/0006-pgbackrest-compose-postgres.md) before changing it. Validate that retained full backups, dependent backups and WAL still restore before any expiry action. Expose last success, age, disabled and unknown status separately for the database and project files. Test a clean install, stopped checker, missed folder job and a restore across the retention boundary.

### 04 · High · A lost quick-add response can produce two tasks

**Reproduced in Chromium.** The browser sent a quick add. The server committed it and returned 201, but the test withheld the response from the page and simulated a connection failure. I advanced the isolated server clock by 25 hours. The queue retried with the **same idempotency key** and received another 201. Both distinct task IDs returned 200. This violates [FR-3.10](PRD.md#functional-requirements) even though the generic 24-hour replay window follows REL-2.

The [queue, lines 229–287](../frontend/src/machines/offlineQueue.ts) can outlive the [server replay record, lines 52 and 158–193](../backend/tumnis/core/idempotency.py). The [23-hour warning](../frontend/src/components/quickadd/PendingMark.tsx) describes the risk without stopping the resend. A second, **code-level risk** occurs when [IndexedDB opens but a write fails, lines 58–89](../frontend/src/lib/idb.ts). The fallback is memory only and the persistence flag still reflects the successful open. Closing the tab can lose that capture.

**Action.** Give offline captures a stable, workspace-scoped client ID with durable uniqueness beyond the response cache. Reconcile an uncertain outcome before resending. Do not deduplicate by title. Surface a failed durable write immediately. Test a lost response on each side of 24 hours, reload, two tabs, refused storage and two intentional captures with the same title.

### 05 · High · A completed project purge leaves active work

**Reproduced.** I created a project, a Today task and a daily recurrence, archived the project and requested its purge. After the job reported `done`, the project returned 404. The task still returned 200, was in Today, the project-filtered list and search, and its recurrence was still listed. I did not observe the next recurrence tick. Keeping historical references can be intentional. The problem is that work still appears active for an inaccessible parent.

[Project deletion, lines 999–1030](../backend/tumnis/modules/projects/api.py) and [the purge workflow, lines 60–64](../backend/tumnis/modules/projects/workflows.py) leave the [task reads, lines 610–642 and 2759–2790](../backend/tumnis/modules/tasks/api.py) and [search subscribers](../backend/tumnis/modules/search/events.py) without a complete transition. The confirmation text promises a permanent project deletion and mentions retained task links.

**Action.** Define which history survives. Hide retained work from active views, disable recurrence, update the search projection and handle delayed events through the owning modules. Test a retry, a subsequent day tick, late indexing, direct reads, Today, search and all linked records before reporting purge completion.

## Daily work and review

### 06 · High · An invisible trashed task blocks Accept all

**Reproduced twice through the API.** Schedule six distinct backlog tasks in free half-hour blocks. Trash one of them. Reading the day now returns five tasks, but `POST /v1/plan/{day}/accept-all` returns **404 not_found**. A remaining task checked afterward was still in Backlog.

[Plan rendering, lines 1124–1175](../backend/tumnis/modules/planning/api.py) filters missing tasks. The [acceptance loop, lines 1271–1314](../backend/tumnis/modules/planning/api.py) checks the plan item's own flags, then opens each underlying task. A stale item can abort the transaction. The same file already filters live IDs when placing manual blocks. The swap path also computes occupied time from other item rows without that filter.

**Action.** Use the same definition of live work for listing, placement, swap and acceptance under the day lock. Skip inactive records and keep real failures visible. Verify that each visible eligible task transitions exactly once, including with only two initial tasks, when all are trashed, when a task is restored, and when deletion races the action. The [implementation plan](IMPLEMENTATION-PLAN-DETAILED.md) also specifies an uppercase A shortcut for Accept all. I found only [single-item shortcuts](../frontend/src/components/dashboard/PlanItem.tsx) in the dashboard and no production UI caller of the bulk operation.

### 07 · High · Today can hide a saved block or silently lose the plan

**Reproduced.** Six non-overlapping PATCH requests each returned 200. The plan API returned six live items. Chromium rendered five plan blocks. [Automated planning, lines 128–163](../backend/tumnis/modules/planning/rules.py) enforces the five-item limit. [Manual scheduling, lines 606–691](../backend/tumnis/modules/planning/api.py) allows the sixth. [TodayPanel, lines 36–42 and 167–205](../frontend/src/components/dashboard/TodayPanel.tsx) truncates the plan and suppresses the overflow link whenever a plan exists. FR-1.2 calls for a focused 3–5 item panel. The sixth block has no way into that list even though it occupies calendar time.

A simulated 503 on the day's plan read also produced the regular Today fallback. The component distinguishes a failed task read but ignores the plan error. With no ordinary Today tasks the same branch can say “Nothing planned for today.”

**Action.** Keep five prominent items and link to every additional scheduled block, or reject excess placement before saving if five is a hard limit. Distinguish a missing plan from an unavailable one, show a retry and label any fallback list. Verify 0, 5 and 6 blocks and 404, 503 and offline reads at both widths.

### 08 · Medium · Moving a block can bypass conflict detection

**Reproduced.** A second PATCH moved an existing block to a different time without a version. It returned 200 with the new timestamp. A swap of a task with itself also returned 200. [Scheduling, lines 638–691](../backend/tumnis/modules/planning/api.py) only checks a supplied version. Serializing writes does not tell a stale tab that another tab moved the block. [Swap, lines 1360–1407](../backend/tumnis/modules/planning/api.py) excludes the current row from the duplicate check and can reset acceptance as part of replacing it.

**Action.** Distinguish creation from updates, require the version for changes under REL-2 and return the current item on conflict. Reject a self-swap or guarantee it makes no change. Test two tabs creating and moving the same item and a self-swap after acceptance.

### 09 · Medium · Review and Settings can strand records past the first page

**Code review.** [Review reads](../frontend/src/components/review/queries.ts) stop at 200. [Focus selection, lines 180–216](../frontend/src/components/review/ReviewQueue.tsx) falls back to the first item when a requested ID is absent. A deep link to item 201, an already resolved item or an item outside the current filter could direct keyboard actions to a different decision. This is separate from the timed browser tests below. [Settings queries, lines 31–47](../frontend/src/components/settings/queries.ts) also use fixed first pages for sessions and dead letters (50), keys (200), runners and profiles (100).

**Action.** Fetch the selected item directly within the caller's scope or page to it. Explain unavailable targets and withhold decision shortcuts until the intended target is clear. Add pagination to administrative lists. A snooze expires in [the server query](../backend/tumnis/modules/tasks/review.py) at read time, while the [client](../frontend/src/queryClient.ts) disables refetch on focus. Schedule a refresh when the next item is due. Verify 201 open reviews, a resolved link, 51 dead letters and a snoozed item becoming due while the tab stays open.

## Knowledge, product scope and release evidence

### 10 · High for delegated work · A real PDF table is searchable but absent from the agent packet

**Reproduced, known A1.5 step 4.** The optional real Docling suite extracted three chunks from the rate card. Direct search for “senior designer” found the table and correct page. The [task packet acceptance case, lines 141–175](../backend/tests/acceptance/test_a1_5_pdf_to_packet.py) passed its brief assertion and failed with **zero** matching table passages where one was required. I ran the existing expected failure as a normal assertion to check the reason. The fake-backed browser journey passed.

The [chunk index, lines 87–113](../backend/tumnis/modules/knowledge/migrations/0006_extraction.py) uses the heading path and text. The [known real heading](OWNER-ACTIONS.md) is “Rates”, without the document title. [Packet retrieval, lines 3321–3368](../backend/tumnis/modules/knowledge/api.py) derives the query from the task and project. A citation may be missed even though extraction succeeded.

**Action.** Give the document title an appropriate secondary weight, keep page and source references, and align fake headings with the real extractor. Test this PDF and unrelated tables with similar headings, with and without embeddings. Keep the existing acceptance assertion.

### 11 · Medium · Search behavior depends on the entry point

**Code review.** [FR-15.3 and FR-15.4](PRD.md#functional-requirements) describe combined search and automatic passage retrieval. The [REST route, lines 526–558](../backend/tumnis/modules/knowledge/router.py) and [MCP implementation, line 87](../backend/tumnis/modules/knowledge/mcp.py) use the paginated full-text query. [The hybrid path and full-text fallback, lines 3219–3356](../backend/tumnis/modules/knowledge/api.py) exist separately for passage selection. [Global search, lines 40–47](../backend/tumnis/modules/search/api.py) covers tasks and projects only. Enabling embeddings alone does not make all search surfaces semantic.

**Action.** Make the search scope and effective mode visible. Offer a discoverable knowledge view with page citations and consistent ranking across REST and MCP. Keep remote embedding calls in the worker. Test a paraphrase with no shared keywords, missing embeddings, exact terms, pagination and project boundaries.

### 12 · Medium · The capture roadmap exceeds what a user can configure

**Known scope gaps.** The [changelog](../CHANGELOG.md#not-in-this-release) explicitly defers seven packages. They cover provider learning tests, Inbox Zero, Granola, inbound chat, task matching, proposals and Google Docs. [The shared connector registration](../backend/tumnis/modules/integrations/adapters/__init__.py) exposes a fake-only provider. Calendar, GitHub, Coolify, outbound notifications, vaults and linked S3 sources have separate paths. Inbound capture from a meeting or conversation through to a reviewed task is incomplete.

The [owner backlog](OWNER-ACTIONS.md) also records API-only settings for GitHub, Coolify, planning, focus and triage, and missing original-file access for some synced sources. The [delete-at-source dialog](../frontend/src/components/project/DeleteAtSourceDialog.tsx) has no production UI caller in this snapshot. The [usage counter map](../backend/tumnis/modules/usage/rules.py) covers task and project creation, decisions and GitHub requests. The PRD's workspace counters for runs, run minutes, ingested items and storage are absent from that map. Other operational metrics exist.

**Action.** State the supported scope in onboarding and release notes. Prioritize one real provider from consent through incremental sync, deduplication, suggested task, human decision, disconnect and purge. Expose common settings and explain read-only or unavailable files. Decide which usage counters are necessary for the single-owner release. Keep the PRD aligned with that choice.

### 13 · Medium · Serving the frontend changes API method errors

**Reproduced with a controlled comparison.** With `frontend/dist` present, the [error contract test](../backend/tumnis/core/tests/integration/test_errors.py) got 404 instead of 405 on a known resource, including on a targeted rerun. The [OpenAPI suite](../backend/tests/contract/test_openapi_fuzz.py) reported the same unsupported-method problem in **64 subtests**. The packaged app also answered 404 to a HEAD request for the known projects list. In a clean archive of the same commit without `frontend/dist`, the two tests and all 185 subtests passed. These 65 reported failures share one integration issue.

[The application, lines 62–76 and 271–274](../backend/tumnis/app.py) conditionally mounts a catch-all at the site root. That handler can return 404 before the API's [method error handling](../backend/tumnis/core/errors.py) runs. Clients cannot reliably tell a missing endpoint from an unsupported operation.

**Action.** Keep API paths out of the UI fallback. Run the same contract checks with the built frontend mounted and absent. Require a 405, the correct allowed methods and the standard problem body where applicable for known resources, while preserving 404 for unknown paths. See [RFC 9110 §15.5.6](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.5.6).

### 14 · High before release · Several green checks leave important questions open

| Check | Finding | Required evidence |
| --- | --- | --- |
| Deployment during approval | Running [the expected failure, lines 60 and 115–134](../backend/tumnis/modules/agents/tests/integration/test_approval_deploy.py) as an ordinary test reached approval on v2 and a running task. The helper then called `DBOSClient.get_workflow_status`, absent in installed DBOS 3.1.0. The cancellation and final success checks never ran. | Use the supported [DBOS client workflow handle](https://docs.dbos.dev/python/reference/client) in the helper. Keep the assertions intact and demonstrate that v1 was cancelled and the run finished once. No evidence here that an approval was lost. |
| Recovery | The [production workflow](../.github/workflows/restore-drill.yml) calls pytest normally. Its [audit-row check, line 27](../backend/tests/acceptance/test_a0_4_restore_drill.py) is a strict expected failure. Under [pytest's strict semantics](https://docs.pytest.org/en/stable/how-to/skipping.html#strict-parameter), a good row can fail the job as an unexpected pass and a bad row can be marked expected. The [drill script](../scripts/drill/restore_drill.sh) separately enforces timing and restore checks. | Prove the row on a real drill and retire the marker through the repository's process. Verify exactly one matching row, data loss under 15 minutes and restore under an hour. |
| Requirements | The [collector, lines 110–118](../scripts/ci/traceability.py) omits daemon pytest tests. The report listed 137 scheduled requirements, zero unknown IDs and six open. Five correspond to deferred capture work (FR-14.8, FR-15.9, FR-6.2, J4, J5). SEC-8 already has tests in [security](../daemon/tests/test_security.py) and [worktree](../daemon/tests/test_worktree.py). No [phase](plan/work-packages.yaml) is marked done, so the missing-in-done gate covers no completed phase. | Include the daemon, identify the release scope and require passing evidence for that scope. Show expected failures separately from passing tests. |
| Release process | All 13 [release checklist](RELEASE-CHECKLIST.md) rows are pending in this checkout. The [gate, lines 35–67](../backend/tests/meta/test_release_checklist.py) asks for all links on a release branch. Rows 5, 6, 7 and 13 depend on release assets, rehearsal or the tag itself. | Separate pre-tag evidence from post-tag verification, with a final publication gate. Pending rows reflect missing recorded evidence, not 13 observed product failures. |

One additional maintenance issue surfaced repeatedly. DBOS warns about duplicate registration of `list_workspaces` in [audit](../backend/tumnis/core/audit_workflows.py), [tasks](../backend/tumnis/modules/tasks/workflows.py) and [Coolify](../backend/tumnis/modules/coolify/workflows.py). Consolidate the common step or use durable, distinct names with a migration plan for in-flight runs. No wrong dispatch was observed.

## Performance and capacity

The [product budget](PRD.md#non-functional-requirements) names 10 projects and 2,000 tasks. I used that seeded set for the browser measurements and reseeded before the k6 runs. These are local measurements on a shared host, with synthetic providers. The server request timings exclude AI completion. The browser timings include client work.

| Measurement | Result | Interpretation |
| --- | ---: | --- |
| Dashboard ready, 1280 × 800 | 951 ms initial, warm samples 755, 958, 689 ms | Warm median **755 ms**, under 1 s. The app mark covers projects and Today, not every panel. |
| Phone cold open, 375 × 812 | A0.6 passed | Quick add and review each met the 3 s assertion in that run. |
| Initial JavaScript | 197.0 KB gzip | 3 KB of headroom under the 200 KB budget. The generated SDK chunk alone is 39.6 KB. |
| k6 quick-add POST | p95 **30.3 ms** | Under the repository regression limit of 218 ms. |
| k6 projects and Today | p95 **17.8 ms** and **16.2 ms** | Limits of 70 ms and 68 ms. |
| k6 project typeahead | p95 **9.7 ms** in quick add and **7.2 ms** on the dashboard | Both under 61 ms. |
| All Tasks | **10** sequential pages, **1,567,296** body bytes and **12,154** total page elements | The last response arrived at 1,147 ms. All 2,000 rows were present at a 2,333 ms observation including a short settling delay. That observation is not an exact first-render time. |

The repository's [quick-add](../perf/k6/quickadd.js) and [dashboard](../perf/k6/dashboard.js) scenarios ran at 5 captures/s for 30 s then 2 dashboard rounds/s for 20 s with k6 2.3.0. **425/425 checks passed**, with no failed HTTP requests. I used the isolated Compose network and a temporary in-memory file for the synthetic credential in the k6 helper. Scenario code, [baseline](../perf/baseline.json) and [thresholds](../perf/k6/limits.js) were unchanged. A separate browser run on a contended host can be much slower.

### 15 · Medium · All Tasks pays for the entire workspace before displaying anything

[The list, lines 33–72 and 87–109](../frontend/src/routes/tasks.tsx) follows every cursor, validates each page twice, sorts the entire collection locally and renders every row. [The API, lines 623–642](../backend/tumnis/modules/tasks/api.py) calculates a separate count on each page even when the caller discards it. [Live task updates](../frontend/src/lib/live-map.ts) invalidate task lists. [ETags, lines 59–80](../backend/tumnis/core/etag.py) save transferred bytes but require a fully built response.

**Action.** Add stable server ordering by due date, priority, title and ID, with undated tasks last. Render the first page immediately, then fetch on demand and limit mounted rows. Validate once and avoid repeated counts. Target updates to affected pages. Test global ordering, keyboard navigation, scroll restoration and work per edit at 2,000 and 20,000 tasks. A first page should require one task-list request.

### 16 · Medium · Dashboard readiness depends on secondary reads

The initial dashboard observation included 16 API responses, including refreshes. [The route loader, lines 36–75](../frontend/src/routes/index.tsx) waits for a group including deployment status, review count and other supporting reads. Its pending component is blank. [The dashboard mark, lines 139–147](../frontend/src/components/dashboard/DashboardPage.tsx) is narrower than the experience of seeing a complete plan. A user's perception can diverge from a passing mark.

**Action.** Render the shell promptly and prioritize workspace time, focus rules, Today and projects. Let ancillary panels resolve independently and coalesce overlapping mutation and live invalidations. Track time to a usable plan, request count per action and the cold phone budget. Delay one secondary endpoint in a test and verify that the user can still start work. Keep new SDK and editor code out of the initial bundle where possible.

### 17 · Medium · Backlogs can delay events and complicate recovery tests

**Observed under load.** An early combined browser run passed the phone load test, then four resets returned 503 and a further test timed out. During the load fixture I observed 1,443 pending outbox records at one sampling point and a transaction open on the outbox claim. The [relay, lines 245–264](../backend/tumnis/core/events.py) claims up to 100 records and awaits direct work or enqueueing for each subscriber in one transaction. [Test reset, lines 155–189 and 312–332](../backend/tumnis/core/testing_routes.py) needs exclusive locks within a time budget. The evidence indicates test-stack contention. It does not establish a production deadlock.

**Action.** Keep timing and functional runs isolated as CI does. Quiesce workers before reseeding. Track oldest unsent event, batch duration, worker drain rate and pool wait. Benchmark smaller batches under slow subscribers while preserving crash recovery. Include concurrent extraction and deploy overlap. The [owner's possible pool ceiling](OWNER-ACTIONS.md) is 155 connections versus [100 configured](../deploy/postgres/postgresql.conf). Pools grow on demand, and exhaustion was not observed.

### 18 · Medium for long runner outages · Queued log writes get steadily more expensive

**Measured.** I inserted 10,000 synthetic log messages into each of two fresh instances of the daemon's own local outbox. Each message carried 320 characters of log text. Median write time rose from **0.062 ms** for the first 1,000 to **1.67 and 1.66 ms** for the last 1,000, about 27 times slower. Reading and decoding all 10,000 took 48–50 ms before any network sends.

[The daemon, lines 100–130 and 168–171](../daemon/tumnis_daemon/outbox.py) sums stored sizes for each write and loads all unacknowledged bodies at once. [The send path](../daemon/tumnis_daemon/state.py) does the write synchronously. [Reconnect, lines 144–147](../daemon/tumnis_daemon/main.py) replays before starting heartbeat and receive loops. Slow connections add more delay.

**Action.** Maintain a transactional byte counter with reconciliation, replay in ordered batches and allow heartbeats and acknowledgements during a long drain. Exercise interruption, ordered replay, log gaps and deduplication near the size limit. Preserve non-droppable results.

## Verification and limits

The inventory spans [15 registered modules](../backend/tumnis/core/modules.py), [187 OpenAPI operations on 154 paths](../schemas/openapi.json) and [19 MCP tools](../schemas/mcp/v1/tools.json). I reviewed cross-module contracts and selected high-impact paths in depth. The counts describe the inventory, not the number of individually exercised end-user journeys. Tests used a local build, disposable seeded stacks, PostgreSQL 18 with pgvector, DBOS workers, service containers and fake external adapters where configured. No production data, code changes, assertion changes or marker changes were required.

| Check | Observed result |
| --- | --- |
| `make check` | Passed in **421.89 s** alongside other suites. This exceeds the repository's 60 s local goal. All 10 import contracts held. Backend 2,114 passed and 1 optional skip, daemon 69 passed, profile harness 124 passed and 236 skipped, Vitest 456 passed, Node 2 passed. |
| Backend coverage rerun | [Gates](../scripts/ci/coverage_gates.py) passed. Rules and MCP combined covered 3,098 of 3,265 executable lines (**94.9%**). Planning, focus, decisions and task `rules.py` each covered 100% of lines. This does not measure every edge case across modules. |
| Contracts without integration | 703 passed. One real Piper test skipped without its endpoint. |
| `make test-int` | The parallel stage was **red** after 18 minutes. It reported 2,096 tests passed, 121 subtests passed, 68 failures including 64 subtests, 1 setup error, 16 skips and 1 expected failure. I ran the serial stage separately and its test passed. See the reconciliation below. |
| Real Docling group | 13 passed and 1 expected failure. Running the expected failure without its exemption confirmed missing packet evidence (10). This separate run covered the Docling tests skipped in the default environment. |
| Browser journeys | On a dedicated stack, the functional selection at phone and laptop widths had **65 passes, 6 skips and 3 timeouts**. The mid-run question, push deep link and AI labeling cases all passed on targeted reruns with their original thresholds. The question and label each failed once more before passing. The first combined run with performance tests had reset contention (17) and was stopped early. |
| Profiles and traceability | 37 cases loaded, the harness reported zero mapping gaps and the hostile index was current. The 236 model-dependent checks were skipped locally. Traceability completed with the six open IDs discussed in 14. |
| Build and load | The frontend build, initial bundle budget and both k6 scenarios passed. The full homelab timing and Lighthouse suites were not completed. |

### Reconciliation of the integration failures

- **65 method-contract failures** came from one error test and 64 OpenAPI subtests. The comparison with the frontend absent is in 13. Serving the UI and API together needs its own regression gate.
- **Two additional failures passed in isolation.** The typeahead test initially measured 100.4 ms at p95 against a 100 ms limit. The S3 folder-sync fixture failed on warnings about a still-running subprocess and unclosed transports. Its rerun passed. The timing evidence alone cannot distinguish machine contention from a regression.
- **One repeatable test timeout remained.** The [rclone integration fixture](../backend/tumnis/core/tests/integration/test_rclone.py) reached its 180 s subprocess timeout twice on rootless Docker. Repeating its deletion drill directly on the isolated Compose network against MinIO passed. The runner should close its child process on timeout and verify the container-to-host route. The separate truncation defect in 01 reproduced on both destinations.
- **One setup error cleared on rerun.** Docker failed to bind a port that was already in use. The upload quarantine case passed on rerun. The approval-across-deployment expected failure is described in 14.
- **The 16 skips** comprised 13 Docling cases rerun separately, two production extract-image checks and a live Backblaze write test.

### What remains unverified

This audit did not operate production, perform a real offsite restore, test a live provider account, run the actual Hermes models on the homelab, complete a second-person installation, inspect branch protection or publish a release. Chromium at two widths does not establish physical-device, Safari, native push or full accessibility behavior. The review used existing engineering checks and is not a penetration test, a dependency clearance or a security certification.

For a release decision, record the actual backup and restore results, rerun the failing paths with the packaged application, and require the relevant model and provider evidence for the features advertised. A green default unit suite alone cannot establish those results.
