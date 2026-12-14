"""integrations pure rules: no I/O, `now` and `tz` passed in.

Taint (SAF-1 groundwork, FR-14.2): outside content is untrusted, and whatever is made from
it carries the taint. Ownership: each canonical record type lives in one module's table.

Connections (P3-02): a connection's status and what a sync outcome makes of it, the
backfill window (Data flow rule 3), the sync cadence with failure backoff, and each
provider's request limit.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Final, Literal
from uuid import UUID, uuid5

from pydantic import BaseModel, Field, model_validator

GRANOLA_NOTICE_VERSION: Final = 1

RecordOwner = Literal["integrations", "calendar", "knowledge"]


def client_owners(links: Iterable[tuple[UUID, str]]) -> dict[str, UUID | None]:
    """Keep shared senders in the workspace feed without guessing their project."""
    owners: dict[str, UUID | None] = {}
    for project_id, value in links:
        key = value.strip().lower()
        if owners.setdefault(key, project_id) != project_id:
            owners[key] = None
    return owners


def commitment_contact(addresses: Iterable[object], own_accounts: Iterable[str]) -> str | None:
    """A single identifiable external contact. Never guess between participants."""
    own = {account.strip().lower() for account in own_accounts}
    contacts = {
        address.strip().lower()
        for address in addresses
        if isinstance(address, str) and re.fullmatch(r"[^@\s]+@[^@\s]+", address.strip())
    } - own
    return contacts.pop() if len(contacts) == 1 else None


def meeting_project(
    attendees: Iterable[str],
    addresses: Mapping[str, UUID | None],
    domains: Mapping[str, UUID | None],
) -> UUID | None:
    """Suggest a project only when every matched attendee points to the same one."""
    return meeting_clients(attendees, addresses, domains)[0]


def meeting_clients(
    attendees: Iterable[str],
    addresses: Mapping[str, UUID | None],
    domains: Mapping[str, UUID | None],
) -> tuple[UUID | None, list[str]]:
    """Return only the linked people and companies present in a single-project meeting."""
    matched: dict[str, UUID | None] = {}
    for attendee in attendees:
        sender = attendee.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+", sender):
            continue
        domain = sender.split("@")[1]
        if sender in addresses:
            matched[sender] = addresses[sender]
        elif domain in domains:
            matched[domain] = domains[domain]
    owners = set(matched.values())
    if len(owners) != 1 or None in owners:
        return None, []
    return owners.pop(), list(matched)


def meeting_actions(note_id: UUID, actions: Iterable[str]) -> dict[UUID, str]:
    """Keep action IDs stable across reordering, whitespace edits and task renames."""
    result: dict[UUID, str] = {}
    for action in actions:
        title = " ".join(action.split())
        if title:
            result[uuid5(note_id, title)] = title
    return result


NON_INCOMING: Final = ("sent", "draft", "drafts", "outbox", "spam", "trash")

RECORD_OWNERS: Final[dict[str, RecordOwner]] = {
    "person": "integrations",
    "thread": "integrations",
    "message": "integrations",
    "note": "integrations",
    "artifact": "integrations",
    "event": "calendar",
    "document": "knowledge",
}


def propagate_taint(*tainted: bool) -> bool:
    """Tainted when any input is (SAF-1): a context item, a proposal or a task made from
    outside content carries the taint of what it came from. No inputs: trusted."""
    return any(tainted)


def record_owner(record_type: str) -> RecordOwner:
    """The module that owns a canonical record type's table; ValueError for a type no
    module owns."""
    try:
        return RECORD_OWNERS[record_type]
    except KeyError:
        raise ValueError(f"unknown canonical record type {record_type!r}") from None


# --- Connections (P3-02) -----------------------------------------------------------------------


class ConnectionStatus(StrEnum):
    pending_auth = "pending_auth"  # created, never signed in
    ok = "ok"
    syncing = "syncing"
    degraded = "degraded"  # the last sync failed; retrying with backoff
    auth_required = "auth_required"  # the grant is gone; the user must reconnect
    disabled = "disabled"  # disconnected


class SyncOutcome(StrEnum):
    success = "success"
    transient_error = "transient_error"
    auth_error = "auth_error"


class ConnectionSettings(BaseModel):
    """What the user sets per connection; never credentials."""

    backfill_days: int = Field(default=30, ge=1, le=3650)  # Data flow rule 3
    sync_every_min: int | None = Field(default=None, ge=1, le=1440)  # None: provider default
    allowlist: list[str] = Field(default_factory=list, max_length=500)  # channels, prefixes
    extra: dict[str, Any] = Field(default_factory=dict)


def is_allowlisted(conversation_id: str, settings: ConnectionSettings) -> bool:
    """Only the stable ID grants history access. An empty selection grants none."""
    return conversation_id in settings.allowlist


def thread_followup_open(last_reply: datetime, now: datetime, days: int = 7) -> bool:
    return last_reply >= now - timedelta(days=days)


DISCORD_BACKFILL_DAYS: Final = 30


def discord_guild(settings: ConnectionSettings, previous: ConnectionSettings | None) -> str:
    """The user chooses IDs. Discovery alone can supply display names and channel kinds."""
    extra = settings.extra
    guild = extra.get("guild_id")
    if not isinstance(guild, str) or not re.fullmatch(r"[1-9][0-9]{16,19}", guild):
        raise ValueError("Enter the numeric Discord server ID.")
    if settings.backfill_days > DISCORD_BACKFILL_DAYS:
        raise ValueError("Choose up to 30 days of Discord history.")
    if previous is None:
        if settings.allowlist or set(extra) != {"guild_id"}:
            raise ValueError("Connect the server before selecting conversations.")
    elif (
        guild != previous.extra.get("guild_id")
        or extra.keys() - {"guild_id", "conversations", "dm_ids"}
        or extra.get("conversations") != previous.extra.get("conversations")
    ):
        raise ValueError("Reload channels from Discord. Create a new connection to change server.")
    ids = settings.allowlist
    dm_ids = extra.get("dm_ids", [])
    if (
        len(set(ids)) != len(ids)
        or any(not re.fullmatch(r"[1-9][0-9]{16,19}", cid) for cid in ids)
        or not isinstance(dm_ids, list)
        or any(cid not in ids for cid in dm_ids)
    ):
        raise ValueError("Select each channel or bot DM by its numeric ID.")
    return guild


@dataclass(frozen=True)
class ProviderLimit:
    requests: int
    period_s: int


# Per provider account (plan defaults; Granola documents about 100 a minute, so 90 leaves
# headroom). `fake` is the framework's scripted source.
PROVIDER_LIMITS: Final[Mapping[str, ProviderLimit]] = {
    "fake": ProviderLimit(requests=10, period_s=60),
    "granola": ProviderLimit(requests=90, period_s=60),
    "inbox_zero": ProviderLimit(requests=60, period_s=60),
    "discord": ProviderLimit(requests=5, period_s=1),  # conservative, plus route Retry-After
    "slack": ProviderLimit(requests=45, period_s=60),
    "google_drive": ProviderLimit(requests=300, period_s=60),
}
DEFAULT_LIMIT: Final = ProviderLimit(requests=60, period_s=60)  # plan default

# Minutes between syncs (PRD where noted, else plan defaults).
DEFAULT_SYNC_MIN: Final[Mapping[str, int]] = {
    "fake": 5,
    "inbox_zero": 5,  # PRD
    "granola": 30,
    "chat": 5,
    "discord": 5,  # chat plan default
    "google_drive": 10,  # PRD
    "s3": 15,  # PRD
}
FALLBACK_SYNC_MIN: Final = 15  # plan default for a provider not listed
MAX_BACKOFF_MIN: Final = 60  # plan default

# What a sync outcome makes of each status (T-P3-02-08). A transient error leaves a
# connection that never synced, or that waits for a new sign-in, where it is.
_S = ConnectionStatus
_O = SyncOutcome
STATUS_TABLE: Final[Mapping[tuple[ConnectionStatus, SyncOutcome], ConnectionStatus]] = {
    **{(status, _O.success): (_S.disabled if status is _S.disabled else _S.ok) for status in _S},
    **{
        (status, _O.auth_error): (_S.disabled if status is _S.disabled else _S.auth_required)
        for status in _S
    },
    **{
        (status, _O.transient_error): (
            _S.degraded if status in (_S.ok, _S.syncing, _S.degraded) else status
        )
        for status in _S
    },
}


def provider_limit(provider: str) -> ProviderLimit:
    """The provider's request limit per account (plan default for one not listed)."""
    return PROVIDER_LIMITS.get(provider, DEFAULT_LIMIT)


def sync_every(provider: str, settings: ConnectionSettings) -> int:
    """Minutes between syncs: the connection's setting, else the provider's default."""
    return settings.sync_every_min or DEFAULT_SYNC_MIN.get(provider, FALLBACK_SYNC_MIN)


def backfill_start(
    now: datetime, settings: ConnectionSettings, provider_cap_days: int | None
) -> datetime:
    """How far back the first sync reaches (Data flow rule 3): the connection's backfill
    window, never past what the provider keeps."""
    days = settings.backfill_days
    if provider_cap_days is not None:
        days = min(days, provider_cap_days)
    return now - timedelta(days=days)


def next_sync_at(
    now: datetime,
    last: datetime | None,
    every_min: int,
    failures: int,
    jitter_s: float = 0,
    *,
    retry_after_s: float | None = None,
) -> datetime:
    """When the next sync is due. After a success, one interval after the last sync (or
    now); after `failures` failures in a row, an exponential backoff from now, capped at
    MAX_BACKOFF_MIN, plus jitter."""
    if failures <= 0:
        return (last or now) + timedelta(minutes=every_min)
    backoff = min(MAX_BACKOFF_MIN, every_min * 2 ** min(failures, 16))
    seconds = max(backoff * 60 + jitter_s, retry_after_s or 0)
    return now + timedelta(seconds=seconds)


def status_after(prev: ConnectionStatus, outcome: SyncOutcome) -> ConnectionStatus:
    """What a sync outcome makes of a connection's status (T-P3-02-08)."""
    return STATUS_TABLE[(prev, outcome)]


# --- Retention (P3-09, SAAS-2) ----------------------------------------------------------------

RETENTION_MIN_DAYS: Final = 7  # plan default
RETENTION_MAX_DAYS: Final = 36_500  # a hundred years: keeps the cutoff a valid datetime


class RetentionSetting(BaseModel):
    """The workspace's retention of ingested email, chat and notes (Settings > Retention,
    section `integrations.retention`). SAAS-2's default keeps content until its project
    is purged; `days` is opt-in and needs a number of days, 7 at least."""

    mode: Literal["keep_until_project_purged", "days"] = "keep_until_project_purged"
    days: int | None = Field(default=None, ge=RETENTION_MIN_DAYS, le=RETENTION_MAX_DAYS)

    @model_validator(mode="after")
    def _days_with_days_mode(self) -> "RetentionSetting":
        if self.mode == "days" and self.days is None:
            raise ValueError("the days mode needs a number of days")
        return self


@dataclass(frozen=True)
class IngestedLite:
    """What retention needs of one ingested record: its time (a message's send time, a
    note's meeting time, a thread's last message, else when it was fetched) and whether an
    open task links it."""

    at: datetime
    linked_to_open_task: bool = False


def purge_cutoff(now: datetime, s: RetentionSetting) -> datetime | None:
    """The instant before which ingested content goes; None keeps everything (the
    default, and a days mode without its number of days)."""
    if s.mode != "days" or s.days is None:
        return None
    return now - timedelta(days=s.days)


def purge_candidates(item: IngestedLite, cutoff: datetime | None, project_archived: bool) -> bool:
    """True if older than cutoff, not archived, not linked to an open task (plan default:
    keep while a task is open)."""
    if cutoff is None or project_archived or item.linked_to_open_task:
        return False
    return item.at < cutoff


# Granola (P3-04). Read suggestions from the summary, never from a transcript or
# a person's private annotations. Keep attribution and dates in the original text.
@dataclass(frozen=True)
class ActionItem:
    text: str
    owner: str | None
    due_hint: str | None


_ACTION_HEADING = re.compile(r"action items|next steps|to-?dos?|follow[- ]?ups?", re.I)
_BULLET = re.compile(r"^(\s*)(?:[-*+•]|\d+[.)])\s+(?:\[ \]\s*)?(.+)$")
_OWNER = re.compile(r"^(?:@([\w.-]+)|([\w.-]+):\s|\(([^)]+)\))")
_DUE = re.compile(r"\b(?:by|due)\s+[^;\n]+", re.I)


def extract_action_items(markdown: str) -> list[ActionItem]:
    active = False
    lines: list[str] = []
    parent: int | None = None
    skip_children = False
    for line in markdown.expandtabs(4).splitlines():
        heading = line.strip(" *#:\t")
        if _ACTION_HEADING.fullmatch(heading):
            active, parent = True, None
        elif line.lstrip().startswith(("#", "**")):
            active = False
        elif active and (match := _BULLET.match(line)):
            indent, text = len(match[1]), match[2].strip()
            if parent is not None and indent > parent:
                if not skip_children:
                    lines[-1] += "; " + text
            else:
                skip_children = text.lower().startswith("[x]")
                if not skip_children:
                    lines.append(text)
                parent = indent
    items = []
    for text in lines:
        owner, due = _OWNER.match(text), _DUE.search(text)
        name = next(filter(None, owner.groups())) if owner else None
        items.append(ActionItem(text, name, due[0] if due else None))
    return items


@dataclass(frozen=True)
class NoteTimes:
    start: datetime
    end: datetime
    attendees: tuple[str, ...]


@dataclass(frozen=True)
class EventLite:
    id: UUID
    external_id: str
    start: datetime
    end: datetime
    attendees: tuple[str, ...]


def link_note_to_event(
    note: NoteTimes, events: Iterable[EventLite], *, slack_min: int = 15, min_jaccard: float = 0.5
) -> UUID | None:
    """No attendees or indistinguishable meetings means no automatic link."""
    people = {p.strip().lower() for p in note.attendees if p.strip()}
    slack = timedelta(minutes=slack_min)
    matches: dict[UUID, tuple[float, timedelta]] = {}
    for event in events:
        if event.start >= note.end + slack or event.end <= note.start - slack:
            continue
        guests = {p.strip().lower() for p in event.attendees if p.strip()}
        if not (people & guests):
            continue
        score = len(people & guests) / len(people | guests)
        if score >= min_jaccard:
            matches[event.id] = (score, -abs(event.start - note.start))
    best = max(matches.values(), default=None)
    winners = [k for k, value in matches.items() if value == best]
    return winners[0] if len(winners) == 1 else None


def granola_window_start(
    now: datetime, plan: Literal["basic", "paid", "unknown"], backfill_days: int
) -> datetime:
    days = backfill_days if plan == "paid" else min(backfill_days, 30)
    return now - timedelta(days=days)


POST_MEETING_OFFSETS: Final = tuple(timedelta(minutes=i) for i in (5, 15, 45, 120))


def post_meeting_schedule(
    event_end: datetime, offsets: Iterable[timedelta] = POST_MEETING_OFFSETS
) -> list[datetime]:
    return [event_end + offset for offset in offsets]


def mail_subject(subject: str) -> str:
    """Keep the full subject on the message, normalizing just its thread title."""
    return re.sub(r"^(?:(?:re|fw|fwd):\s*)+", "", subject.strip(), flags=re.IGNORECASE)


def mail_labels(labels: list[str], sender: str | None, mailbox: str) -> list[str]:
    # Inbox Zero's compact read_thread result can omit folder metadata.
    if sender == mailbox.lower() and "sent" not in {label.lower() for label in labels}:
        return [*labels, "SENT"]
    return labels


def mail_search_start(start: datetime, newest: datetime) -> datetime:
    """Re-read recent mail for late indexing, bounded by the initial backfill."""
    return max(start, newest - timedelta(minutes=10))


# Communication triage (P3-06). Both bands come from the provider's effective
# threshold. A calibrated no band may be narrower than the symmetric default.
class TriageRoute(StrEnum):
    proposal_run = "proposal_run"
    context_only = "context_only"
    review_project = "review_project"
    review_actionable = "review_actionable"
    duplicate_item = "duplicate_item"
    skip = "skip"


@dataclass(frozen=True)
class ProjectMatch:
    choice: str
    confidence: float


@dataclass(frozen=True)
class TriageInputs:
    already_triaged_route: TriageRoute | None
    deleted: bool
    match: ProjectMatch | None
    match_threshold: float
    project_archived: bool
    project_paused: bool
    actionable: float | None
    actionable_threshold: float
    from_self_only: bool
    no_threshold: float | None = None


def route_item(i: TriageInputs) -> TriageRoute:  # noqa: PLR0911  # first applicable row wins
    if i.deleted:
        return TriageRoute.skip
    if i.already_triaged_route is not None:
        return TriageRoute.duplicate_item
    if i.match is None or i.match.choice == "unknown" or i.match.confidence < i.match_threshold:
        return TriageRoute.review_project
    if i.project_archived:
        return TriageRoute.skip
    if i.from_self_only:
        return TriageRoute.context_only
    if i.actionable is None:
        return TriageRoute.review_actionable
    if i.actionable >= i.actionable_threshold:
        return TriageRoute.review_actionable if i.project_paused else TriageRoute.proposal_run
    no = i.no_threshold if i.no_threshold is not None else 1 - i.actionable_threshold
    return TriageRoute.context_only if i.actionable <= no else TriageRoute.review_actionable


@dataclass(frozen=True)
class CanonicalItem:
    kind: str
    sender_email: str | None = None
    sender_name: str | None = None
    subject: str | None = None
    thread_subject: str | None = None
    participants: tuple[str, ...] = ()
    body: str = ""
    channel: str | None = None


@dataclass(frozen=True)
class ProjectLite:
    id: UUID
    name: str
    local_only: bool
    domains: tuple[str, ...] = ()
    people: tuple[str, ...] = ()
    client: str | None = None
    goal: str | None = None
    archived: bool = False
    chat_channels: tuple[str, ...] = ()

    def option(self) -> dict[str, Any]:
        data: dict[str, Any] = {"name": self.name[:120]}
        if self.client:
            data["client"] = self.client[:120]
        if self.goal:
            data["goal"] = self.goal[:200]
        if self.domains:
            data["domains"] = list(self.domains[:10])
        if self.people:
            data["people"] = list(self.people[:10])
        return data


def actionability_inputs(item: CanonicalItem) -> dict[str, Any]:
    result = {"kind": item.kind, "body_head": item.body[:2000]}
    if item.sender_email:
        result["sender_email"] = item.sender_email[:254]
    if item.subject:
        result["subject"] = item.subject[:300]
    return result


def match_inputs(item: CanonicalItem) -> dict[str, Any]:
    result = actionability_inputs(item)
    if item.sender_name:
        result["sender_name"] = item.sender_name[:200]
    if item.thread_subject:
        result["thread_subject"] = item.thread_subject[:300]
    result["participants"] = [p[:254] for p in item.participants[:20]]
    return result


def _linked(item: CanonicalItem, project: ProjectLite) -> bool:
    if item.channel:
        return item.channel in project.chat_channels
    for address in (item.sender_email or "", *item.participants):
        email = address.strip().casefold()
        if email and email in project.people:
            return True
        if "@" in email and email.rsplit("@", 1)[1] in project.domains:
            return True
    return False


def local_only_hint(item: CanonicalItem, projects: Iterable[ProjectLite]) -> UUID | None:
    """Inspect every address before capping the provider's participant list."""
    return next((p.id for p in projects if p.local_only and _linked(item, p)), None)


MAX_MATCH_OPTIONS: Final = 254


def match_options(
    item: CanonicalItem, projects: list[ProjectLite], *, local: bool
) -> list[ProjectLite]:
    """Keep even the names of private projects out of hosted Choice options."""
    if item.channel:
        linked = [p for p in projects if _linked(item, p)]
        # Conflicting links require human routing. Fall back to keyword
        # matching only for a channel with no link at all.
        if linked:
            projects = linked if len(linked) == 1 else []
    options = [p for p in projects if not p.archived and (local or not p.local_only)]
    if len(options) > MAX_MATCH_OPTIONS:  # the last Choice option is reserved for unknown
        return sorted(options, key=lambda p: not _linked(item, p))[:50]
    return options


def proposal_status(current: str, action: str, actor: str, *, duplicate: bool) -> str:
    """Only the person reviewing an open suggestion can turn it into a task."""
    if actor != "user" or current not in {"pending", "snoozed"}:
        return current
    return {
        "accept": "accepted",
        "edit": "accepted",
        "reject": "rejected_duplicate" if duplicate else "rejected",
        "snooze": "snoozed",
    }[action]
