// The offline queue's store (P0-25, FR-3.10): a write IndexedDB refuses (quota, a value
// it cannot clone) keeps the item in this page's memory, so it is still listed, still
// counts as queued for `sendQueued`, and can be deleted.
import { expect, test } from "vitest";

import type { QueueItem } from "../machines/offlineQueue";
import { idbQueue, persistent } from "./idb";

function queueItem(title: string, createdAt: number): QueueItem {
  return {
    idempotencyKey: crypto.randomUUID(),
    kind: "create_task",
    body: { project_id: "01890000-0000-7000-8000-000000000001", title },
    createdAt,
    attempts: 0,
  };
}

test("[P0-25][FR-3.10] T-P0-25-19 audit 04 persistence recovers only after every refused capture is safe", async () => {
  const first = queueItem("Try again", 1);
  const second = queueItem("Discard", 2);
  const refused = (item: QueueItem) => ({
    ...item,
    body: { ...item.body, uncloneable: () => undefined },
  });
  await idbQueue.all();
  expect(persistent()).toBe(true);
  await idbQueue.put(refused(first));
  await idbQueue.put(refused(second));
  expect(persistent()).toBe(false);
  await idbQueue.put(first);
  expect(persistent()).toBe(false);
  await idbQueue.delete(second.idempotencyKey);
  expect(persistent()).toBe(true);
  expect(await idbQueue.all()).toEqual([first]);
});

test("[P0-25][FR-3.10] T-P0-25-20 audit 04 a sender racing a refused write still finds the capture", async () => {
  const item = queueItem("Send online", 1);
  await idbQueue.all();
  const write = idbQueue.put({
    ...item,
    body: { ...item.body, uncloneable: () => undefined },
  } as QueueItem);
  const present = idbQueue.has(item.idempotencyKey);
  await write;
  expect(await present).toBe(true);
});

test("an item IndexedDB refuses to store stays queued in memory", async () => {
  const stored = queueItem("Stored", 1);
  const refused = queueItem("Refused", 2);
  // A function cannot be cloned, so IndexedDB rejects this put.
  const unclonable = {
    ...refused,
    body: { ...refused.body, extra: () => undefined },
  } as unknown as QueueItem;

  await idbQueue.put(stored);
  await idbQueue.put(unclonable);

  expect(await idbQueue.has(refused.idempotencyKey)).toBe(true);
  expect((await idbQueue.all()).map((i) => i.body.title)).toEqual([
    "Stored",
    "Refused",
  ]);

  await idbQueue.delete(refused.idempotencyKey);
  expect(await idbQueue.has(refused.idempotencyKey)).toBe(false);
  expect((await idbQueue.all()).map((i) => i.body.title)).toEqual(["Stored"]);
});
