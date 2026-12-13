# Tumnis Guide UI and UX audit

12 December 2026 · Baseline `3e62f9cc` · Web app and installed-app journeys

## What changed for the user

The first thing on the dashboard is now the work for today. Opening a title shows the details without starting the task. Quick add has its own space in the phone bar and a visible button on a laptop. A review link either reaches the requested decision or explains why it is unavailable.

The work follows the [product's UX principles](PRD.md#ux-principles) and [ADR-0012](adr/0012-visual-design.md). It keeps the six destinations, quiet default, five-item Today limit, local fonts and existing light and dark themes. FR-3.7 schedules filters and saved views for v1.1. This pass exposes the existing project and status URL parameters as controls ahead of that milestone. It adds no saved views.

## Findings and fixes

| Priority | Evidence from the original interface | What changed | Regression coverage |
| --- | --- | --- | --- |
| High | A review link missing from the first 200 items could put keyboard focus on a different decision. Enter could then act on that item. | Follow the queue cursor until the linked item is found. Explain missing links, leave no unrelated card automatically selected and offer a retry if loading fails. Ordinary visits load later pages on demand. | T-P1-13-41–43 |
| High | A rejected network request left the sign-in or setup form busy. At verification, a mistyped account had no obvious way back. | Both forms recover from connection errors. Returning to sign-in preserves the email, clears the password and focuses the password field. Setup shows the password requirement before submission. | T-P0-13-41–42 |
| High | At 375 px the floating plus covered part of a Start button. On a laptop, capture depended on knowing the shortcut. | Reserve a central slot for capture in the phone bar. Show Quick add and the shortcut in the desktop header. Opening the project picker offers available projects immediately. Even at 320 px, each destination has at least 44 px of width. | T-P0-25-41, T-P0-22-41 |
| High | A dashboard task offered Start without a way to inspect the task first. An unsuccessful status change could leave the user guessing. | Task and plan titles open the existing drawer. A failed status update shows a retry message beside the task. Version conflicts keep the existing conflict flow. | T-P0-23-41, T-P0-23-43, T-P1-11-41 |
| Medium | Three project tiles crowded a single row on the laptop. The phone dashboard project links were 22 px tall. | Give Today the wider column. Stack project summaries with open counts, named health states and milestones. Project names and counts each open the project. Activity stays collapsed initially. | T-P0-23-42, T-P0-23-10, APP-F02 |
| Medium | The task list could be filtered only by changing the URL. Each title was a 24 px link. | Project and status controls work together, survive reloads and reset with Show all. Each row links to the task and displays its status in words. | T-P0-24-41 |
| Medium | A 768 px tablet left just 200 px for the project composer. On phones the prompt cut off the only submit instruction. The AI label measured 34 px wide. | Use the Context sheet below 1024 px, giving the composer 520 px at tablet width. Give the composer a full row on narrower screens and explicit Add task and Send question buttons. Keep Enter working. Enlarge the label to at least 44 px on phones. | T-P0-24-42–44 |
| Medium | Search had no visible dismissal control or route from the short result list to the full filtered view. Some result links were 40 px tall. | Add Cancel, restore focus, carry the query into View all results and enlarge result links. Quick add and Search make the underlying page inert. | T-P0-25-42–43 |
| Medium | Every tab said Tumnis Guide. Navigating away from Account removed the active Settings indication. | Name tabs by destination and settings section. Exclude private task names and search text from titles. Keep Settings selected for all its sections and keep the section list available alongside long forms. | T-P0-26-41 |

## How the interface was checked

The baseline and revised app used seeded data on isolated test stacks with PostgreSQL and fake external services. The audit covered keyboard navigation, direct links, writes, recovery, reading order, target dimensions, overflow and visual hierarchy. The production frontend was exercised in Chromium at 375 × 812 with touch emulation and at 1280 × 800. The project workspace, dashboard and workspace settings received additional checks at 320, 768 and 1024 px.

- **Daily work** included sign-in, the ordinary dashboard, ten projects, a published plan, Quick add, project suggestions, empty and populated search palettes, full search, project list, task list, task drawer and review queue.
- **Project views** included tasks, board, calendar, inbox and activity.
- **Settings** covered all 18 sections. The keyboard-scrollable board and tables can scroll inside their own regions.
- **Recovery and safety** used a dropped connection, a failed status write, a missing decision link, and a two-page queue with an explicit cursor. The cursor test simulates a page boundary with two small pages. It does not benchmark a production queue.

The permanent regressions are in [usability.spec.ts](../frontend/e2e/layout/usability.spec.ts), [touch.spec.ts](../frontend/e2e/layout/touch.spec.ts), [SetupConnection.test.tsx](../frontend/src/components/auth/SetupConnection.test.tsx), [TodayAction.test.tsx](../frontend/src/components/dashboard/TodayAction.test.tsx) and [ReviewPagination.test.tsx](../frontend/src/components/review/ReviewPagination.test.tsx). Existing assertions remain unchanged.

## Verification

- The accessibility sweep covered 36 screens and states in light and dark at each primary width, plus nine additional checks at the narrower and intermediate widths. All 153 captures had zero axe violations and zero horizontal page overflow. The laptop dashboard stayed 800 px tall in the standard, ten-project and published-plan cases. Longer lists scroll inside their panels.
- The full browser run passed 105 tests with 11 skips. Five additional touch checks passed, with one skip. Those skips are for the other viewport. The timings for dashboard paint, Quick add and Review met the existing budgets on the 2,000-task fixture.
- After adjusting Search focus, 26 layout and interaction cases passed again with four viewport skips. A separate browser pass checked Tab, Shift+Tab, Escape, focus restoration, inert background content and axe results in both themes at both widths.
- `make check` passed with 474 frontend tests in 191 files. It took 3 min 5 s on this host, above the 60 s target. The run used `umask 022` because the host default of `002` caused an unrelated permission mismatch in the daemon archive test. The optional Docling and homelab suites were skipped.
- The production build passed the bundle check at 199.1 KB of initial JavaScript, gzipped, against a 200 KB ceiling. The margin is small. Vite warned that its Tailwind transform could leave CSS source maps inaccurate.
- The interface uses existing API calls. No dependency, backend, generated client or schema changed.

## Remaining work, in priority order

1. **Large workspaces.** Review paging addresses the decision-targeting part of [application audit finding 09](https://github.com/SpaceshipCreative/tumnis-guide/blob/cc5816e7f2b754f0a16053a7bf35758bcbe3250b/docs/APPLICATION-AUDIT-2026-12-12.md#09--medium--review-and-settings-can-strand-records-past-the-first-page). Session, key, dead-letter, runner and profile lists still have first-page limits. Project options use the existing 200-project query. Test with more than a page of each and check snoozes that expire while the tab stays open.
2. **Large task lists.** The cross-project list still reads every matching page before sorting by due date. Measure time to first usable row on a slow connection before choosing a server-side ordering and pagination strategy.
3. **Plain language and touch.** The provisioning card still exposes codes such as `no_runner` in its tested explanation. Pair the code with a concrete recovery step. Check the effective tap area of small checkbox and radio labels in dense settings on actual devices.
4. **Device testing.** Automated checks cannot establish accessibility conformance. Test VoiceOver, TalkBack, text enlargement, the on-screen keyboard, safe areas and a real installed PWA over the VPN. No production accounts or remote services were used for this audit.

## Implementation references

The dialog and picker follow the [WAI-ARIA modal dialog](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/) and [combobox](https://www.w3.org/WAI/ARIA/apg/patterns/combobox/) interaction patterns. Queue paging uses the generated client and [TanStack Query infinite queries](https://tanstack.com/query/latest/docs/framework/react/guides/infinite-queries). The scope and limits of automated checks follow [Playwright’s accessibility testing guidance](https://playwright.dev/docs/accessibility-testing).
