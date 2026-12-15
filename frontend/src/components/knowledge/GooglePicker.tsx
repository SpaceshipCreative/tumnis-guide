// A standalone document so ordinary project and Settings pages never load Picker.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import * as z from "zod";

import { knowledgeListGoogleSourcesOptions } from "../../api/@tanstack/react-query.gen";
import type {
  GoogleAccountOut,
  GoogleFolderIn,
  GooglePicksIn,
  GoogleSourcesOut,
} from "../../api/types.gen";
import {
  zGoogleAuthorizeOut,
  zGoogleFolderIn,
  zGoogleSourcesOut,
} from "../../api/zod.gen";
import { ApiError, apiWrite } from "../../lib/fetch";
import {
  BUTTON_PRIMARY,
  BUTTON_QUIET,
  CARD,
  CARD_BODY,
  ERROR_TEXT,
  FIELD,
  FIELD_LABEL,
  HINT,
} from "../common/ui";
import { Icon } from "../common/icons";
import { googleReturn, rememberGoogleReturn } from "./googleLinks";
import { GoogleLinks } from "./LinkedGoogleFiles";
import {
  authorizedFile,
  chooseGoogleFiles,
  preparePicker,
} from "./pickerClient";

const PATH = "/knowledge/sources/google";

export default function PickerPage() {
  const project = z
    .uuid()
    .safeParse(new URLSearchParams(window.location.search).get("project"));
  useEffect(() => {
    document.title = "Link Google Docs · Tumnis Guide";
  }, []);
  return project.success ? (
    <GooglePicker projectId={project.data} />
  ) : (
    <main className="mx-auto max-w-2xl p-5">
      <h1 className="text-2xl font-semibold">Choose a project first</h1>
      <p className={HINT}>
        Open a project's Knowledge section to link Google Docs.
      </p>
      <a className={BUTTON_QUIET} href="/projects">
        View projects
      </a>
    </main>
  );
}
type Selection =
  Omit<GooglePicksIn, "project_id"> | Omit<GoogleFolderIn, "project_id">;
type Save = (input: Selection) => Promise<void>;

function problemText(error: unknown, fallback: string) {
  return error instanceof ApiError
    ? (error.problem.detail ?? fallback)
    : fallback;
}

function RequestAccess({
  account,
  openUrl,
  folder,
  projectId,
}: {
  account: GoogleAccountOut;
  openUrl: (url: string) => void;
  folder: boolean;
  projectId: string;
}) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  async function request() {
    setFailed(false);
    setBusy(true);
    try {
      const { url } = await apiWrite({
        kind: "create",
        method: "POST",
        path: `${PATH}/authorize`,
        body: { connection_id: account.connection_id, folder },
        schema: zGoogleAuthorizeOut,
        idempotencyKey: crypto.randomUUID(),
      });
      const target = new URL(url);
      if (
        target.origin !== "https://accounts.google.com" ||
        target.pathname !== "/o/oauth2/v2/auth" ||
        target.username ||
        target.password
      )
        throw new Error("Unexpected consent page");
      rememberGoogleReturn({
        projectId,
        connectionId: account.connection_id,
        folder,
      });
      openUrl(url);
    } catch {
      setFailed(true);
      setBusy(false);
    }
  }
  return (
    <>
      <button
        type="button"
        className={`${BUTTON_PRIMARY} self-start`}
        disabled={busy}
        onClick={() => void request()}
      >
        {busy
          ? "Opening Google…"
          : folder
            ? "Allow folder access"
            : "Allow file access"}
      </button>
      {failed && (
        <p role="alert" className={ERROR_TEXT}>
          Could not open Google. Check the account in Calendar settings.
        </p>
      )}
    </>
  );
}

function folderId(value: string) {
  const raw = value.trim();
  const match =
    /^https:\/\/drive\.google\.com\/drive\/(?:u\/\d+\/)?folders\/([a-zA-Z0-9_-]+)\/?(?:[?#].*)?$/.exec(
      raw,
    );
  const id = zGoogleFolderIn.shape.folder_id.safeParse(match?.[1] ?? raw);
  return id.success ? id.data : null;
}

function LinkByUrl({
  account,
  save,
  folder = false,
}: {
  account: GoogleAccountOut;
  save: Save;
  folder?: boolean;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const id = folder ? folderId(text) : undefined;
  const file = folder ? undefined : authorizedFile(text);
  const valid = !!(id ?? file);
  async function submit() {
    if (!valid || busy) return;
    setFailure("");
    setBusy(true);
    const connection_id = account.connection_id;
    try {
      if (id) await save({ connection_id, folder_id: id });
      else if (file) await save({ connection_id, files: [file] });
      setText("");
    } catch (error) {
      setFailure(
        problemText(
          error,
          "Could not save the link. Check your Google access and try again.",
        ),
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      {!folder && (
        <p
          id="google-url-hint"
          className="rounded-lg bg-surface-muted p-3 text-sm"
        >
          Google Picker is unavailable. Paste a link only for a file already
          authorized for this Google app. A link alone cannot grant access.
        </p>
      )}
      <label className={FIELD_LABEL}>
        {folder ? "Drive folder ID or URL" : "Google file URL"}
        <input
          className={FIELD}
          value={text}
          type={folder ? "text" : "url"}
          aria-describedby={folder ? undefined : "google-url-hint"}
          onChange={(event) => {
            setText(event.target.value);
            setFailure("");
          }}
          placeholder={
            folder
              ? "https://drive.google.com/drive/folders/…"
              : "https://docs.google.com/document/d/…"
          }
          autoComplete="off"
          disabled={busy}
          required
        />
      </label>
      {text && !valid && (
        <p role="status" className={HINT}>
          {folder
            ? "Paste a Google Drive folder URL or its ID."
            : "Use an HTTPS link to a Doc, Sheet or Slide deck on docs.google.com."}
        </p>
      )}
      <button
        type="submit"
        disabled={!valid || busy}
        className={`${BUTTON_PRIMARY} self-start`}
      >
        {folder ? "Link folder" : "Link file"}
      </button>
      {failure && (
        <p role="alert" className={ERROR_TEXT}>
          {failure}
        </p>
      )}
    </form>
  );
}

function PickFiles({
  data,
  account,
  save,
}: {
  data: GoogleSourcesOut;
  account: GoogleAccountOut;
  save: Save;
}) {
  const [libraries, setLibraries] = useState<Awaited<
    ReturnType<typeof preparePicker>
  > | null>();
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    void preparePicker().then(
      (ready) => {
        if (active) setLibraries(ready);
      },
      () => {
        if (active) setLibraries(null);
      },
    );
    return () => {
      active = false;
    };
  }, []);
  if (libraries === null) return <LinkByUrl account={account} save={save} />;
  async function choose() {
    if (!libraries || busy) return;
    setBusy(true);
    setProblem("");
    try {
      const files = await chooseGoogleFiles(
        libraries,
        data,
        account.google_email,
      );
      if (files.length)
        await save({ connection_id: account.connection_id, files });
    } catch (error) {
      setProblem(
        problemText(
          error,
          "Could not link files. Check Google access and allow pop-ups, then try again.",
        ),
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <button
        type="button"
        disabled={busy || !libraries}
        onClick={() => void choose()}
        className={`${BUTTON_PRIMARY} self-start`}
      >
        Choose files
      </button>
      {problem && (
        <p role="alert" className={ERROR_TEXT}>
          {problem}
        </p>
      )}
    </>
  );
}

export function GooglePicker({
  projectId,
  openUrl = (url) => {
    window.location.assign(url);
  },
}: {
  projectId: string;
  openUrl?: (url: string) => void;
}) {
  const client = useQueryClient();
  const options = knowledgeListGoogleSourcesOptions({
    query: { project_id: projectId },
  });
  const { data, isError } = useQuery({
    ...options,
    refetchInterval: (query) =>
      query.state.data?.links.some((link) => link.status === "pending")
        ? 15000
        : false,
  });
  const [pending] = useState(() => {
    const target = googleReturn();
    return target?.projectId === projectId ? target : undefined;
  });
  useEffect(() => {
    rememberGoogleReturn();
  }, []);
  const [selection, setSelection] = useState(pending?.connectionId ?? "");
  const [folderMode, setFolderMode] = useState(pending?.folder ?? false);
  const folder = !!data?.folder_mode_allowed && folderMode;
  const account =
    data?.accounts.find((item) => item.connection_id === selection) ??
    data?.accounts[0];
  const [message, setMessage] = useState("");
  async function save(body: Selection) {
    const saved = await apiWrite<GoogleSourcesOut>({
      kind: "create",
      method: "POST",
      path: `${PATH}/${"folder_id" in body ? "folders" : "picks"}`,
      body: { project_id: projectId, ...body },
      schema: zGoogleSourcesOut,
      idempotencyKey: crypto.randomUUID(),
    });
    client.setQueryData(options.queryKey, saved);
    setMessage(
      "Selection saved. Tumnis will sync your files in the background.",
    );
  }
  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-5 p-4 md:pt-12">
      <a
        href={`/projects/${encodeURIComponent(projectId)}`}
        className="flex min-h-11 items-center gap-2 self-start text-sm font-medium text-accent"
      >
        <span className="rotate-180">
          <Icon name="arrow" />
        </span>
        Back to project
      </a>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">
          Link Google Docs
        </h1>
        {data && (
          <p className="mt-1 wrap-anywhere text-muted">
            Project · {data.project_name}
          </p>
        )}
      </div>
      {isError ? (
        <p role="alert" className={ERROR_TEXT}>
          Could not load Google accounts.
        </p>
      ) : !data ? (
        <p role="status">Loading accounts…</p>
      ) : (
        <section className={`${CARD} ${CARD_BODY} gap-4`}>
          {!account ? (
            <p className="text-sm">
              Connect a Google account in{" "}
              <a
                className="font-medium text-accent underline"
                href="/settings/calendar"
              >
                Calendar settings
              </a>{" "}
              to add files.
            </p>
          ) : (
            <>
              <label className={FIELD_LABEL}>
                Google account
                <select
                  value={account.connection_id}
                  className={FIELD}
                  onChange={(event) => {
                    setSelection(event.target.value);
                    setMessage("");
                  }}
                >
                  {data.accounts.map((item) => (
                    <option key={item.connection_id} value={item.connection_id}>
                      {item.google_email}
                    </option>
                  ))}
                </select>
              </label>
              {data.folder_mode_allowed && (
                <div
                  role="group"
                  aria-label="Link type"
                  className="flex flex-wrap gap-2"
                >
                  {["Individual files", "Link a folder"].map((name, i) => (
                    <button
                      key={name}
                      type="button"
                      className={`${BUTTON_QUIET} min-h-11 aria-pressed:bg-accent-soft aria-pressed:font-semibold`}
                      aria-pressed={folder === (i === 1)}
                      onClick={() => {
                        setFolderMode(i === 1);
                        setMessage("");
                      }}
                    >
                      {name}
                    </button>
                  ))}
                </div>
              )}
              <p className={HINT}>
                {folder
                  ? "Folder sync needs read access to your entire Drive. Only files in the folder you link will be imported, including new files."
                  : "Choose Docs, Sheets and Slides to sync with this project. Linked files are read-only here. Edit the originals in Google Drive."}
              </p>
              {!data.client_id ? (
                <p className="text-sm">
                  Set up a Google OAuth client in{" "}
                  <a
                    href="/settings/calendar"
                    className="text-accent underline"
                  >
                    Calendar settings
                  </a>
                  .
                </p>
              ) : !(folder
                  ? account.folder_granted
                  : account.picker_granted) ? (
                <RequestAccess
                  key={account.connection_id}
                  account={account}
                  projectId={projectId}
                  folder={folder}
                  openUrl={openUrl}
                />
              ) : folder || !data.picker_api_key || !data.project_number ? (
                <LinkByUrl
                  key={account.connection_id + String(folder)}
                  account={account}
                  folder={folder}
                  save={save}
                />
              ) : (
                <PickFiles
                  key={account.connection_id}
                  account={account}
                  data={data}
                  save={save}
                />
              )}
              {message && (
                <p role="status" className="text-sm text-success">
                  {message}
                </p>
              )}
            </>
          )}
        </section>
      )}
      {data && data.links.length > 0 && (
        <GoogleLinks data={data} projectId={projectId} />
      )}
    </main>
  );
}
