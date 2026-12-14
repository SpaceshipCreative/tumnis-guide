import { http, HttpResponse } from "msw";

import { reviewKinds } from "./handlers";
import { workingHoursHandlers } from "./planning";
import { makeReviewItem, reviewQueue, type ReviewItemFixture } from "./review";
import { server } from "./server";
import { Recorder } from "./settings";

export function proposal(
  title: string,
  projectId: string,
  sourceKey: string,
  duplicate = false,
) {
  return makeReviewItem({
    kind: "proposal",
    project_id: projectId,
    target_type: "proposal",
    target_title: null,
    target_tainted: true,
    payload: {
      source_key: sourceKey,
      source_title: "Launch meeting",
      source_at: "2026-03-09T12:00:00Z",
      context_item_id: crypto.randomUUID(),
      title,
      first_action: "Read the client brief",
      label: "human",
      estimate_minutes: 20,
      duplicate_of_task_id: duplicate ? crypto.randomUUID() : null,
      duplicate_title: duplicate ? "Existing copy update" : null,
    },
  });
}

export function proposalQueue(items: ReviewItemFixture[]) {
  const queue = reviewQueue(items);
  server.use(
    reviewKinds(["proposal", "project_match"]),
    ...queue.handlers,
    ...workingHoursHandlers(new Recorder()),
    http.post("*/v1/review/shown", () =>
      HttpResponse.json({ count: items.length }),
    ),
  );
  return queue.recorder;
}
