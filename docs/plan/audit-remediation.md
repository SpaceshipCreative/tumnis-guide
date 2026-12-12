# Repair plan for the December 2026 application audit

Start from [the audit of 90f7c7b2](../APPLICATION-AUDIT-2026-12-12.md). The issue numbers below are local audit references. Each row is independently testable. Prioritize recovery of user data, then trustworthy daily work, then agent and release reliability. Keep destructive retention policy changes separate from repairs.

For each bug, reproduce it with a requirement-tagged regression test against the preceding commit, implement the smallest fix, run the focused tests and `make check`, and commit the green change before starting another. Keep existing assertions. Exercise live database behavior on disposable Postgres and check UI work at 375 and 1280 pixels. Follow the spec-first process for new work packages.

| Order | Audit issue and existing work | Acceptance evidence |
| --- | --- | --- |
| 1 | 01 · Protect previous folder contents (P0-28, REL-1) | Run the pinned copy tool repeatedly. Recover the original and a same-size replacement after truncation, and retain a file removed at source. Repeat against an isolated object store. |
| 2 | 02 · Back up the correct SFTP source (P3-14, REL-1) | Resolve the configured location to a remote, preserve its absolute root and avoid a same-named local folder. Verify opted-out folders stay excluded and missing remote configuration fails. |
| 3 | 04 · Deduplicate offline quick adds (P0-25, FR-3.10, REL-2) | Lose a successful response, advance beyond the 24-hour response cache and retry. One capture creates one task and one creation event. Distinct identical titles remain possible. Test reload and project scope. |
| 4 | 04 · Report non-durable captures (P0-25, FR-3.10) | Refuse a write after the IndexedDB open succeeds. Warn while the item is still in memory and verify retry and removal. |
| 5 | 05 · Retire work from purged projects (P3-09, FR-5.10) | Agree on retained history. Verify Today, task lists, search, recurrence and a subsequent tick after a purge, including retries and late events. Preserve audit records. |
| 6 | 06 · Ignore trashed tasks in plan actions (P1-11, FR-4.3) | Trash a scheduled task. Accept the remaining tasks once and reuse the free time on a swap. Confirm unrelated errors still roll back the transaction. |
| 7 | 07 · Make the whole day reachable (P1-11, FR-1.2) | Show the first five items and offer access to every additional manual block. Distinguish a failed plan read from an absent plan. Verify keyboard and phone behavior. |
| 8 | 08 · Protect plan edits (P1-12, REL-2) | Require a current version to move an existing block, preserve create semantics and prevent a self-swap from discarding acceptance. Check two competing clients. |
| 9 | 10 · Restore PDF evidence in agent packets (P1-17, FR-15.4) | Make the existing real Docling A1.5 step 4 pass and remove its expected-failure marker. Validate page 2, distractors and source scope. |
| 10 | 13 · Keep API method errors stable (P0-10, SAAS-1, GitHub #48) | Run the error contract and OpenAPI sweep with and without an installed frontend. Preserve unknown-path 404 responses and method-specific 405 responses with Allow. |
| 11 | 03 · Make backup status and retention truthful (P0-28, P3-09, REL-1) | Check missing and stale reports. Distinguish local, offsite and folder retention. Prove a restore chain before any expiration change. A change to ADR-0006 requires a new ADR. |
| 12 | 14 · Restore release evidence (P2-05, P0-05, P4-06) | Verify cancellation and single completion across a deployment. Prove the drill audit row, include daemon tests in traceability and separate pre-tag evidence from publication checks. |

## Follow-up after reliability fixes

- **09 and 11–12** — Page to the selected review item, expose the effective knowledge-search mode and deliver one complete provider-to-review journey using real recordings. Keep deferred providers out of the release claims.
- **15–16** — Measure first visible tasks, list requests per edit and dashboard readiness at 2,000 and 20,000 tasks. Preserve global due-date ordering and keyboard focus while bounding the first page.
- **17–18** — Track unsent event age, transaction duration and runner replay under a slow connection. Keep crash recovery and ordering checks in the load test.

Do not treat a local test result as evidence of live B2 expiry, a production restore, or a real model run. Record those separately in the [release checklist](../RELEASE-CHECKLIST.md).
