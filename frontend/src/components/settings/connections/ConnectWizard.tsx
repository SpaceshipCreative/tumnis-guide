// Connect an account (P3-02, FR-14.4): pick what to connect, read and accept its consent
// notice when it has one, name the account and how far back to read, then create the
// connection and, for a provider behind a sign-in, start it and send the browser to the
// provider's page once the server has it ready.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";

import type { ConnectionOut, ProviderOut } from "../../../api/types.gen";
import { dialogKeyDown } from "../../../lib/focusTrap";
import { useWrite } from "../../../lib/fetch";
import { DIALOG_BACKDROP, DIALOG_PANEL, DIALOG_TITLE } from "../../common/ui";
import { BUTTON, ERROR, HINT, INPUT, LABEL, SECONDARY } from "../styles";
import {
  createConnection,
  problemText,
  providersQuery,
  signInUrl,
  storeConnection,
  syncConnection,
} from "./api";
import { DISCORD_ID } from "./ChatAllowlist";

const DEFAULT_BACKFILL_DAYS = 30;
const MAX_BACKFILL_DAYS = 3650;

function validInboxServer(value: string) {
  if (!/^https:\/\/[^/\\?#@\s]+(?:\/mcp)?\/?$/i.test(value.trim()))
    return false;
  try {
    const url = new URL(value);
    return ["/", "/mcp", "/mcp/"].includes(url.pathname);
  } catch {
    return false;
  }
}

export function ConnectWizard({
  openUrl,
  pollMs,
  onClose,
}: {
  openUrl: (url: string) => void;
  pollMs?: number | undefined;
  /** Closes the wizard; `done` is what to tell the user when something was made. */
  onClose: (done?: string, discovering?: ConnectionOut) => void;
}) {
  const queryClient = useQueryClient();
  const providers = useQuery(providersQuery());
  const titleId = useId();
  const ids = {
    provider: useId(),
    server: useId(),
    guild: useId(),
    token: useId(),
    mailbox: useId(),
    consent: useId(),
    label: useId(),
    backfill: useId(),
  };
  const first = useRef<HTMLSelectElement>(null);
  const [providerName, setProviderName] = useState("");
  const [server, setServer] = useState("");
  const [guild, setGuild] = useState("");
  // The secret lives only in the password field. It never enters mutation
  // variables, the connection settings or the list cache.
  const botToken = useRef<HTMLInputElement>(null);
  const [hasToken, setHasToken] = useState(false);
  const [mailbox, setMailbox] = useState("");
  const [consent, setConsent] = useState(false);
  const [label, setLabel] = useState("");
  const [backfill, setBackfill] = useState(String(DEFAULT_BACKFILL_DAYS));
  const [error, setError] = useState<string | null>(null);
  const [step, setStep] = useState<"form" | "signing-in">("form");

  const list = providers.data ?? [];
  const provider: ProviderOut | undefined =
    list.find((p) => p.provider === providerName) ?? list[0];
  const inbox = provider?.provider === "inbox_zero";
  const discord = provider?.provider === "discord";
  const cap = Math.min(
    provider?.backfill_cap_days ?? MAX_BACKFILL_DAYS,
    MAX_BACKFILL_DAYS,
  );

  useEffect(() => {
    first.current?.focus();
  }, [providers.isSuccess]);

  const create = useWrite<
    { provider: ProviderOut; idempotencyKey?: string },
    ConnectionOut
  >({
    mutationFn: ({ provider: chosen, idempotencyKey }) =>
      createConnection(
        {
          provider: chosen.provider,
          account_label: label.trim(),
          consent_acknowledged: chosen.consent_notice != null && consent,
          ...(chosen.provider === "discord" && {
            bot_token: botToken.current?.value.trim() ?? "",
          }),
          settings: {
            backfill_days: Number(backfill),
            ...(chosen.provider === "discord" && {
              extra: { guild_id: guild.trim() },
            }),
            ...(chosen.provider === "inbox_zero"
              ? {
                  extra: { server_url: server.trim(), mailbox: mailbox.trim() },
                }
              : {}),
          },
        },
        idempotencyKey,
      ),
    onSuccess: async (created, { provider: chosen }) => {
      storeConnection(queryClient, created);
      if (chosen.provider === "discord") {
        if (botToken.current) botToken.current.value = "";
        try {
          const next = await syncConnection(created.id, crypto.randomUUID());
          onClose(
            "Finding Discord channels. No messages are selected yet.",
            next,
          );
        } catch {
          onClose(
            "Saved the Discord connection. Use Sync now to find channels.",
          );
        }
        return;
      }
      if (chosen.auth === "none") {
        onClose(`Connected ${created.account_label}.`);
        return;
      }
      setStep("signing-in");
      try {
        openUrl(await signInUrl(created.id, { pollMs }));
      } catch (failure) {
        onClose(
          `${created.account_label} is waiting for you to sign in. ${problemText(
            failure,
            "The sign-in could not start.",
          )}`,
        );
      }
    },
    onError: (failure) => {
      setError(problemText(failure, "The account could not be connected."));
    },
  });

  const days = Number(backfill);
  const ready =
    provider !== undefined &&
    (!discord || (DISCORD_ID.test(guild.trim()) && hasToken)) &&
    (provider.consent_notice == null || consent) &&
    (!inbox ||
      (validInboxServer(server) &&
        /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(mailbox.trim()))) &&
    label.trim() !== "" &&
    Number.isInteger(days) &&
    days >= 1 &&
    days <= cap;

  return (
    <div className={DIALOG_BACKDROP}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className={`${DIALOG_PANEL} scroll-pb-20`}
        onKeyDown={(event) => {
          if (step === "form")
            dialogKeyDown(event, () => {
              onClose();
            });
        }}
      >
        <h3 id={titleId} className={DIALOG_TITLE}>
          Connect an account
        </h3>
        {providers.isPending && <p className={HINT}>Loading…</p>}
        {providers.isError && (
          <p role="alert" className={ERROR}>
            What can be connected could not be loaded.
          </p>
        )}
        {step === "signing-in" ? (
          <p role="status" className={HINT}>
            Opening {provider?.label ?? "the provider"} to sign in…
          </p>
        ) : (
          provider && (
            <form
              className="flex min-w-0 flex-col gap-2 sm:gap-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (!ready) return;
                setError(null);
                create.mutate({ provider });
              }}
            >
              <label htmlFor={ids.provider} className={LABEL}>
                Service
              </label>
              <select
                id={ids.provider}
                ref={first}
                className={INPUT}
                value={provider.provider}
                onChange={(e) => {
                  const next = list.find((p) => p.provider === e.target.value);
                  setBackfill(
                    String(
                      Math.min(
                        next?.provider === "inbox_zero"
                          ? 1
                          : DEFAULT_BACKFILL_DAYS,
                        next?.backfill_cap_days ?? MAX_BACKFILL_DAYS,
                      ),
                    ),
                  );
                  setProviderName(e.target.value);
                  setGuild("");
                  setHasToken(false);
                  setError(null);
                  setConsent(false);
                }}
              >
                {list.map((p) => (
                  <option key={p.provider} value={p.provider}>
                    {p.label}
                  </option>
                ))}
              </select>
              {discord && (
                <>
                  <p className={HINT}>
                    Use a dedicated read-only bot. Pick channels after
                    connecting.
                  </p>
                  <details className="text-sm">
                    <summary className="min-h-11 cursor-pointer py-3 font-medium text-accent">
                      Discord setup
                    </summary>
                    <p className={HINT}>
                      Give the bot View Channels and Read Message History
                      permissions. Enable Message Content Intent in the
                      Developer Portal. In Discord, enable Developer Mode and
                      use Copy Server ID.
                    </p>
                  </details>
                  <label htmlFor={ids.guild} className={LABEL}>
                    Server ID
                  </label>
                  <input
                    id={ids.guild}
                    className={INPUT}
                    inputMode="numeric"
                    autoComplete="off"
                    placeholder="17–20 digits"
                    value={guild}
                    required
                    onChange={(event) => {
                      setGuild(event.target.value);
                    }}
                  />
                  {guild && !DISCORD_ID.test(guild.trim()) && (
                    <p className={ERROR}>Enter a 17–20 digit server ID.</p>
                  )}
                  <label htmlFor={ids.token} className={LABEL}>
                    Bot token
                  </label>
                  <input
                    id={ids.token}
                    ref={botToken}
                    className={INPUT}
                    type="password"
                    autoComplete="off"
                    spellCheck={false}
                    required
                    onChange={(event) => {
                      setHasToken(!!event.target.value.trim());
                    }}
                  />
                </>
              )}
              {inbox && (
                <>
                  <p className="rounded-lg border border-border bg-surface-muted p-3 text-sm">
                    Read-only access covers linked inboxes. Tumnis imports only
                    the mailbox below. Replies stay in Inbox Zero.
                  </p>
                  <label htmlFor={ids.server} className={LABEL}>
                    Inbox Zero URL
                  </label>
                  <input
                    id={ids.server}
                    type="url"
                    required
                    className={INPUT}
                    placeholder="https://mail.example.com"
                    autoComplete="off"
                    spellCheck={false}
                    value={server}
                    onChange={(e) => {
                      setServer(e.target.value);
                    }}
                  />
                  {server && !validInboxServer(server) && (
                    <p className={ERROR}>
                      Use an HTTPS address ending at the host or /mcp.
                    </p>
                  )}
                  <label htmlFor={ids.mailbox} className={LABEL}>
                    Mailbox email
                  </label>
                  <input
                    id={ids.mailbox}
                    type="email"
                    required
                    maxLength={254}
                    className={INPUT}
                    placeholder="you@example.com"
                    value={mailbox}
                    onChange={(e) => {
                      setMailbox(e.target.value);
                    }}
                  />
                </>
              )}
              {provider.consent_notice && (
                <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface-muted p-3">
                  <p className="text-sm [overflow-wrap:anywhere]">
                    {provider.consent_notice}
                  </p>
                  {provider.provider === "granola" && (
                    <p className={HINT}>
                      Read-only MCP imports summaries, private notes, attendees
                      and actions. No transcripts or attachments.
                    </p>
                  )}
                  <label
                    htmlFor={ids.consent}
                    className="flex min-h-11 items-center gap-2 text-sm"
                  >
                    <input
                      id={ids.consent}
                      type="checkbox"
                      className="size-5"
                      checked={consent}
                      onChange={(e) => {
                        setConsent(e.target.checked);
                      }}
                    />
                    I understand and agree
                  </label>
                </div>
              )}
              <label htmlFor={ids.label} className={LABEL}>
                Account name
              </label>
              <input
                id={ids.label}
                className={INPUT}
                maxLength={120}
                placeholder={
                  discord
                    ? "Team chat"
                    : provider.provider === "granola"
                      ? "Work meetings"
                      : "Work mail"
                }
                value={label}
                onChange={(e) => {
                  setLabel(e.target.value);
                }}
              />
              <label htmlFor={ids.backfill} className={LABEL}>
                Days to look back
              </label>
              <input
                id={ids.backfill}
                className={INPUT}
                type="number"
                inputMode="numeric"
                min={1}
                max={cap}
                value={backfill}
                onChange={(e) => {
                  setBackfill(e.target.value);
                }}
              />
              <p className={HINT}>
                {inbox ? (
                  "Try one day first. Test connection imports mail."
                ) : (
                  <>Up to {cap} days.</>
                )}
                {provider.provider === "granola" && " Try 1 day first."}
              </p>
              {error && (
                <p role="alert" className={ERROR}>
                  {error}
                </p>
              )}
              <div className="sticky -bottom-5 -mx-1 -mb-3 flex flex-wrap justify-end gap-2 bg-surface px-1 pt-2 pb-3">
                <button
                  type="button"
                  className={SECONDARY}
                  onClick={() => {
                    onClose();
                  }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className={BUTTON}
                  disabled={!ready || create.isPending}
                >
                  Connect
                </button>
              </div>
            </form>
          )
        )}
      </div>
    </div>
  );
}
