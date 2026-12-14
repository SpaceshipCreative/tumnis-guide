// The review queue (P1-13, FR-6.1, FR-1.4, UX 2, UX 7, UX 11, R-04): everything waiting
// for the human, in the server's order (blocking impact, then age). The heading is the
// badge count. Every decision works from the keyboard with visible hints: Enter runs the
// kind's primary action, e edits (a label: 1, 2 or 3), r rejects (or denies), s snoozes
// (then 1, 3 or t), o opens the target, j and k (or the arrows) move; after a decision
// the next item takes focus. At phone width the items stack with 44 px buttons. Each item
// is a card (DS-01, ADR-0012), in one readable column on a laptop.
import {
  useInfiniteQuery,
  type InfiniteData,
  type UseInfiniteQueryResult,
  type QueryKey,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";

import type {
  ReviewItemOut,
  Problem,
  TasksListReviewResponse,
} from "../../api/types.gen";
import { ApiError, apiWrite, ConflictError, useWrite } from "../../lib/fetch";
import { isComposing } from "../../lib/focusTrap";
import { snoozeUntil, type SnoozeChoice } from "../../lib/time";
import { BUTTON_SECONDARY, BUTTON_QUIET, CARD } from "../common/ui";
import { workingHoursQuery, workspaceQuery } from "../settings/queries";
import {
  invalidateReviewReads,
  reviewCountQuery,
  reviewQueueQuery,
} from "./queries";
import { ApprovalItem } from "./ApprovalItem";
import { QuestionItem } from "./QuestionItem";
import { ResultItem } from "./ResultItem";
import {
  canOpen,
  editorFor,
  editsAtOnce,
  ReviewItemCard,
  SnoozeChoices,
  type DecideAction,
  type Mode,
  type SnoozeKey,
} from "./ReviewItemCard";
import {
  ProposalGroup,
  bulkDecision,
  groupBySource,
  type ReviewGroup,
  type BulkAction,
} from "./ProposalGroup";
import { useProjectChoices } from "./ProjectAnswer";
import { KeyMap, Shortcuts } from "./KeyMap";
import { useProposalTiming } from "./useProposalTiming";
import { useProposalUndo } from "./useProposalUndo";
import { LABELS, offeredActions } from "./slots";

/** Marked once the queue has rendered with its data and takes input (P0-29 times it). */
export const REVIEW_READY_MARK = "tumnis:review-ready";

const SNOOZE_CHOICE: Record<SnoozeKey, SnoozeChoice> = {
  "1": "1h",
  "3": "3h",
  t: "tomorrow",
};

function deviceTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/** JSON with object keys sorted, so two reads of one payload compare equal. */
function canonical(value: unknown): string {
  return JSON.stringify(value ?? null, (_key, v: unknown) =>
    v !== null && typeof v === "object" && !Array.isArray(v)
      ? Object.fromEntries(
          Object.entries(v as Record<string, unknown>).sort(([a], [b]) =>
            a < b ? -1 : a > b ? 1 : 0,
          ),
        )
      : v,
  );
}

function sameInstant(a: unknown, b: unknown): boolean {
  if (a == null || b == null) return a == null && b == null;
  return (
    typeof a === "string" &&
    typeof b === "string" &&
    Date.parse(a) === Date.parse(b)
  );
}

/**
 * The worker re-ranks open items after they are made (blocking impact, Jev's factor), and
 * every write bumps an item's version, so a decision sent right after the queue loaded can
 * meet 409 stale_version although nothing the person decided on changed (A2.1). Then the
 * current version, to send the decision once more; null when the conflict is anything
 * else: the item decided, trashed or snoozed meanwhile, or its content changed.
 */
function rerankedOnly(seen: ReviewItemOut, error: unknown): number | null {
  if (!(error instanceof ConflictError)) return null;
  if (error.problem.code !== "stale_version") return null;
  const now = error.current;
  if (typeof now !== "object" || now === null) return null;
  const row = now as Record<string, unknown>;
  if (typeof row.version !== "number" || row.version <= seen.version) {
    return null;
  }
  const unchanged =
    row.decided_at == null &&
    row.deleted_at == null &&
    row.kind === seen.kind &&
    sameInstant(row.snoozed_until, seen.snoozed_until) &&
    canonical(row.payload) === canonical(seen.payload);
  return unchanged ? row.version : null;
}

function isTyping(target: EventTarget): boolean {
  return (
    target instanceof HTMLElement &&
    (target.isContentEditable ||
      ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
  );
}

interface KindItemProps {
  item: ReviewItemOut;
  current: boolean;
  busy: boolean;
  articleRef: (node: HTMLElement | null) => void;
  onFocus: () => void;
  onDecide: (
    action: DecideAction["action"],
    payload?: Record<string, unknown>,
  ) => void;
  onSnooze: () => void;
  children: ReactNode;
}

/** The kinds with a card of their own: results (P2-04), approvals and questions (P2-05). */
function KindItem({ item, ...props }: KindItemProps) {
  if (item.kind === "approval") return <ApprovalItem item={item} {...props} />;
  if (item.kind === "question") return <QuestionItem item={item} {...props} />;
  return <ResultItem item={item} confirmReject {...props} />;
}

interface Decision extends DecideAction {
  item: ReviewItemOut;
  idempotencyKey?: string;
}

export function ReviewQueue({
  kind,
  item: chosen,
}: {
  kind: string | undefined;
  item: string | undefined;
}) {
  const navigate = useNavigate();
  const queue = useInfiniteQuery({
    ...reviewQueueQuery(kind),
    initialPageParam: {},
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const count = useQuery(reviewCountQuery());
  const open = useCallback(
    (item: ReviewItemOut) => {
      if (item.target_type === "task" && item.project_id !== null) {
        void navigate({
          to: "/projects/$projectId",
          params: { projectId: item.project_id },
          search: { task: item.target_id },
        });
      } else if (item.target_type === "project") {
        void navigate({
          to: "/projects/$projectId",
          params: { projectId: item.target_id },
        });
      }
    },
    [navigate],
  );

  return (
    <ReviewList
      queue={queue}
      queryKey={reviewQueueQuery(kind).queryKey}
      chosen={chosen}
      total={count.data?.count ?? 0}
      open={open}
      empty={
        <p className={`${CARD} px-4 py-6 text-center text-sm text-muted`}>
          Nothing waits for you.
        </p>
      }
    />
  );
}

export function ReviewList({
  queue,
  queryKey,
  chosen,
  total,
  open,
  projectId,
  empty,
}: {
  queue: UseInfiniteQueryResult<InfiniteData<TasksListReviewResponse>, Problem>;
  queryKey: QueryKey;
  chosen?: string | undefined;
  total?: number;
  open?: (item: ReviewItemOut) => void;
  projectId?: string;
  empty: ReactNode;
}) {
  const queryClient = useQueryClient();
  const workspace = useQuery(workspaceQuery());
  const hours = useQuery(workingHoursQuery());
  const groups = useMemo(
    () =>
      groupBySource(
        queue.data?.pages
          .flatMap((page) => page.items)
          .filter((item) => !projectId || item.project_id === projectId) ?? [],
      ),
    [queue.data, projectId],
  );
  const items = useMemo(() => groups.flatMap((g) => g.items), [groups]);
  const { choices } = useProjectChoices(
    items.some((item) => item.kind === "project_match"),
  );
  const suggestions = choices.slice(0, 9);
  const [selected, setSelected] = useState(new Set<string>());
  const toggle = (id: string) => {
    setSelected((current) => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  };
  // A deep link is a request for a particular decision. Resolve it before
  // choosing a keyboard target, even when it falls on a later page.
  const [target, setTarget] = useState(chosen);
  const missing =
    target !== undefined && !items.some((item) => item.id === target);
  const { hasNextPage, isFetching, isError, fetchNextPage } = queue;
  useEffect(() => {
    if (missing && hasNextPage && !isFetching && !isError) void fetchNextPage();
  }, [missing, hasNextPage, isFetching, isError, fetchNextPage]);

  const [focusedId, setFocusedId] = useState<string | undefined>(undefined);
  const [mode, setMode] = useState<Mode>("idle");
  const [showKeys, setShowKeys] = useState(false);
  const undoButton = useRef<HTMLButtonElement>(null);
  const focusUndo = useRef(false);
  const [message, setMessage] = useState<string | null>(null);
  const cards = useRef(new Map<string, HTMLElement>());
  useProposalTiming(items, cards);

  const ready = !projectId && queue.isSuccess && !missing;
  const marked = useRef(false);
  useLayoutEffect(() => {
    if (!ready || marked.current) return;
    marked.current = true;
    performance.mark(REVIEW_READY_MARK);
  }, [ready]);

  // The first item, or the one `item` names, takes focus once the queue has loaded.
  useEffect(() => {
    if (items.length === 0 || missing || (projectId && !focusedId)) return;
    if (focusedId !== undefined && items.some((i) => i.id === focusedId))
      return;
    setFocusedId(target ?? items[0]?.id);
    setMode("idle");
  }, [items, focusedId, target, missing, projectId]);

  useEffect(() => {
    if (focusedId === undefined) return;
    const card = cards.current.get(focusedId);
    const active = document.activeElement;
    if (card === undefined || active === card) return;
    if (active instanceof HTMLElement && isTyping(active)) return;
    card.focus();
  }, [focusedId]);

  const move = useCallback(
    (step: 1 | -1) => {
      const at = items.findIndex((i) => i.id === focusedId);
      const next = items[Math.min(items.length - 1, Math.max(0, at + step))];
      if (next !== undefined) {
        setFocusedId(next.id);
        setMode("idle");
      }
    },
    [items, focusedId],
  );

  const failed = (error: Error) => {
    setMessage(
      error instanceof ConflictError && error.problem.code === "source_changed"
        ? "The source changed. Review the latest request before linking or accepting."
        : error instanceof ConflictError
          ? "That item changed elsewhere; the queue is up to date now."
          : error instanceof ApiError
            ? (error.problem.detail ?? error.message)
            : "That did not work.",
    );
    setMode("idle");
  };
  const undo = useProposalUndo(projectId, failed);
  const finish = (rows: ReviewItemOut[], action: string) => {
    undo.remember(rows, action);
    setMessage(rows.length ? null : "These proposals are no longer available.");
    const decided = new Set(rows.map((row) => row.id));
    const at = items.findIndex((i) => decided.has(i.id));
    const remaining = items.filter((i) => !decided.has(i.id));
    queryClient.setQueryData<InfiniteData<TasksListReviewResponse>>(
      queryKey,
      (data) =>
        data && {
          ...data,
          pages: data.pages.map((page) => ({
            ...page,
            items: page.items.filter((row) => !decided.has(row.id)),
          })),
        },
    );
    setSelected(
      (current) => new Set([...current].filter((id) => !decided.has(id))),
    );
    focusUndo.current = remaining.length === 0 && rows[0]?.kind === "proposal";
    setTarget(undefined);
    setFocusedId(
      remaining[Math.min(Math.max(at, 0), remaining.length - 1)]?.id,
    );
    setMode("idle");
  };
  const bulk = useWrite<
    {
      body: NonNullable<ReturnType<typeof bulkDecision>>;
      idempotencyKey?: string;
    },
    { items: ReviewItemOut[] }
  >({
    mutationFn: ({ body, idempotencyKey }) =>
      apiWrite({
        kind: "create",
        method: "POST",
        path: "/review/bulk",
        body,
        idempotencyKey,
      }),
    onSuccess: (response, { body }) => {
      finish(response.items, body.action);
    },
    onError: failed,
    onSettled: () => {
      void invalidateReviewReads(queryClient);
    },
  });
  const decide = useWrite<Decision, ReviewItemOut>({
    mutationFn: async ({ item, action, payload, snooze, idempotencyKey }) => {
      const until =
        item.kind === "proposal" && action === "snooze"
          ? new Date(Date.now() + 24 * 60 * 60 * 1000).toISOString()
          : snooze === undefined
            ? undefined
            : snoozeUntil(
                SNOOZE_CHOICE[snooze],
                new Date(),
                hours.data?.days ?? [],
                workspace.data?.timezone ?? deviceTimeZone(),
              ).toISOString();
      const send = (version: number, key: string) =>
        apiWrite<ReviewItemOut>({
          kind: "update",
          method: "POST",
          path: `/review/${encodeURIComponent(item.id)}/decide`,
          body: { action, payload, snooze_until: until },
          version,
          idempotencyKey: key,
        });
      try {
        return await send(item.version, idempotencyKey);
      } catch (error) {
        const version = rerankedOnly(item, error);
        if (version === null) throw error;
        // A new key: the server keeps the 409 under the first one.
        return send(version, crypto.randomUUID());
      }
    },
    onSuccess: (row, { action, payload }) => {
      finish([row], payload?.link ? "link" : action);
    },
    onError: (error, { payload }) => {
      failed(error);
      if (
        payload?.link &&
        error instanceof ApiError &&
        error.problem.code !== "source_changed" &&
        (error.status === 404 || error.status === 409)
      ) {
        setMessage(
          "The task or request changed. Choose Link existing again to review the current details.",
        );
      }
    },
    onSettled: () => {
      void invalidateReviewReads(queryClient);
    },
  });

  const busy = decide.isPending || bulk.isPending || undo.pending;
  useEffect(() => {
    if (focusUndo.current && !busy && undo.summary) {
      undoButton.current?.focus();
      focusUndo.current = false;
    }
  }, [busy, undo.summary]);
  const decideGroup = (
    group: ReviewGroup,
    action: BulkAction,
    selection?: Set<string>,
  ) => {
    const body = bulkDecision(group, action, selection);
    if (!busy && body) bulk.mutate({ body });
  };
  const run = (item: ReviewItemOut, decision: DecideAction) => {
    if (busy) return; // the buttons are disabled too; keys land here
    if (!offeredActions(item).includes(decision.action)) return;
    decide.mutate({ ...decision, item });
  };

  // `edit` opens the kind's form, or is decided at once when the kind's edit takes no
  // payload (a plan issue's move); an action the item has no offer for does nothing.
  const edit = (item: ReviewItemOut) => {
    if (!offeredActions(item).includes("edit")) return;
    if (editsAtOnce(item)) run(item, { action: "edit" });
    else setMode("edit");
  };

  const openItem = (item: ReviewItemOut) => {
    if (item.kind === "proposal") {
      setFocusedId(item.id);
      setMode(item.id === focusedId && mode === "context" ? "idle" : "context");
    } else open?.(item);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLUListElement>) => {
    const item = items.find((i) => i.id === focusedId);
    if (item === undefined || event.altKey || event.ctrlKey || event.metaKey) {
      return;
    }
    if (isComposing(event)) return;
    if (event.repeat && !["j", "k", "ArrowDown", "ArrowUp"].includes(event.key))
      return;
    if (
      event.key === "Escape" &&
      mode !== "idle" &&
      cards.current.get(item.id)?.contains(event.target as Node)
    ) {
      if (mode === "reject") run(item, { action: "reject" });
      setMode("idle");
      cards.current.get(item.id)?.focus();
      return;
    }
    // Linking never shares the queue's Enter or group shortcuts.
    if (mode === "link") return;
    // Keys act on the focused card itself, never on a button or field inside it.
    if (event.target !== cards.current.get(item.id) || isTyping(event.target)) {
      return;
    }
    const key = event.key;
    let handled = true;
    if (key === "?") {
      setShowKeys(true);
    } else if (mode === "snooze") {
      if (key === "1" || key === "3" || key === "t") {
        run(item, { action: "snooze", snooze: key });
      } else handled = false;
    } else if (mode === "edit" && editorFor(item, mode)?.type === "label") {
      const label = LABELS.find((l) => l.key === key);
      if (label === undefined) handled = false;
      else run(item, { action: "edit", payload: { label: label.value } });
    } else if (
      item.kind === "proposal" &&
      event.shiftKey &&
      ["a", "r"].includes(key.toLowerCase())
    ) {
      const group = groups.find((g) => g.items.includes(item));
      if (group)
        decideGroup(group, key.toLowerCase() === "a" ? "accept" : "reject");
    } else if (item.kind === "project_match" && key === "p") {
      setMode("answer");
    } else if (item.kind === "project_match" && /^[1-9]$/.test(key)) {
      const choice = suggestions[Number(key) - 1];
      if (choice)
        run(item, { action: "answer", payload: { project_id: choice.id } });
    } else if (key === "x" && item.kind === "proposal") {
      toggle(item.id);
    } else if (key === "u" && undo.summary && !busy) {
      undo.undo();
    } else if (key === "Enter") {
      const primary = item.primary_action ?? item.actions[0];
      if (primary === "edit") edit(item);
      else if (primary === "answer") setMode(primary);
      else if (primary !== undefined) {
        run(item, { action: primary as DecideAction["action"] });
      }
    } else if (key === "e" && item.actions.includes("edit")) {
      edit(item);
    } else if (key === "r") {
      if (item.kind === "proposal") setMode("reject");
      else
        run(item, {
          action: item.actions.includes("reject") ? "reject" : "deny",
        });
    } else if (key === "s" && item.actions.includes("snooze")) {
      if (item.kind === "proposal") run(item, { action: "snooze" });
      else setMode("snooze");
    } else if (key === "o" && canOpen(item)) {
      openItem(item);
    } else if (key === "j" || key === "ArrowDown") {
      move(1);
    } else if (key === "k" || key === "ArrowUp") {
      move(-1);
    } else handled = false;
    if (handled) event.preventDefault();
  };

  const renderItem = (item: ReviewItemOut) =>
    item.kind === "result" ||
    item.kind === "approval" ||
    item.kind === "question" ? (
      <KindItem
        key={item.id}
        item={item}
        current={item.id === chosen && item.id === focusedId}
        busy={busy}
        articleRef={(node) => {
          if (node === null) cards.current.delete(item.id);
          else cards.current.set(item.id, node);
        }}
        onFocus={() => {
          if (item.id !== focusedId) {
            setFocusedId(item.id);
            setMode("idle");
          }
        }}
        onDecide={(action, payload) => {
          run(item, payload === undefined ? { action } : { action, payload });
        }}
        onSnooze={() => {
          setFocusedId(item.id);
          setMode("snooze");
        }}
      >
        {item.id === focusedId && mode === "snooze" && (
          <SnoozeChoices
            busy={busy}
            onPick={(key) => {
              run(item, { action: "snooze", snooze: key });
            }}
            onCancel={() => {
              setMode("idle");
            }}
          />
        )}
      </KindItem>
    ) : (
      <ReviewItemCard
        suggestions={
          item.kind === "project_match" && item.id === focusedId
            ? suggestions
            : []
        }
        key={item.id}
        selection={
          item.kind === "proposal" && item.payload.source_key
            ? {
                checked: selected.has(item.id),
                toggle: () => {
                  toggle(item.id);
                },
              }
            : undefined
        }
        item={item}
        current={item.id === chosen && item.id === focusedId}
        mode={item.id === focusedId ? mode : "idle"}
        busy={busy}
        articleRef={(node) => {
          if (node === null) cards.current.delete(item.id);
          else cards.current.set(item.id, node);
        }}
        onFocus={() => {
          if (item.id !== focusedId) {
            setFocusedId(item.id);
            setMode("idle");
          }
        }}
        onMode={(next) => {
          setFocusedId(item.id);
          setMode(next);
          if (next === "idle" && mode === "link")
            cards.current.get(item.id)?.focus();
        }}
        onDecide={(decision) => {
          run(item, decision);
        }}
        onOpen={() => {
          openItem(item);
        }}
      />
    );
  return (
    <section className="flex max-w-3xl flex-col gap-4">
      {total !== undefined ? (
        <header className="flex flex-col gap-2">
          <h1 className="text-2xl font-semibold">{`${String(total)} to review`}</h1>
          <Shortcuts
            onHelp={() => {
              setShowKeys(true);
            }}
          />
        </header>
      ) : items.length > 0 ? (
        <h2 className="text-lg font-semibold">Proposals and requests</h2>
      ) : null}
      {showKeys && (
        <KeyMap
          onClose={() => {
            setShowKeys(false);
            if (focusedId) cards.current.get(focusedId)?.focus();
          }}
        />
      )}
      <p role="status" className="text-sm text-muted empty:hidden">
        {message}
      </p>
      {undo.summary && (
        <div
          role="status"
          className="sticky top-[calc(var(--tg-header-h)+0.5rem)] z-10 flex min-h-11 items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 text-sm shadow-card"
        >
          {undo.summary}
          <button
            type="button"
            className={BUTTON_QUIET}
            disabled={busy}
            ref={undoButton}
            onKeyDown={(event) => {
              if (
                event.key === "u" &&
                !event.repeat &&
                !event.ctrlKey &&
                !event.metaKey &&
                !event.altKey
              )
                undo.undo();
            }}
            onClick={undo.undo}
          >
            Undo
          </button>
        </div>
      )}
      {queue.isError ? (
        <div
          role="alert"
          className={`${CARD} items-start gap-2 px-4 py-3 text-sm text-danger`}
        >
          {queue.isFetchNextPageError
            ? "More decisions could not be loaded."
            : "The review queue could not be loaded."}
          <button
            className={BUTTON_SECONDARY}
            type="button"
            disabled={isFetching}
            onClick={() => {
              if (queue.isFetchNextPageError) void fetchNextPage();
              else void queue.refetch();
            }}
          >
            Try again
          </button>
        </div>
      ) : missing && (hasNextPage || queue.isPending) ? (
        <p role="status" className="text-sm text-muted">
          Finding the linked decision…
        </p>
      ) : missing ? (
        <p role="alert" className={`${CARD} px-4 py-3 text-sm`}>
          This decision is no longer in the current queue. It may have been
          resolved, snoozed or filtered out.
        </p>
      ) : null}
      {!missing && queue.isSuccess && items.length === 0 && empty}
      <ul
        aria-label={projectId ? "Inbox" : "Review queue"}
        className="flex flex-col gap-3"
        onKeyDown={onKeyDown}
      >
        {groups.map((group) => (
          <li key={group.key}>
            <ProposalGroup
              group={group}
              selected={selected}
              busy={busy || mode === "link"}
              timeZone={workspace.data?.timezone ?? deviceTimeZone()}
              onBulk={(action, selection) => {
                decideGroup(group, action, selection);
              }}
            >
              {group.items.map(renderItem)}
            </ProposalGroup>
          </li>
        ))}
      </ul>
      {hasNextPage && !missing && !queue.isError && (
        <button
          type="button"
          className={`${BUTTON_SECONDARY} self-center`}
          disabled={isFetching}
          onClick={() => {
            void fetchNextPage();
          }}
        >
          {queue.isFetchingNextPage ? "Loading…" : "Load more"}
        </button>
      )}
    </section>
  );
}
