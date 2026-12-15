import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import type { KnowledgeHit, PageSearchHit } from "../../api/types.gen";
import { makeDocument, makeProject } from "../../test/factories";
import { projectsList } from "../../test/msw/dashboard";
import { server } from "../../test/msw/server";
import { renderRoute } from "../../test/render";

const project = makeProject({ name: "Studio refresh" });
const note = makeDocument({
  project_id: project.id,
  kind: "synced",
  source: "google_drive",
  title: "Print estimate",
  body_md: "Two rounds of revisions.",
  provider_url: "https://docs.google.com/document/d/example/edit",
  status: "ready",
  trust: "untrusted",
  tainted: true,
});
const hit: KnowledgeHit = {
  chunk_id: crypto.randomUUID(),
  document_id: note.id,
  document_title: note.title,
  project_id: project.id,
  page: 2,
  page_to: 3,
  heading_path: ["Design", "Fees"],
  snippet: "Allow for **revisions**. <img src=x>",
  text: "This is the full chunk, not the excerpt.",
  rank: 1,
  trust: "untrusted",
  tainted: true,
};
const tasks: PageSearchHit = {
  items: [
    {
      entity_type: "task",
      entity_id: crypto.randomUUID(),
      project_id: project.id,
      title: "Review revisions",
      snippet: "",
      score: 1,
    },
  ],
  next_cursor: null,
};

function results() {
  server.use(
    projectsList([project]),
    http.get("/v1/search", () => HttpResponse.json(tasks)),
    http.get("/v1/knowledge/search", () =>
      HttpResponse.json({ items: [hit], next_cursor: null }),
    ),
    http.get(`/v1/knowledge/documents/${note.id}`, () =>
      HttpResponse.json(note),
    ),
  );
}

test.fails(
  "[P5-07][FR-15.3][FR-3.9] T-P5-07-01 knowledge hits under their own heading survive an independent search and failure",
  async () => {
    results();
    const requests: string[] = [];
    server.use(
      http.get("/v1/knowledge/search", ({ request }) => {
        const params = new URL(request.url).searchParams;
        requests.push(params.get("q") ?? "");
        if (params.get("q") === "unavailable")
          return HttpResponse.json({ title: "Failed" }, { status: 500 });
        return HttpResponse.json({ items: [hit], next_cursor: null });
      }),
    );
    const { user } = await renderRoute("/search?q=revisions", {
      viewport: "phone",
    });
    const group = await screen.findByRole("region", { name: "Knowledge" });
    const link = await within(group).findByRole("link", {
      name: /Print estimate/,
    });
    expect(link.getAttribute("href")).toContain(note.id);
    await waitFor(() => expect(link).toHaveTextContent(project.name));
    expect(link).toHaveTextContent("Pages 2–3");
    expect(link).toHaveTextContent("Fees");
    expect(
      within(link).getByText("revisions", { selector: "mark" }),
    ).toBeVisible();
    expect(link).toHaveTextContent("<img src=x>");
    expect(link.querySelector("img")).toBeNull();
    expect(link).not.toHaveTextContent(hit.text);
    expect(
      screen.getByRole("link", { name: /Review revisions/ }),
    ).toBeVisible();
    const box = screen.getByRole("searchbox");
    await user.clear(box);
    await user.type(box, "unavailable");
    expect(await screen.findByRole("alert")).toHaveTextContent(/knowledge/i);
    expect(
      screen.getByRole("link", { name: /Review revisions/ }),
    ).toBeVisible();
    expect(screen.queryByText(note.title)).toBeNull();
    expect(requests).toContain("revisions");
  },
);

test.fails(
  "[P5-07][FR-15.3] T-P5-07-04 knowledge-only scope follows its own cursor and ignores task searches",
  async () => {
    const calls: string[] = [];
    const more = {
      ...hit,
      chunk_id: crypto.randomUUID(),
      project_id: null,
      document_id: crypto.randomUUID(),
      document_title: "House rates",
      page: null,
      page_to: null,
    };
    server.use(
      projectsList([project]),
      http.get("/v1/search", () => {
        calls.push("tasks");
        return HttpResponse.json(tasks);
      }),
      http.get("/v1/knowledge/search", ({ request }) => {
        const cursor = new URL(request.url).searchParams.get("cursor");
        calls.push(cursor ?? "start");
        return HttpResponse.json(
          cursor === "remaining"
            ? { items: [more], next_cursor: null }
            : { items: [hit], next_cursor: "remaining" },
        );
      }),
    );
    const { user } = await renderRoute("/search?q=fees&scope=knowledge");
    expect(screen.getByRole("radio", { name: "Knowledge" })).toBeChecked();
    await user.click(
      await screen.findByRole("button", { name: /more passages/i }),
    );
    expect(
      await screen.findByRole("link", { name: /House rates/ }),
    ).toHaveTextContent(/Workspace/);
    expect(screen.getByRole("link", { name: /Print estimate/ })).toBeVisible();
    expect(calls).toEqual(["start", "remaining"]);
    await user.click(screen.getByRole("radio", { name: "Tasks" }));
    expect(
      await screen.findByRole("link", { name: /Review revisions/ }),
    ).toBeVisible();
    expect(screen.queryByText(note.title)).toBeNull();
    expect(calls).toEqual(["start", "remaining", "tasks"]);
  },
);

test.fails(
  "[P5-07][FR-15.3][FR-3.9] T-P5-07-05 Ctrl+K finds passages while the task request is still pending",
  async () => {
    results();
    let finish!: () => void;
    const wait = new Promise<void>((resolve) => {
      finish = resolve;
    });
    let started = false;
    server.use(
      http.get("/v1/search", async () => {
        started = true;
        await wait;
        return HttpResponse.json(tasks);
      }),
    );
    const { user } = await renderRoute("/");
    try {
      await user.keyboard("{Control>}k{/Control}");
      const palette = await screen.findByRole("dialog", { name: "Search" });
      await user.keyboard("revisions");
      const entry = await within(palette).findByRole("link", {
        name: /Print estimate/,
      });
      expect(started).toBe(true);
      expect(entry).toHaveTextContent("revisions");
      expect(entry.getAttribute("href")).toContain(note.id);
      await user.click(entry);
      expect(screen.queryByRole("dialog", { name: "Search" })).toBeNull();
    } finally {
      finish();
    }
  },
);

test.fails(
  "[P5-07][FR-15.3] T-P5-07-06 a synced document opens read-only with a safe source link and a way back",
  async () => {
    results();
    const { user } = await renderRoute(
      `/search?q=revisions&scope=knowledge&document=${note.id}`,
    );
    expect(
      await screen.findByRole("heading", { name: note.title }),
    ).toBeVisible();
    expect(screen.getByText("Two rounds of revisions.")).toBeVisible();
    expect(
      screen.getByRole("link", { name: /Open in source/i }),
    ).toHaveAttribute("href", note.provider_url);
    expect(screen.queryByRole("textbox")).toBeNull();
    await user.click(screen.getByRole("link", { name: /Back to search/i }));
    expect(await screen.findByRole("searchbox")).toHaveValue("revisions");
    expect(screen.getByRole("radio", { name: "Knowledge" })).toBeChecked();
  },
);
