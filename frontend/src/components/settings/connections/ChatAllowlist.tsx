import { useId, useState } from "react";

import type { ConnectionSettings } from "../../../api/types.gen";
import { HINT, INPUT, LABEL, SECONDARY } from "../styles";

// Discord IDs exceed the safe integer range. Keep the exact digits throughout.
export const DISCORD_ID = /^[1-9][0-9]{16,19}$/;

interface Conversation {
  id: string;
  name: string;
  kind: "channel" | "dm";
}

function isConversation(value: unknown): value is Conversation {
  if (!value || typeof value !== "object") return false;
  const row = value as Partial<Conversation>;
  return (
    typeof row.id === "string" &&
    DISCORD_ID.test(row.id) &&
    typeof row.name === "string" &&
    (row.kind === "channel" || row.kind === "dm")
  );
}

export function ChatAllowlist({
  settings,
  draft,
  onChange,
}: {
  settings: ConnectionSettings;
  draft: ConnectionSettings | undefined;
  onChange: (next: ConnectionSettings) => void;
}) {
  const dmId = useId();
  const [dm, setDm] = useState("");
  const listed = settings.extra?.conversations;
  const conversations = Array.isArray(listed)
    ? listed.filter(isConversation)
    : [];
  const byId = new Map(conversations.map((item) => [item.id, item]));
  const saved = settings.allowlist ?? [];
  const selected = draft?.allowlist ?? saved;
  const checked = new Set(selected);
  // A pasted DM ID needs to remain a DM even if the worker later finds a
  // server channel with this ID. Preserve the choice until explicitly removed.
  const dms = new Set<string>();
  for (const ids of [settings.extra?.dm_ids, draft?.extra?.dm_ids]) {
    if (Array.isArray(ids)) {
      for (const id of ids) if (typeof id === "string") dms.add(id);
    }
  }
  const missing = [...new Set([...saved, ...selected])].filter(
    (id) => !byId.has(id),
  );
  function select(allowlist: string[], addedDM?: string) {
    const dm_ids = allowlist.filter(
      (id) => id === addedDM || dms.has(id) || byId.get(id)?.kind === "dm",
    );
    onChange({ ...settings, allowlist, extra: { ...settings.extra, dm_ids } });
  }
  const changed =
    selected.length !== saved.length || saved.some((id) => !checked.has(id));
  const value = dm.trim();
  const hint = checked.has(value)
    ? "Already selected."
    : byId.get(value)?.kind === "channel"
      ? "That ID belongs to a server channel. Select it above."
      : !DISCORD_ID.test(value)
        ? "Enter a 17–20 digit channel ID."
        : null;

  function addDM() {
    if (hint) return;
    select([...selected, value], value);
    setDm("");
  }

  return (
    <fieldset className="flex min-w-0 flex-col gap-2">
      <legend className="mb-1 font-medium">Conversations to import</legend>
      <p className={HINT}>
        Selected channels include public threads. Removing a selection stops
        future imports and keeps messages already saved.
      </p>
      {conversations.length === 0 && (
        <p className={HINT}>
          No channels found yet. Use Sync now to refresh the list.
        </p>
      )}
      {conversations.length + missing.length > 0 && (
        <div className="max-h-64 divide-y divide-border overflow-y-auto rounded-lg border border-border">
          {[
            ...conversations,
            ...missing.map((id) => ({
              id,
              name: dms.has(id)
                ? "DM pending verification"
                : "Unavailable channel",
              kind: "unknown",
            })),
          ].map(({ id, name, kind }) => (
            <label
              key={id}
              className="flex min-h-11 cursor-pointer items-center gap-3 px-3 py-2 text-sm hover:bg-surface-muted"
            >
              <input
                type="checkbox"
                className="size-5 shrink-0 accent-accent"
                checked={checked.has(id)}
                onChange={(event) => {
                  select(
                    event.target.checked
                      ? [...selected, id]
                      : selected.filter((item) => item !== id),
                  );
                }}
              />
              <span className="min-w-0 [overflow-wrap:anywhere]">
                <span className="block font-medium">
                  {kind === "channel" ? "#" : kind === "dm" ? "DM · " : ""}
                  {name}
                </span>
                <span className="block select-text text-muted tabular-nums">
                  {id}
                </span>
              </span>
            </label>
          ))}
        </div>
      )}
      <label className={LABEL} htmlFor={dmId}>
        DM channel ID
      </label>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <input
          id={dmId}
          className={`${INPUT} flex-[1_1_12rem]`}
          value={dm}
          inputMode="numeric"
          autoComplete="off"
          onChange={(event) => {
            setDm(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              addDM();
            }
          }}
        />
        <button
          type="button"
          className={`${SECONDARY} shrink-0`}
          disabled={hint !== null}
          onClick={addDM}
        >
          Add DM
        </button>
      </div>
      <p className={HINT}>
        {value && hint
          ? hint
          : "Only one-to-one messages with this bot can be imported."}
      </p>
      <p className="text-sm font-medium" role="status">
        {selected.length === 0
          ? "No conversations selected."
          : `${selected.length.toString()} selected.`}
        {changed && " Save settings to apply."}
      </p>
    </fieldset>
  );
}
