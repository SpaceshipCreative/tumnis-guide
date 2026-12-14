import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test, vi } from "vitest";

import { makeProject } from "../../test/factories";
import { server } from "../../test/msw/server";
import { Recorder } from "../../test/msw/settings";
import { renderWithProviders } from "../../test/render";
import { ClientForm, type ClientLink } from "./ClientForms";

test("[P3-07][FR-2.6][REL-2] T-P3-07-58 client removal after a throttled reload reuses its idempotency key and version", async () => {
  const link: ClientLink = {
    kind: "domain",
    name: "North Studio",
    value: "example.com",
  };
  const project = { ...makeProject({ version: 4 }), links: [link] };
  const recorder = new Recorder();
  const close = vi.fn();
  server.use(
    http.patch("*/v1/projects/:projectId", async ({ request }) => {
      await recorder.record(request);
      if (recorder.sent.length === 1)
        return HttpResponse.json(
          { title: "Rate limited", status: 429, code: "rate_limited" },
          { status: 429, headers: { "Retry-After": "0" } },
        );
      return HttpResponse.json({ ...project, links: [], version: 5 });
    }),
  );
  const { user } = renderWithProviders(
    <ClientForm project={project} link={link} removing onClose={close} />,
    { viewport: "laptop" },
  );
  await user.click(screen.getByRole("button", { name: "Remove client" }));
  await waitFor(() => {
    expect(close).toHaveBeenCalledTimes(1);
  });
  expect(recorder.sent).toHaveLength(2);
  const [first, retry] = recorder.sent;
  expect(first?.idempotencyKey).toBeTruthy();
  expect(retry?.idempotencyKey).toBe(first?.idempotencyKey);
  expect(first?.body).toEqual({ links: [], version: 4 });
  expect(retry?.body).toEqual(first?.body);
});
