// Regression tests for #234: frontend PWA bugs and performance bottlenecks.
import { Editor as TiptapEditor } from "@tiptap/core";
import { QueryClient } from "@tanstack/react-query";
import { act, renderHook, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, test, vi } from "vitest";
import { createActor, fromPromise } from "xstate";

import type { DocumentDto, SearchHit } from "../api/types.gen";
import { editorMode, roundTrip } from "../editor/markdown";
import { SAVE_DEBOUNCE_MS, useNoteSave } from "../editor/useNoteSave";
import { connectLive } from "../lib/ws";
import { focusSession } from "../machines/focusSession";
import { offlineQueueMachine, type QueueItem } from "../machines/offlineQueue";
import { makeDocument } from "./factories";
import { server } from "./msw/server";
import { renderRoute } from "./render";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("[#234] frontend PWA bugs and performance", () => {
  test("[#234][FR-14.1] T-ISSUE-234-01 Inbox task search hit links to /tasks instead of /projects/<task_id>", async () => {
    const taskId = crypto.randomUUID();
    const hit: SearchHit = {
      entity_type: "task",
      entity_id: taskId,
      project_id: null,
      title: "Buy milk from inbox",
      snippet: "Buy milk from inbox",
      score: 1,
    };
    server.use(
      http.get("*/v1/search", () =>
        HttpResponse.json({
          items: [hit],
          next_cursor: null,
        }),
      ),
    );
    await renderRoute("/search?q=milk");
    const link = await screen.findByRole("link", {
      name: /Buy milk from inbox/,
    });
    expect(link.getAttribute("href")).toBe("/tasks");
    expect(link.getAttribute("href")).not.toContain(`/projects/${taskId}`);
  });

  test("[#234][FR-15.1] T-ISSUE-234-02 useNoteSave resets version and baseline when doc updates while mounted", async () => {
    const patches: { path: string; version: number; body: unknown }[] = [];
    const docA = makeDocument({
      title: "Note A",
      kind: "text",
      role: null,
      body_md: "Alpha\n",
      version: 1,
      status: "ready",
    });
    const docB: DocumentDto = {
      ...docA,
      id: crypto.randomUUID(),
      title: "Note B",
      body_md: "Beta\n",
      version: 7,
    };
    server.use(
      http.patch(
        "*/v1/knowledge/documents/:id",
        async ({ params, request }) => {
          const body = (await request.json()) as {
            body_md: string;
            version: number;
          };
          patches.push({
            path: String(params.id),
            version: body.version,
            body: body.body_md,
          });
          return HttpResponse.json({
            ...docB,
            body_md: body.body_md,
            version: body.version + 1,
          });
        },
      ),
    );

    const { result, rerender } = renderHook(
      ({ doc }: { doc: DocumentDto }) => useNoteSave(doc),
      { initialProps: { doc: docA } },
    );

    rerender({ doc: docB });

    act(() => {
      result.current.onChange("Beta updated\n");
    });

    await waitFor(
      () => {
        expect(patches).toHaveLength(1);
      },
      { timeout: SAVE_DEBOUNCE_MS + 1500 },
    );
    expect(patches[0]).toEqual({
      path: docB.id,
      version: 7,
      body: "Beta updated\n",
    });
  });

  test("[#234][PERF-2] T-ISSUE-234-03 markdown editorMode and roundTrip share cached analysis", () => {
    const destroySpy = vi.spyOn(TiptapEditor.prototype, "destroy");
    const uniqueBody = `# Unique Heading ${crypto.randomUUID()}\n\nParagraph text.\n`;

    const mode1 = editorMode(uniqueBody);
    const canon = roundTrip(uniqueBody);
    const mode2 = editorMode(uniqueBody);

    expect(mode1).toBe("rich");
    expect(mode2).toBe("rich");
    expect(canon).toContain("Unique Heading");
    // Only 1 headless Tiptap round-trip should run across all 3 calls.
    expect(destroySpy).toHaveBeenCalledTimes(1);
  });

  test("[#234][SEC-1] T-ISSUE-234-04 connectLive stops reconnecting on 1008 POLICY_VIOLATION", () => {
    vi.useFakeTimers();
    const instances: {
      onclose: ((ev: CloseEvent) => void) | null;
      close: () => void;
    }[] = [];
    class FakeWS {
      onopen: (() => void) | null = null;
      onmessage: ((ev: MessageEvent) => void) | null = null;
      onclose: ((ev: CloseEvent) => void) | null = null;
      close = vi.fn();
      constructor() {
        instances.push(this);
      }
    }
    vi.stubGlobal("WebSocket", FakeWS);

    const qc = new QueryClient();
    const onAuthLost = vi.fn();
    const stop = connectLive(qc, "ws://example.test/ws", { onAuthLost });

    expect(instances).toHaveLength(1);
    instances[0]?.onclose?.({ code: 1008 } as CloseEvent);

    vi.advanceTimersByTime(60_000);
    expect(instances).toHaveLength(1); // Never reconnected after 1008!
    expect(onAuthLost).toHaveBeenCalledTimes(1);
    stop();
  });

  test("[#234][FR-3.10] T-ISSUE-234-05 offlineQueue routes items enqueued during load error instead of stranding in idle", async () => {
    let failLoad: (err: Error) => void = () => undefined;
    const machine = offlineQueueMachine.provide({
      actors: {
        loadItems: fromPromise<QueueItem[]>(
          () =>
            new Promise((_resolve, reject) => {
              failLoad = reject;
            }),
        ),
        sendHead: fromPromise(() => new Promise(() => undefined)),
      },
    });
    const actor = createActor(machine, { input: { online: false } }).start();
    const item: QueueItem = {
      idempotencyKey: crypto.randomUUID(),
      kind: "create_task",
      body: { project_id: crypto.randomUUID(), title: "Captured during load" },
      createdAt: Date.now(),
      attempts: 0,
    };
    actor.send({ type: "ENQUEUE", item });
    failLoad(new Error("IndexedDB blocked"));

    await vi.waitFor(() => {
      expect(actor.getSnapshot().value).toBe("queued");
    });
    expect(actor.getSnapshot().context.items).toHaveLength(1);
    actor.stop();
  });

  test("[#234][FR-10.4] T-ISSUE-234-06 focusSession handles block_end and day_end from active state", () => {
    const actor = createActor(focusSession).start();
    actor.send({ type: "TASK_STARTED", taskId: "task-1", at: 100 });
    expect(actor.getSnapshot().value).toBe("active");

    actor.send({
      type: "FOCUS_EVENT",
      kind: "block_end",
      taskId: "task-1",
      level: "coach",
      rule: "Coach · block_end",
      message: "Block finished",
    });
    expect(actor.getSnapshot().value).toBe("checkIn");
    actor.stop();

    const dayActor = createActor(focusSession).start();
    dayActor.send({ type: "TASK_STARTED", taskId: "task-1", at: 100 });
    dayActor.send({
      type: "FOCUS_EVENT",
      kind: "day_end",
      taskId: "task-1",
      level: "coach",
      rule: "Coach · day_end",
      message: "Day wrapped up",
    });
    expect(dayActor.getSnapshot().value).toBe("checkIn");
    dayActor.stop();
  });
});
