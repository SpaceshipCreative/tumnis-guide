import type { APIRequestContext, Page } from "@playwright/test";
import { expect, test, vi } from "vitest";

import { addedTasks } from "../e2e/proposals";
import { listTasks } from "../e2e/fixtures";

test("[P3-21][SEC-5] T-P3-21-60 a rate-limited task read waits and resumes at the same cursor", async () => {
  vi.useFakeTimers();
  try {
    const get = vi
      .fn()
      .mockResolvedValueOnce({
        status: () => 200,
        ok: () => true,
        json: () => ({ items: [{ id: "a" }], next_cursor: "second" }),
      })
      .mockResolvedValueOnce({
        status: () => 429,
        ok: () => false,
        headers: () => ({ "retry-after": "2" }),
      })
      .mockResolvedValueOnce({
        status: () => 200,
        ok: () => true,
        json: () => ({ items: [{ id: "b" }], next_cursor: null }),
      });
    const tasks = listTasks({ get } as unknown as APIRequestContext, "project");
    const result = expect(tasks).resolves.toEqual([{ id: "a" }, { id: "b" }]);
    await vi.advanceTimersByTimeAsync(1999);
    expect(get).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    await result;
    expect(get).toHaveBeenCalledTimes(3);
    expect(get.mock.calls[2]).toEqual(get.mock.calls[1]);
  } finally {
    vi.useRealTimers();
  }
});

test("[P3-21][SEC-5] T-P3-21-62 a 429 on task sources retries just that read and keeps both sources", async () => {
  vi.useFakeTimers();
  try {
    const get = vi
      .fn()
      .mockResolvedValueOnce({
        status: () => 200,
        ok: () => true,
        json: () => ({ items: [{ id: "linked" }], next_cursor: null }),
      })
      .mockResolvedValueOnce({
        status: () => 429,
        ok: () => false,
        headers: () => ({ "retry-after": "1" }),
      })
      .mockResolvedValueOnce({
        status: () => 200,
        ok: () => true,
        json: () => ({
          items: [{ source_key: "note:a" }, { source_key: "thread:b" }],
        }),
      });
    const page = { request: { get } } as unknown as Page;
    const tasks = addedTasks(page, {
      project_id: "project",
      source_key: "note:a",
      titles: [],
      before: new Set(),
    });
    const result = expect(tasks).resolves.toEqual([
      { id: "linked", sources: ["note:a", "thread:b"] },
    ]);
    await vi.advanceTimersByTimeAsync(999);
    expect(get).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    await result;
    expect(get).toHaveBeenCalledTimes(3);
    expect(get.mock.calls[2]?.[0]).toBe("/v1/tasks/linked/context-items");
    expect(get.mock.calls[2]).toEqual(get.mock.calls[1]);
  } finally {
    vi.useRealTimers();
  }
});
