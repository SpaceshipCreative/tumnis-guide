// Settings > Connections (P3-02, FR-14.4): the accounts Tumnis syncs from. Each card shows
// a status chip (with what went wrong when it is not healthy), when it last synced, and
// one action: Reconnect when the sign-in expired, Sign in when it never finished, Sync now
// otherwise. Details opens the connection's settings and Disconnect. Connect account
// opens the wizard. The provider sends the browser back here after its sign-in, with
// `?connection=<id>` (and `&connect_error=1` when it was declined), which opens that card.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import type { ConnectionOut } from "../../../api/types.gen";
import { useWrite } from "../../../lib/fetch";
import { badge } from "../../common/ui";
import {
  BUTTON,
  CARD,
  ERROR,
  HEADING,
  HINT,
  SECONDARY,
  SECTION,
} from "../styles";
import {
  connectionsQuery,
  problemText,
  signInUrl,
  storeConnection,
  syncConnection,
} from "./api";
import { ConnectionDetail } from "./ConnectionDetail";
import { ConnectWizard } from "./ConnectWizard";
import { lastSyncedText, STATUS_CHIP } from "./status";

const REFRESH_MS = 60_000;

export interface ConnectionsProps {
  /** Sends the browser to the provider's sign-in page (the whole window by default). */
  openUrl?: (url: string) => void;
  /** How long to wait between reads of the sign-in page's URL. */
  pollMs?: number;
}

/** What the provider's redirect back here says (read once, on open). */
function returnedFrom(): { id: string | null; declined: boolean } {
  const search = new URLSearchParams(window.location.search);
  return {
    id: search.get("connection"),
    declined: search.get("connect_error") === "1",
  };
}

export function Connections({
  openUrl = (url) => {
    window.location.assign(url);
  },
  pollMs,
}: ConnectionsProps) {
  // No live message carries a connection, so the list refreshes while it is open: the
  // background syncs move status and last sync on their own.
  const [checking, setChecking] = useState<ConnectionOut>();
  const [returned] = useState(returnedFrom);
  const [waitingForAuth, setWaitingForAuth] = useState(
    !!returned.id && !returned.declined,
  );
  useEffect(() => {
    if (!waitingForAuth) return;
    const timeout = window.setTimeout(() => {
      setWaitingForAuth(false);
    }, 60000);
    return () => {
      window.clearTimeout(timeout);
    };
  }, [waitingForAuth]);
  const connections = useQuery({
    ...connectionsQuery(),
    refetchInterval: (query) =>
      checking ||
      query.state.data?.some(
        (row) =>
          (row.provider === "granola" ||
            row.provider === "inbox_zero" ||
            row.provider === "discord") &&
          (row.status === "syncing" ||
            (row.id === returned.id &&
              waitingForAuth &&
              row.status === "pending_auth")),
      )
        ? 2000
        : REFRESH_MS,
  });
  const [openId, setOpenId] = useState<string | null>(returned.id);
  const [message, setMessage] = useState<string | null>(
    returned.declined
      ? "The sign-in did not finish, so nothing was connected. Try again."
      : null,
  );
  const [wizard, setWizard] = useState(false);
  const [signingIn, setSigningIn] = useState<string | null>(null);

  useEffect(() => {
    if (!checking) return;
    const timer = window.setTimeout(() => {
      setMessage(
        "Still waiting for the provider. Check the account status again shortly.",
      );
      setChecking(undefined);
    }, 60000);
    return () => {
      window.clearTimeout(timer);
    };
  }, [checking]);

  useEffect(() => {
    if (!checking) return;
    const current = connections.data?.find((row) => row.id === checking.id);
    // An enqueued sync changes next_sync_at first. Only announce an actual
    // result once the worker has recorded success or a failure.
    if (
      current &&
      current.version > checking.version &&
      (current.last_success_at !== checking.last_success_at ||
        current.status === "auth_required" ||
        (current.status === "degraded" && current.next_sync_at != null))
    ) {
      setMessage(null);
      if (current.provider === "discord" && checking.last_success_at == null) {
        setOpenId(current.id);
      }
      setChecking(undefined);
      return;
    }
  }, [checking, connections.data]);

  async function signIn(id: string) {
    setMessage(null);
    setSigningIn(id);
    try {
      openUrl(await signInUrl(id, { pollMs }));
    } catch (error) {
      setMessage(problemText(error, "The sign-in could not start."));
    } finally {
      setSigningIn(null);
    }
  }

  const items = connections.data ?? [];
  return (
    <section aria-labelledby="connections-title" className={SECTION}>
      <h2 id="connections-title" className={HEADING}>
        Connections
      </h2>
      <p className={HINT}>
        The accounts Tumnis reads mail, notes and messages from. It keeps
        syncing in the background and tells you here when an account needs you.
      </p>
      <p role="status" className={HINT}>
        {message}
      </p>
      {connections.isError && (
        <p role="alert" className={ERROR}>
          The connections could not be loaded.
        </p>
      )}
      {connections.isSuccess && items.length === 0 && (
        <p className={HINT}>No account is connected yet.</p>
      )}
      <ul className="flex flex-col gap-2">
        {items.map((connection) => (
          <li key={connection.id}>
            <ConnectionCard
              connection={connection}
              checking={checking?.id === connection.id}
              onCheck={setChecking}
              open={openId === connection.id}
              signingIn={signingIn === connection.id}
              onToggle={() => {
                setOpenId(openId === connection.id ? null : connection.id);
              }}
              onSignIn={() => void signIn(connection.id)}
              onMessage={setMessage}
            />
          </li>
        ))}
      </ul>
      <div>
        <button
          type="button"
          className={BUTTON}
          onClick={() => {
            setMessage(null);
            setWizard(true);
          }}
        >
          Connect account
        </button>
      </div>
      {wizard && (
        <ConnectWizard
          openUrl={openUrl}
          pollMs={pollMs}
          onClose={(done, discovering) => {
            setWizard(false);
            if (done) setMessage(done);
            if (discovering) setChecking(discovering);
          }}
        />
      )}
    </section>
  );
}

function ConnectionCard({
  connection,
  checking,
  onCheck,
  open,
  signingIn,
  onToggle,
  onSignIn,
  onMessage,
}: {
  connection: ConnectionOut;
  checking: boolean;
  onCheck: (connection: ConnectionOut) => void;
  open: boolean;
  signingIn: boolean;
  onToggle: () => void;
  onSignIn: () => void;
  onMessage: (message: string | null) => void;
}) {
  const queryClient = useQueryClient();
  const granola = connection.provider === "granola";
  const inbox = connection.provider === "inbox_zero";
  const discord = connection.provider === "discord";
  const selected = connection.settings.allowlist?.length ?? 0;
  const guild = connection.settings.extra?.guild_id;
  const canTest = granola || inbox;
  const mailbox = connection.settings.extra?.mailbox;
  const server = connection.settings.extra?.server_url;
  const needsToken =
    discord &&
    (connection.status === "auth_required" ||
      connection.status === "pending_auth");
  const chip = needsToken
    ? { label: "Token needed", tone: "danger" as const }
    : canTest && connection.status === "degraded"
      ? { label: "Check failed", tone: "warning" as const }
      : STATUS_CHIP[connection.status];
  const detailId = `connection-${connection.id}-detail`;

  const syncNow = useWrite<{ idempotencyKey?: string }, ConnectionOut>({
    mutationFn: ({ idempotencyKey }) =>
      syncConnection(connection.id, idempotencyKey),
    onSuccess: (next) => {
      storeConnection(queryClient, next);
      if (canTest) {
        onCheck(next);
        onMessage(
          inbox
            ? "Testing Inbox Zero and importing mail…"
            : "Testing Granola MCP and importing notes…",
        );
      } else if (discord) {
        onCheck(next);
        onMessage(
          selected
            ? "Syncing selected Discord conversations…"
            : "Finding Discord channels…",
        );
      } else onMessage(`Syncing ${connection.account_label}.`);
    },
    onError: (error) => {
      onMessage(problemText(error, "The sync could not start."));
    },
  });

  let action;
  if (needsToken) {
    action = null;
  } else if (connection.status === "auth_required") {
    action = (
      <button
        type="button"
        className={BUTTON}
        disabled={signingIn}
        onClick={onSignIn}
      >
        Reconnect
      </button>
    );
  } else if (connection.status === "pending_auth") {
    action = (
      <button
        type="button"
        className={BUTTON}
        disabled={signingIn}
        onClick={onSignIn}
      >
        Sign in
      </button>
    );
  } else if (connection.status !== "disabled") {
    action = (
      <button
        type="button"
        className={SECONDARY}
        disabled={
          syncNow.isPending ||
          checking ||
          ((canTest || discord) && connection.status === "syncing")
        }
        onClick={() => {
          onMessage(null);
          syncNow.mutate({});
        }}
      >
        {canTest
          ? checking || connection.status === "syncing"
            ? "Checking…"
            : "Test connection"
          : discord && (checking || connection.status === "syncing")
            ? "Syncing…"
            : "Sync now"}
      </button>
    );
  }

  return (
    <div role="group" aria-label={connection.account_label} className={CARD}>
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
        <p className="min-w-0 font-medium [overflow-wrap:anywhere]">
          {connection.account_label}
        </p>
        <span className={badge(chip.tone)}>{chip.label}</span>
      </div>
      {discord && (
        <div className="flex min-w-0 flex-col gap-1 text-sm [overflow-wrap:anywhere]">
          <p className="font-medium">Discord · Read-only</p>
          {typeof guild === "string" && <p className={HINT}>Server {guild}</p>}
          <p className={HINT}>
            {needsToken
              ? "Open Details to replace the bot token."
              : selected
                ? `${selected.toString()} selected. Link the channel IDs in your project’s Connections to see new messages in its Inbox.`
                : "Choose channels in Details before importing messages."}
          </p>
        </div>
      )}
      {inbox && (
        <div className="flex min-w-0 flex-col gap-1 text-sm [overflow-wrap:anywhere]">
          <p className="font-medium">Inbox Zero · Read-only MCP</p>
          {typeof mailbox === "string" && <p>{mailbox}</p>}
          {typeof server === "string" && <p className={HINT}>{server}</p>}
          <p className={HINT}>
            A successful test imports mail and starts sync every{" "}
            {connection.settings.sync_every_min ?? 5} minutes. Only linked
            clients appear in Messages.
          </p>
        </div>
      )}
      {granola && (
        <div className="flex flex-col gap-1">
          <p className="text-sm font-medium">Granola · Read-only MCP</p>
          <p className={HINT}>
            Recording consent applies to all imported meetings. A successful
            test saves summaries and private notes from your active workspace
            and starts sync every {connection.settings.sync_every_min ?? 30}{" "}
            minutes.
          </p>
        </div>
      )}
      {connection.status_detail &&
        !needsToken &&
        !checking &&
        connection.status !== "syncing" && (
          <p
            aria-live="polite"
            className={`text-sm [overflow-wrap:anywhere] ${
              chip.tone === "danger" ? "text-danger" : "text-muted"
            }`}
          >
            {connection.status_detail}
          </p>
        )}
      <p className={HINT}>{lastSyncedText(connection.last_success_at)}</p>
      <div className="flex flex-wrap gap-2">
        {action}
        {(inbox || (discord && selected > 0)) && connection.last_success_at && (
          <a className={SECONDARY} href="/messages">
            Messages
          </a>
        )}
        {granola && connection.last_success_at && (
          <a className={SECONDARY} href="/messages?view=meetings">
            Meeting notes
          </a>
        )}
        <button
          type="button"
          className={SECONDARY}
          aria-expanded={open}
          aria-controls={open ? detailId : undefined}
          onClick={onToggle}
        >
          {open ? "Hide details" : "Details"}
        </button>
      </div>
      {open && (
        <div id={detailId}>
          <ConnectionDetail connection={connection} onMessage={onMessage} />
        </div>
      )}
    </div>
  );
}
