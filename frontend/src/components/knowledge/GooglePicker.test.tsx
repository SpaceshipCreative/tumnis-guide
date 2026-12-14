import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test, vi } from "vitest";

import { makeDocument, makeProject } from "../../test/factories";
import {
  DRIVE_FILE,
  MIME_TYPES,
  mockGoogle,
  PICK,
  PICKER_TOKEN,
} from "../../test/google";
import { calendarHandlers, CONSENT_URL } from "../../test/msw/calendar";
import { KnowledgeFake } from "../../test/msw/knowledge";
import { server } from "../../test/msw/server";
import { Recorder } from "../../test/msw/settings";
import { renderWithProviders } from "../../test/render";
import { KnowledgeSection } from "../project/rail/KnowledgeSection";
import { CalendarSection } from "../settings/CalendarSection";

const PROJECT = makeProject({ name: "Acme site" });
const ACCOUNT = {
  connection_id: "01890000-0000-7000-8000-0000000000d1",
  google_email: "avery@example.com",
  picker_granted: true,
  folder_granted: false,
};
const LINK = {
  id: "01890000-0000-7000-8000-0000000000c1",
  connection_id: ACCOUNT.connection_id,
  project_id: PROJECT.id,
  file_id: PICK.id,
  name: PICK.name,
  folder: false,
  status: "error",
  status_detail: "Too large to export from Google",
  document_id: null,
  provider_url: "https://docs.google.com/document/d/proof-1/edit",
  last_sync_at: null,
};
const PATH = "/v1/knowledge/sources/google";
const ROUTE = `/google-picker?project=${PROJECT.id}`;

async function setup({
  accounts = [ACCOUNT],
  folders = false,
  configured = true,
  links = [] as (typeof LINK)[],
} = {}) {
  const recorder = new Recorder();
  const openUrl = vi.fn();
  const data = {
    accounts,
    project_name: PROJECT.name,
    client_id: "client-123",
    picker_api_key: configured ? "restricted-browser-key" : "",
    project_number: configured ? "123456" : "",
    folder_mode_allowed: folders,
    links,
  };
  server.use(
    http.get(PATH, async ({ request }) => {
      await recorder.record(request);
      return HttpResponse.json(data);
    }),
    http.post(`${PATH}/authorize`, async ({ request }) => {
      await recorder.record(request);
      return HttpResponse.json({ url: CONSENT_URL });
    }),
    ...["picks", "folders"].map((endpoint) =>
      http.post(`${PATH}/${endpoint}`, async ({ request }) => {
        await recorder.record(request);
        return HttpResponse.json(data);
      }),
    ),
    http.delete(`${PATH}/picks/:id`, async ({ request }) => {
      await recorder.record(request);
      data.links = [];
      return new HttpResponse(null, { status: 204 });
    }),
  );
  const { GooglePicker } = await import("./GooglePicker");
  const { user } = renderWithProviders(
    <GooglePicker projectId={PROJECT.id} openUrl={openUrl} />,
    { route: ROUTE, viewport: "phone" },
  );
  return { user, recorder, openUrl };
}

test("[P3-11][FR-15.9] T-P3-11-48 missing Picker key still permits authorized links and shows sync errors", async () => {
  const { user, recorder } = await setup({ configured: false, links: [LINK] });
  expect(await screen.findByText(LINK.status_detail)).toBeVisible();
  const url = screen.getByLabelText("Google file URL");
  expect(screen.getByText(/already authorized/i)).toBeVisible();
  const examples = [
    ["document", "Google Doc", "/edit?usp=sharing"],
    ["spreadsheets", "Google Sheet", "/edit?gid=5#gid=5"],
    ["presentation", "Google Slides", "/edit#slide=id.g123"],
  ] as const;
  for (const [i, [kind, name, tail]] of examples.entries()) {
    const id = `proof_${kind}-2`;
    await user.type(url, `https://docs.google.com/${kind}/d/${id}${tail}`);
    await user.click(screen.getByRole("button", { name: "Link file" }));
    await waitFor(() => {
      expect(url).toHaveValue("");
    });
    expect(recorder.sent[i + 1]?.body).toEqual({
      connection_id: ACCOUNT.connection_id,
      project_id: PROJECT.id,
      files: [{ id, name, mimeType: MIME_TYPES[i] }],
    });
  }
  expect(recorder.writes()).toEqual(examples.map(() => `POST ${PATH}/picks`));
});

test("[P3-11][FR-15.9][SEC-4] T-P3-11-49 blocked Picker accepts only direct document links without widening access", async () => {
  const { user, recorder } = await setup();
  const input = await screen.findByLabelText("Google file URL");
  const link = screen.getByRole("button", { name: "Link file" });
  for (const invalid of [
    "http://docs.google.com/document/d/123/edit",
    "https://docs.google.com@example.org/document/d/123/edit",
    "https://docs.google.com.example.org/document/d/123/edit",
    "https://docs.google.com/document/d/a%2fb/edit",
    "https://docs.google.com/forms/d/123/edit",
    "https://docs.google.com/document/d/123/edit/../../foo",
    "https://drive.google.com/open?id=123",
  ]) {
    await user.click(input);
    await user.paste(invalid);
    expect(link).toBeDisabled();
    await user.clear(input);
  }
  expect(recorder.writes()).toEqual([]);
  await user.type(input, LINK.provider_url);
  await user.click(link);
  await waitFor(() => {
    expect(recorder.writes()).toEqual([`POST ${PATH}/picks`]);
  });
});

test("[P3-11][FR-15.9] T-P3-11-10 posts picked ids and never sends the token", async () => {
  const google = mockGoogle();
  const { user, recorder } = await setup();
  const choose = await screen.findByRole("button", { name: "Choose files" });
  await waitFor(() => {
    expect(choose).toBeEnabled();
  });
  await user.click(choose);
  await waitFor(() => {
    expect(recorder.writes()).toEqual([`POST ${PATH}/picks`]);
  });
  expect(recorder.sent[0]?.search).toBe(`?project_id=${PROJECT.id}`);
  expect(recorder.sent[1]?.idempotencyKey).toBeTruthy();
  expect(recorder.sent[1]?.body).toEqual({
    connection_id: ACCOUNT.connection_id,
    project_id: PROJECT.id,
    files: [PICK],
  });
  expect(google.config).toHaveBeenCalledWith(
    expect.objectContaining({
      client_id: "client-123",
      login_hint: ACCOUNT.google_email,
      scope: DRIVE_FILE,
      include_granted_scopes: false,
    }),
  );
  expect(google.types).toHaveBeenCalledWith(MIME_TYPES.join(","));
  expect(google.app).toHaveBeenCalledWith("123456");
  expect(google.key).toHaveBeenCalledWith("restricted-browser-key");
  expect(google.token).toHaveBeenCalledWith(PICKER_TOKEN);
  expect(google.dispose).toHaveBeenCalled();
  expect(
    JSON.stringify([recorder.sent, localStorage, sessionStorage]),
  ).not.toContain(PICKER_TOKEN);
});

test("[P3-11][FR-15.9] T-P3-11-40 hosted mode hides folder controls and cancel leaves the project unchanged", async () => {
  const google = mockGoogle("cancel");
  const { user, recorder } = await setup();
  const choose = await screen.findByRole("button", { name: "Choose files" });
  expect(screen.queryByText(/link a folder/i)).not.toBeInTheDocument();
  await waitFor(() => {
    expect(choose).toBeEnabled();
  });
  await user.click(choose);
  await waitFor(() => {
    expect(google.dispose).toHaveBeenCalled();
  });
  expect(choose).toBeEnabled();
  expect(recorder.writes()).toEqual([]);
});

test("[P3-11][FR-15.9] T-P3-11-41 request file access for the selected Calendar account before opening Picker", async () => {
  const other = {
    ...ACCOUNT,
    connection_id: "01890000-0000-7000-8000-0000000000d2",
    google_email: "blake@example.org",
    picker_granted: false,
  };
  const { user, recorder, openUrl } = await setup({
    accounts: [{ ...ACCOUNT, picker_granted: false }, other],
  });
  await user.selectOptions(
    await screen.findByLabelText("Google account"),
    other.connection_id,
  );
  await user.click(screen.getByRole("button", { name: "Allow file access" }));
  await waitFor(() => {
    expect(openUrl).toHaveBeenCalledWith(CONSENT_URL);
  });
  expect(recorder.writes()).toEqual([`POST ${PATH}/authorize`]);
  expect(recorder.sent[1]?.body).toEqual({
    connection_id: other.connection_id,
    folder: false,
  });
  expect(document.querySelector('script[src*="google.com"]')).toBeNull();
});

test("[P3-11][FR-15.9] T-P3-11-42 self-hosted folder links are explicit and scoped to a project", async () => {
  const { user, recorder } = await setup({
    folders: true,
    accounts: [{ ...ACCOUNT, picker_granted: false, folder_granted: true }],
  });
  await user.click(
    await screen.findByRole("button", { name: "Link a folder" }),
  );
  await user.type(
    screen.getByLabelText(/folder id/i),
    "https://drive.google.com/drive/folders/abc_123?usp=sharing",
  );
  await user.click(screen.getByRole("button", { name: "Link folder" }));
  await waitFor(() => {
    expect(recorder.writes()).toEqual([`POST ${PATH}/folders`]);
  });
  expect(recorder.sent[1]?.body).toEqual({
    connection_id: ACCOUNT.connection_id,
    project_id: PROJECT.id,
    folder_id: "abc_123",
  });
});

test("[P3-11][FR-15.8] T-P3-11-43 show sync errors and confirm unlinking the local copy", async () => {
  const { user, recorder } = await setup({ links: [LINK], accounts: [] });
  expect(await screen.findByText(LINK.status_detail)).toBeVisible();
  await user.click(screen.getByRole("button", { name: `Unlink ${LINK.name}` }));
  expect(recorder.writes()).toEqual([]);
  await user.click(screen.getByRole("button", { name: "Confirm unlink" }));
  await waitFor(() => {
    expect(recorder.writes()).toEqual([`DELETE ${PATH}/picks/${LINK.id}`]);
  });
  await waitFor(() => {
    expect(screen.queryByText(LINK.name)).not.toBeInTheDocument();
  });
});

test("[P3-11][FR-15.8] T-P3-11-44 the Knowledge rail links to the picker and shows Drive documents read-only", async () => {
  const doc = makeDocument({
    project_id: PROJECT.id,
    kind: "synced",
    source: "google_drive",
    title: PICK.name,
    role: null,
    status: "ready",
    provider_url: LINK.provider_url,
  });
  const knowledge = new KnowledgeFake({
    projectId: PROJECT.id,
    documents: [doc],
  });
  server.use(...knowledge.handlers);
  renderWithProviders(
    <KnowledgeSection projectId={PROJECT.id} open onToggle={vi.fn()} />,
    { viewport: "phone" },
  );
  expect(await screen.findByText(PICK.name)).toBeVisible();
  expect(
    screen.getByRole("link", { name: "Link Google Docs" }),
  ).toHaveAttribute("href", ROUTE);
  expect(screen.getByRole("link", { name: /open in source/i })).toHaveAttribute(
    "href",
    LINK.provider_url,
  );
  expect(
    screen.queryByRole("button", { name: /pin|trash/i }),
  ).not.toBeInTheDocument();
});

test("[P3-11][FR-15.9] T-P3-11-45 Calendar saves a restricted Picker key and project number while keeping the client secret", async () => {
  const recorder = new Recorder();
  server.use(
    ...calendarHandlers(recorder),
    http.put("/v1/settings/calendar.google", async ({ request }) => {
      await recorder.record(request);
      return HttpResponse.json({
        values: { client_id: "client-123", project_number: "123456" },
        secrets_set: ["client_secret", "picker_api_key"],
        version: 2,
      });
    }),
  );
  const { user } = renderWithProviders(<CalendarSection />);
  await screen.findByDisplayValue("client-123");
  await user.type(screen.getByLabelText(/cloud project number/i), "123456");
  await user.type(
    screen.getByLabelText(/picker api key/i),
    "restricted-browser-key",
  );
  await user.click(screen.getByRole("button", { name: "Save OAuth client" }));
  await waitFor(() => {
    expect(recorder.sent[0]?.body).toEqual({
      version: 1,
      values: {
        client_id: "client-123",
        picker_api_key: "restricted-browser-key",
        project_number: "123456",
      },
    });
  });
});

test("[P3-11][FR-15.8][SEC-4] T-P3-11-46 keep unexpected source URLs out of linked file actions", async () => {
  const foreign = "https://docs.google.com.example.org/not-a-google-file";
  await setup({ links: [{ ...LINK, provider_url: foreign }], accounts: [] });
  expect(await screen.findByText(LINK.name)).toBeVisible();
  expect(screen.queryByRole("link", { name: /open in source/i })).toBeNull();
  expect(document.querySelector(`a[href="${foreign}"]`)).toBeNull();
});

test("[P3-11][FR-15.9] T-P3-11-47 return from Calendar consent to the same project", async () => {
  const { user, recorder, openUrl } = await setup({
    accounts: [{ ...ACCOUNT, picker_granted: false }],
  });
  await user.click(
    await screen.findByRole("button", { name: "Allow file access" }),
  );
  await waitFor(() => {
    expect(openUrl).toHaveBeenCalledWith(CONSENT_URL);
  });
  server.use(...calendarHandlers(recorder));
  renderWithProviders(<CalendarSection />, {
    route: "/settings/calendar?connecting=1",
  });
  expect(
    await screen.findByRole("link", { name: /return to google docs/i }),
  ).toHaveAttribute("href", ROUTE);
});
