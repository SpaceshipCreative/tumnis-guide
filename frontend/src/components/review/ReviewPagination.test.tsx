import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { workingHoursHandlers } from "../../test/msw/planning";
import { makeReviewItem, reviewQueue } from "../../test/msw/review";
import { server } from "../../test/msw/server";
import { Recorder } from "../../test/msw/settings";
import { renderRoute } from "../../test/render";

function twoPages() {
  const first = makeReviewItem({ target_title: "First decision" });
  const target = makeReviewItem({ target_title: "Linked decision" });
  const cursors: (string | null)[] = [];
  server.use(
    http.get("*/v1/review", ({ request }) => {
      const cursor = new URL(request.url).searchParams.get("cursor");
      cursors.push(cursor);
      return HttpResponse.json(
        cursor === null
          ? { items: [first], next_cursor: "second" }
          : { items: [target], next_cursor: null },
      );
    }),
    ...reviewQueue([first, target]).handlers,
    ...workingHoursHandlers(new Recorder()),
  );
  return { target, cursors };
}

test("[P1-13][FR-6.1][UX 7] T-P1-13-42 audit 09 follows cursors before focusing a linked review", async () => {
  const { target, cursors } = twoPages();
  await renderRoute(`/review?item=${target.id}`);
  const linked = await screen.findByRole("article", {
    name: /Linked decision/,
  });
  await waitFor(() => expect(linked).toHaveFocus());
  expect(cursors).toEqual([null, "second"]);
  expect(linked).toHaveAttribute("aria-current", "true");
});

test("[P1-13][FR-6.1] T-P1-13-43 audit 09 later decisions are reachable on demand without a link", async () => {
  const { cursors } = twoPages();
  const { user } = await renderRoute("/review");
  const more = await screen.findByRole("button", { name: "Load more" });
  expect(cursors).toEqual([null]);
  await user.click(more);
  expect(
    await screen.findByRole("article", { name: /Linked decision/ }),
  ).toBeVisible();
  expect(screen.getByRole("article", { name: /First decision/ })).toBeVisible();
  expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
});
