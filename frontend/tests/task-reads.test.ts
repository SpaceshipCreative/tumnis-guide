import type { APIRequestContext } from "@playwright/test";
import { expect, test, vi } from "vitest";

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
