"""integrations public functions and DTOs; the only file other modules may import.

The canonical integration model (P0-12): a connector is a small `Connector` protocol plus
a `register_connector` entry; `ingest_page` stores a page's raw payloads, maps them to
canonical records and upserts the records integrations owns (people, threads, messages,
notes, artifacts). Events belong to calendar and documents to knowledge: their modules
upsert them with the same helper (`tumnis.core.canonical.upsert_records`) and call
`store_raw_payloads` here for the payloads. `link_context` ties a task, project or
proposal to a record, inheriting its taint.

Every function takes the workspace context and runs in its own transaction, or in the
caller's `session` (already in that workspace) when one is passed, so a sync step can
write records, cursor and events in one transaction (P3-02).
"""

import asyncio
import base64
import contextlib
import hashlib
import json
import secrets
import weakref
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import partial
from typing import Annotated, Any, Final, Literal, Protocol
from urllib.parse import urlencode
from uuid import UUID, uuid5

from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken
from pydantic import (
    AnyUrl,
    AwareDatetime,
    BaseModel,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)
from sqlalchemy import (
    ColumnElement,
    Select,
    Table,
    and_,
    case,
    delete,
    func,
    or_,
    select,
    text,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import ScalarResult
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from tumnis.core import audit, deadletter
from tumnis.core.adapters.registry import Health, current_mode, register_adapter, resolve
from tumnis.core.canonical import (
    CANONICAL_KEY,
    CanonicalRecord,
    UpsertStats,
    content_hash,
    soft_delete_records,
    upsert_records,
)
from tumnis.core.clock import Clock, SystemClock
from tumnis.core.errors import ProblemError
from tumnis.core.ids import uuid7
from tumnis.core.live import mark_changed
from tumnis.core.metrics import CONNECTOR_ITEMS, CONNECTOR_SYNC_AGE
from tumnis.core.outbox import emit
from tumnis.core.pagination import Page, SortKey, paginate
from tumnis.core.ratelimit import SlidingWindows
from tumnis.core.schemas import versioned
from tumnis.core.settings_store import (
    SettingSection,
    get_setting,
    open_for_workspace,
    register_section,
    seal_for_workspace,
)
from tumnis.core.tenancy import WorkspaceContext, session_for, tenant_session
from tumnis.core.types import ActorRef
from tumnis.core.versioning import NotFound, StaleVersion, Version, update_versioned
from tumnis.modules.integrations import mailbox, retention, rules, triage
from tumnis.modules.integrations.models import (
    Artifact,
    Connection,
    ContextItem,
    Message,
    MessageRead,
    Note,
    OAuthPending,
    Person,
    Proposal,
    Purge,
    RawPayload,
    SyncState,
    Thread,
    TriageItem,
)
from tumnis.modules.integrations.oauth_port import (
    OAuthPort,
    OAuthRefused,
    OAuthServer,
    require_https,
)
from tumnis.modules.integrations.payloads import (
    ArtifactUpdatedV1,
    ConnectionAuthRequiredV1,
    ItemsIngestedV1,
    MessageReadChangedV1,
    ProposalPostedV1,
    PurgeRequestedV1,
)
from tumnis.modules.projects import api as projects
from tumnis.seed import LinkSeed, register_seed_writer

ConnectorKind = Literal["email", "notes", "chat", "calendar", "code", "deploy", "knowledge"]
Capability = Literal["poll", "webhook", "read", "write"]
OwnerType = Literal["task", "project", "proposal"]
TargetType = Literal["message", "thread", "note", "person", "artifact", "event", "document", "url"]


# --- Raw items and pages -------------------------------------------------------------------


class RawItem(BaseModel):
    """One provider object as fetched: kept in `raw_payloads` for re-normalizing."""

    external_id: str
    record_type: str
    payload: dict[str, Any]
    fetched_at: AwareDatetime


class SyncPage(BaseModel):
    items: list[RawItem]
    deleted: list[str] = Field(default_factory=list)  # external ids the provider reports as gone
    next_cursor: dict[str, Any] | None
    has_more: bool


class DiscordPage(SyncPage):
    """Worker-only page. Channel metadata is separate from ingested messages."""

    selection: rules.ConnectionSettings = Field(exclude=True)
    conversations: list[dict[str, str]] | None = None


# --- Canonical records owned by integrations ------------------------------------------------


@versioned("entities", "person", 1)
class PersonRecord(CanonicalRecord):
    """A person, upserted on workspace + primary email (lower-cased by the connector)."""

    schema_version: Literal[1] = 1
    record_type: Literal["person"] = "person"
    display_name: str | None = None
    primary_email: str
    emails: list[str] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)


@versioned("entities", "thread", 1)
class ThreadRecord(CanonicalRecord):
    schema_version: Literal[1] = 1
    record_type: Literal["thread"] = "thread"
    subject: str | None = None
    participants: list[str] = Field(default_factory=list)
    last_message_at: AwareDatetime | None = None


@versioned("entities", "message", 1)
class MessageRecord(CanonicalRecord):
    """An email or chat message. `body_html_sanitized` is filled by the connector's `map`
    through `tumnis.core.sanitize.sanitize_html` (pure)."""

    schema_version: Literal[1] = 1
    record_type: Literal["message"] = "message"
    thread_external_id: str | None = None
    sent_at: AwareDatetime | None = None
    from_addr: str | None = None
    to_addrs: list[str] = Field(default_factory=list)
    subject: str | None = None
    body_text: str | None = None
    body_html_sanitized: str | None = None
    labels: list[str] = Field(default_factory=list)


@versioned("entities", "note", 1)
class NoteRecord(CanonicalRecord):
    """Meeting notes (Granola) with their action items."""

    schema_version: Literal[1] = 1
    record_type: Literal["note"] = "note"
    title: str | None = None
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    attendees: list[str] = Field(default_factory=list)
    body_text: str | None = None
    action_items: list[str] = Field(default_factory=list)
    event_external_id: str | None = None


@versioned("entities", "artifact", 1)
class ArtifactRecord(CanonicalRecord):
    """A pull request, deployment or similar object with a state (GitHub, Coolify)."""

    schema_version: Literal[1] = 1
    record_type: Literal["artifact"] = "artifact"
    kind: str
    url: str | None = None
    state: str | None = None
    checks: dict[str, Any] = Field(default_factory=dict)


# --- Connectors -------------------------------------------------------------------------------


class Connector(Protocol):
    kind: ConnectorKind
    provider: str
    capabilities: frozenset[Capability]

    async def sync(self, cursor: dict[str, Any] | None) -> SyncPage: ...

    def map(self, raw: RawItem) -> list[CanonicalRecord]: ...  # pure

    async def health(self) -> Health: ...


ConnectorFactory = Callable[..., Connector]


@dataclass(frozen=True)
class ConnectorSpec:
    provider: str
    kind: ConnectorKind
    adapter_name: str


_CONNECTORS: dict[str, ConnectorSpec] = {}


class ConnectorWithoutFake(ValueError):  # noqa: N818  # reads as the condition it reports
    """A connector registered without a fake: fake mode (REL-7) would have nothing to run."""


def connector_adapter_name(provider: str) -> str:
    return f"integrations.connector.{provider}"


def register_connector(
    provider: str,
    kind: ConnectorKind,
    *,
    real: ConnectorFactory,
    fake: ConnectorFactory | None = None,
) -> None:
    """Registers in the adapter registry as 'integrations.connector.<provider>' (so fake
    mode and the fake/contract meta-tests apply) and in the connector index."""
    if fake is None:
        raise ConnectorWithoutFake(
            f"connector {provider!r} needs a fake (TUMNIS_ADAPTERS=fake runs it in previews)"
        )
    name = connector_adapter_name(provider)
    register_adapter(name, port=Connector, real=real, fake=fake)
    _CONNECTORS[provider] = ConnectorSpec(provider=provider, kind=kind, adapter_name=name)


def connectors() -> Mapping[str, ConnectorSpec]:
    """The connector index: provider -> spec."""
    return dict(_CONNECTORS)


def connector_for(provider: str, **deps: Any) -> Connector:
    """The registered connector for `provider` in the mode `TUMNIS_ADAPTERS` selects."""
    connector: Connector = resolve(_CONNECTORS[provider].adapter_name, current_mode(), **deps)
    return connector


# --- Ingest -----------------------------------------------------------------------------------


class RecordTypeNotOwned(Exception):  # noqa: N818  # the plan's name
    """A record of a type another module owns reached integrations' ingest."""

    def __init__(self, record_type: str, owner: str) -> None:
        super().__init__(
            f"{record_type!r} records belong to the {owner} module; upsert them through {owner}.api"
        )
        self.record_type = record_type
        self.owner = owner


class IngestResult(BaseModel):
    raw_stored: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    deleted: int = 0
    changed_ids: list[UUID] = Field(default_factory=list)


RawKey = tuple[str, str]  # (record_type, external_id)

_connections: Table = Connection.__table__  # type: ignore[assignment]
_raw: Table = RawPayload.__table__  # type: ignore[assignment]
_context: Table = ContextItem.__table__  # type: ignore[assignment]
_RAW_KEY = (_raw.c.connection_id, _raw.c.record_type, _raw.c.external_id)
_TABLES: dict[str, Table] = {
    "person": Person.__table__,  # type: ignore[dict-item]
    "thread": Thread.__table__,  # type: ignore[dict-item]
    "message": Message.__table__,  # type: ignore[dict-item]
    "note": Note.__table__,  # type: ignore[dict-item]
    "artifact": Artifact.__table__,  # type: ignore[dict-item]
}


class ClientMessage(BaseModel):
    """An inbound preview for the signed-in owner. No HTML or attachment data."""

    id: UUID
    contact: str
    from_addr: str
    subject: str | None
    preview: str | None
    received_at: datetime
    provider_url: str | None
    task_id: UUID | None = None
    project_id: UUID | None = None
    project_name: str | None = None
    is_read: bool = False


class UnreadCount(BaseModel):
    count: int


class MessageBody(BaseModel):
    body_text: str | None


class ReadState(BaseModel):
    is_read: bool


_reads: Table = MessageRead.__table__  # type: ignore[assignment]


def _read_by_me(message_id: UUID | ColumnElement[Any]) -> ColumnElement[bool]:
    return and_(_reads.c.message_id == message_id, _reads.c.created_by == func.app.current_actor())


async def _client_owners(
    s: AsyncSession,
) -> tuple[dict[str, UUID | None], dict[str, UUID | None]]:
    people = await projects.links_of_kind(s, "person")
    domains = await projects.links_of_kind(s, "domain")
    addresses = rules.client_owners((p.project_id, p.value) for p in people)
    companies = rules.client_owners((d.project_id, d.value) for d in domains)
    return addresses, companies


async def _message_query(
    s: AsyncSession, project_id: UUID | None = None
) -> tuple[Select[Any], dict[str, UUID | None]]:
    """One eligibility check for the badge, both lists, opening and changing read state."""
    addresses, companies = await _client_owners(s)
    channels = rules.client_owners(
        (link.project_id, f"discord:{link.value}")
        for link in await projects.links_of_kind(s, "chat_channel")
    )

    def included(owners: dict[str, UUID | None]) -> list[str]:
        return [key for key, owner in owners.items() if project_id is None or owner == project_id]

    m = _TABLES["message"].c
    sender = func.lower(func.btrim(m.from_addr))
    domain = func.split_part(sender, "@", 2)
    exact = sender.in_(included(addresses))
    # A specific address always wins, even if that address is shared by projects.
    by_domain = and_(sender.not_in(list(addresses)), domain.in_(included(companies)))
    # The Discord mapper reserves the first label for the channel (a thread's
    # parent for replies). A mail label or an email-like nickname cannot match it.
    discord = _connections.c.provider == "discord"
    channel = m.labels[1]
    chat_match = and_(discord, _connections.c.kind == "chat", channel.in_(included(channels)))
    mail_match = and_(
        ~discord,
        sender.op("~")(r"^[^@[:space:]]+@[^@[:space:]]+$"),
        or_(exact, by_domain),
    )
    label = func.unnest(m.labels).column_valued("label")
    excluded = select(1).where(func.lower(label).in_(rules.NON_INCOMING)).exists()
    query = (
        select(m.id, case((discord, channel), (exact, sender), else_=domain).label("contact"))
        .select_from(_TABLES["message"])
        .join(_connections, m.connection_id == _connections.c.id)
        .where(
            m.deleted_at.is_(None),
            _connections.c.deleted_at.is_(None),
            _connections.c.kind.in_(("email", "chat")),
            or_(chat_match, mail_match),
            ~excluded,
        )
    )
    return query, companies | addresses | channels


def _has_read() -> ColumnElement[bool]:
    return select(1).where(_read_by_me(_TABLES["message"].c.id)).exists()


async def unread_count(s: AsyncSession) -> UnreadCount:
    query, _ = await _message_query(s)
    count = await s.scalar(query.with_only_columns(func.count()).where(~_has_read()))
    return UnreadCount(count=count or 0)


async def get_message(s: AsyncSession, message_id: UUID) -> MessageBody:
    query, _ = await _message_query(s)
    m = _TABLES["message"].c
    row = (await s.execute(query.add_columns(m.body_text).where(m.id == message_id))).one_or_none()
    if row is None:
        raise NotFound("messages", message_id)
    return MessageBody(body_text=row.body_text)


async def set_message_read(
    s: AsyncSession, message_id: UUID, state: ReadState, *, now: datetime
) -> ReadState:
    query, _ = await _message_query(s)
    if not await s.scalar(query.where(_TABLES["message"].c.id == message_id)):
        raise NotFound("messages", message_id)
    if state.is_read:
        changed = await s.scalar(
            pg_insert(_reads)
            .values(message_id=message_id)
            .on_conflict_do_nothing()
            .returning(_reads.c.id)
        )
    else:
        changed = await s.scalar(
            delete(_reads).where(_read_by_me(message_id)).returning(_reads.c.id)
        )
    if changed is not None:
        await emit(s, MessageReadChangedV1(message_id=message_id), occurred_at=now)
        mark_changed(s, "message", message_id)
    return state


async def client_messages(
    s: AsyncSession,
    project_id: UUID | None,
    *,
    cursor: str | None,
    limit: int,
    message_id: UUID | None = None,
    unread_only: bool = False,
) -> Page[ClientMessage]:
    query, owners = await _message_query(s, project_id)
    m = _TABLES["message"].c
    received = func.coalesce(m.sent_at, m.fetched_at)
    query = query.add_columns(
        m.from_addr,
        m.subject,
        m.provider_url,
        received.label("received_at"),
        func.left(m.body_text, 280).label("preview"),
        _has_read().label("is_read"),
    )
    if unread_only:
        query = query.where(~_has_read())
    if message_id is not None:
        query = query.where(m.id == message_id)
    page = await paginate(
        s,
        query,
        keys=[SortKey(received)],
        id_col=m.id,
        cursor=cursor,
        limit=limit,
        model=ClientMessage,
        descending=True,
    )
    for message in page.items:
        message.project_id = owners[message.contact]
    if project_id is None:
        names = await projects.project_names(s, (m.project_id for m in page.items if m.project_id))
        for message in page.items:
            if message.project_id:
                message.project_name = names.get(message.project_id)
    return page


async def recent_client_threads(s: AsyncSession, project_id: UUID) -> list[ClientMessage]:
    """Five latest distinct conversations. The same sender rules as the project Inbox
    exclude ambiguous mail. A message without a parent thread stands alone."""
    query, _ = await _message_query(s, project_id)
    m, t = _TABLES["message"].c, _TABLES["thread"].c
    received = func.coalesce(m.sent_at, m.fetched_at)
    newest = func.row_number().over(
        partition_by=func.coalesce(m.thread_id, m.id), order_by=(received.desc(), m.id.desc())
    )
    candidates = (
        query.add_columns(
            m.from_addr,
            m.subject,
            m.provider_url,
            received.label("received_at"),
            func.left(m.body_text, 280).label("preview"),
            _has_read().label("is_read"),
            newest.label("position"),
        )
        .where(
            _connections.c.status.in_(("ok", "syncing")),
            or_(m.thread_id.is_(None), m.thread_id.in_(select(t.id).where(t.deleted_at.is_(None)))),
        )
        .subquery()
    )
    rows = await s.execute(
        select(candidates)
        .where(candidates.c.position == 1)
        .order_by(candidates.c.received_at.desc(), candidates.c.id.desc())
        .limit(5)
    )
    return [ClientMessage.model_validate(row) for row in rows.mappings()]


async def event_projects(s: AsyncSession, event_ids: Sequence[UUID]) -> dict[UUID, set[UUID]]:
    """Explicit project links made by a signed-in person, scoped to an occurrence."""
    c = _context.c
    rows = await s.execute(
        select(c.target_id, c.owner_id).where(
            c.target_type == "event",
            c.target_id.in_(event_ids),
            c.owner_type == "project",
            c.deleted_at.is_(None),
            c.target_purged_at.is_(None),
            c.added_by.startswith("user:"),
            c.added_by == c.created_by,
        )
    )
    result: dict[UUID, set[UUID]] = {}
    for row in rows:
        result.setdefault(row.target_id, set()).add(row.owner_id)
    return result


async def calendar_available(s: AsyncSession, connection_id: UUID) -> bool:
    c = _connections.c
    return (
        await s.scalar(
            select(c.id).where(
                c.id == connection_id,
                c.kind == "calendar",
                c.deleted_at.is_(None),
                c.status.in_(("ok", "syncing")),
            )
        )
        is not None
    )


class MeetingPreview(BaseModel):
    id: UUID
    title: str | None
    occurred_at: datetime
    provider: str
    action_count: int
    project_id: UUID | None = None
    project_name: str | None = None
    # Used to suggest a project. The list response never includes the attendee list.
    attendees: list[str] = Field(exclude=True)


class MeetingAction(BaseModel):
    id: UUID
    title: str
    task_id: UUID | None = None


class MeetingFollowUp(BaseModel):
    project_id: UUID
    contacts: list[str]
    actions: list[MeetingAction]


class MeetingDetails(BaseModel):
    attendees: list[str]
    action_items: list[str]
    body_text: str | None
    provider_url: str | None
    follow_up: MeetingFollowUp | None = None


MeetingTasks = Callable[[AsyncSession, UUID, Sequence[UUID]], Awaitable[dict[UUID, UUID]]]
_meeting_tasks: list[MeetingTasks] = []


def register_meeting_tasks(lookup: MeetingTasks) -> None:
    """Let tasks resolve the live links for an entire meeting in one query."""
    _meeting_tasks[:] = [lookup]


def _live_notes() -> Select[Any]:
    n = _TABLES["note"].c
    return (
        select(n.id)
        .join(_connections, n.connection_id == _connections.c.id)
        .where(n.deleted_at.is_(None), _connections.c.deleted_at.is_(None))
    )


async def list_meeting_notes(
    s: AsyncSession, *, cursor: str | None, limit: int
) -> Page[MeetingPreview]:
    """Page through saved canonical notes without asking a provider for more data."""
    n = _TABLES["note"].c
    occurred = func.coalesce(n.start_at, n.fetched_at)
    page = await paginate(
        s,
        _live_notes().add_columns(
            n.title,
            n.attendees,
            _connections.c.provider,
            occurred.label("occurred_at"),
            func.jsonb_array_length(n.action_items).label("action_count"),
        ),
        keys=[SortKey(occurred)],
        id_col=n.id,
        cursor=cursor,
        limit=limit,
        model=MeetingPreview,
        descending=True,
    )
    if not page.items:
        return page
    addresses, domains = await _client_owners(s)
    for note in page.items:
        note.project_id = rules.meeting_project(note.attendees, addresses, domains)
    names = await projects.project_names(
        s, (note.project_id for note in page.items if note.project_id)
    )
    for note in page.items:
        if note.project_id:
            note.project_name = names.get(note.project_id)
    return page


async def get_meeting_note(s: AsyncSession, note_id: UUID, *, lock: bool = False) -> MeetingDetails:
    n = _TABLES["note"].c
    query = _live_notes().add_columns(n.attendees, n.body_text, n.action_items, n.provider_url)
    if lock:
        # Serialize competing confirmations before looking up the existing task links.
        query = query.with_for_update(of=_TABLES["note"])
    row = (await s.execute(query.where(n.id == note_id))).mappings().one_or_none()
    if row is None:
        raise NotFound("notes", note_id)
    details = MeetingDetails.model_validate(row)
    actions = rules.meeting_actions(note_id, details.action_items)
    if actions and _meeting_tasks:
        project_id, contacts = rules.meeting_clients(details.attendees, *await _client_owners(s))
        if project_id is not None:
            links = await _meeting_tasks[0](s, project_id, list(actions))
            details.follow_up = MeetingFollowUp(
                project_id=project_id,
                contacts=contacts,
                actions=[
                    MeetingAction(id=key, title=title, task_id=links.get(key))
                    for key, title in actions.items()
                ],
            )
    return details


async def message_task_owners(
    s: AsyncSession, message_ids: Sequence[UUID]
) -> list[tuple[UUID, UUID]]:
    """Fetch the task owners of one page of messages together, newest first."""
    c = _context.c
    rows = await s.execute(
        select(c.target_id, c.owner_id)
        .where(
            c.target_type == "message",
            c.owner_type == "task",
            c.target_id.in_(message_ids),
            c.deleted_at.is_(None),
            c.target_purged_at.is_(None),
        )
        .order_by(c.id.desc())
    )
    return [(row.target_id, row.owner_id) for row in rows]


async def connection_source(session: AsyncSession, connection_id: UUID) -> str:
    """The `source` value records from this connection carry ("email:inbox_zero");
    NotFound when the connection is not in the workspace."""
    row = (
        await session.execute(
            select(_connections.c.kind, _connections.c.provider).where(
                _connections.c.id == connection_id, _connections.c.deleted_at.is_(None)
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFound("connections", connection_id)
    return f"{row.kind}:{row.provider}"


async def connection_accounts(
    session: AsyncSession, connection_ids: Collection[UUID]
) -> dict[UUID, str]:
    """The account (an address, "seed" for seed data) of each connection, in one query
    whatever the number of ids (P1-10: the day calendar names each event's account)."""
    rows = await session.execute(
        select(_connections.c.id, _connections.c.account).where(
            _connections.c.id.in_(list(connection_ids))
        )
    )
    return {row.id: row.account for row in rows}


async def seed_connection(
    session: AsyncSession, kind: ConnectorKind, provider: str, account: str
) -> UUID:
    """The connection seed records hang off (P0-02's seed sets load events through it):
    one per (workspace, provider, account), created on first use with status `ok`. A dev
    and test tool, not a connector; it holds no credentials."""
    await session.execute(
        pg_insert(_connections)
        .values(kind=kind, provider=provider, account=account, status="ok")
        .on_conflict_do_nothing(index_elements=["workspace_id", "provider", "account"])
    )
    connection_id: UUID = (
        await session.execute(
            select(_connections.c.id).where(
                _connections.c.provider == provider, _connections.c.account == account
            )
        )
    ).scalar_one()
    return connection_id


async def store_raw_payloads(
    ctx: WorkspaceContext,
    connection_id: UUID,
    items: Sequence[RawItem],
    *,
    session: AsyncSession | None = None,
) -> dict[RawKey, UUID]:
    """Keeps each item's provider JSON in `raw_payloads` (LZ4-compressed), one row per
    (connection, record type, external id) holding the latest fetch. Returns the row ids.
    A payload that did not change is not rewritten."""
    latest = {(item.record_type, item.external_id): item for item in items}  # last one wins
    if not latest:
        return {}
    async with session_for(ctx, session) as s:
        await connection_source(s, connection_id)
        insert = pg_insert(_raw).values(
            [
                {
                    "connection_id": connection_id,
                    "record_type": item.record_type,
                    "external_id": item.external_id,
                    "payload": item.payload,
                    "fetched_at": item.fetched_at,
                }
                for item in latest.values()
            ]
        )
        upsert = insert.on_conflict_do_update(
            index_elements=[_raw.c.workspace_id, *_RAW_KEY],
            set_={
                "payload": insert.excluded.payload,
                "fetched_at": insert.excluded.fetched_at,
                "deleted_at": None,
            },
            where=or_(
                _raw.c.payload.is_distinct_from(insert.excluded.payload),
                _raw.c.deleted_at.is_not(None),
            ),
        ).returning(_raw.c.record_type, _raw.c.external_id, _raw.c.id)
        ids = {(t, e): row_id for t, e, row_id in (await s.execute(upsert)).all()}
        unchanged = [key for key in latest if key not in ids]
        if unchanged:
            existing = select(_raw.c.record_type, _raw.c.external_id, _raw.c.id).where(
                _raw.c.connection_id == connection_id,
                tuple_(_raw.c.record_type, _raw.c.external_id).in_(unchanged),
            )
            ids |= {(t, e): row_id for t, e, row_id in (await s.execute(existing)).all()}
    return ids


# Upserted in this order, so a message can point at a thread from the same page.
_OWN_ORDER: tuple[str, ...] = ("person", "thread", "message", "note", "artifact")
_PEOPLE_KEY: tuple[str, ...] = ("workspace_id", "primary_email")


# Calendar already depends on integrations. It supplies this projection at wiring
# time, just as tasks supplies the lookup for meeting actions.
EventLite = rules.EventLite
CalendarReader = Callable[
    [AsyncSession, datetime, datetime, UUID | None], Awaitable[list[EventLite]]
]
_calendar_readers: list[CalendarReader] = []


def register_calendar_events(reader: CalendarReader) -> None:
    _calendar_readers[:] = [reader]


async def _note_links(s: AsyncSession, records: Sequence[CanonicalRecord]) -> dict[str, UUID]:
    notes = [rec for rec in records if isinstance(rec, NoteRecord) and rec.start_at]
    starts = [note.start_at for note in notes if note.start_at]
    if not starts or not _calendar_readers:
        return {}
    margin = timedelta(minutes=15)
    events = await _calendar_readers[0](
        s,
        min(starts) - margin,
        max([*starts, *(n.end_at for n in notes if n.end_at)]) + margin,
        None,
    )
    result = {}
    for n in notes:
        if n.start_at is None:
            continue
        exact = [e for e in events if n.event_external_id and e.external_id == n.event_external_id]
        if n.event_external_id:
            chosen = exact[0].id if len(exact) == 1 else None
        else:
            times = rules.NoteTimes(n.start_at, n.end_at or n.start_at, tuple(n.attendees))
            chosen = rules.link_note_to_event(times, events)
        if chosen:
            result[n.external_id] = chosen
    return result


async def _granola_accounts(s: AsyncSession) -> list[UUID]:
    c = _connections.c
    return list(
        await s.scalars(
            select(c.id).where(
                c.provider == "granola",
                c.deleted_at.is_(None),
                c.consent_ack_at.is_not(None),
                c.consent_version == GRANOLA_NOTICE_VERSION,
                c.test_pending.is_not(True),
                c.status == "ok",
            )
        )
    )


async def granola_candidates(
    ctx: WorkspaceContext, calendar: UUID, start: datetime, end: datetime
) -> list[EventLite]:
    async with tenant_session(ctx) as s:
        if not _calendar_readers or not await _granola_accounts(s):
            return []
        own = (await connection_accounts(s, [calendar])).get(calendar, "").lower()
        return [
            e
            for e in await _calendar_readers[0](s, start, end, calendar)
            if any(a.strip().lower() not in {"", own} for a in e.attendees)
        ]


async def missing_meeting_notes(ctx: WorkspaceContext, event_id: UUID, end: datetime) -> list[str]:
    """An event may have been cancelled or moved while the worker was asleep."""
    async with tenant_session(ctx) as s:
        if not _calendar_readers:
            return []
        events = await _calendar_readers[0](s, end - timedelta(minutes=1), end, None)
        if not any(e.id == event_id and e.end == end for e in events):
            return []
        n = _TABLES["note"].c
        present: set[UUID] = set(
            await s.scalars(
                select(n.connection_id).where(n.event_id == event_id, n.deleted_at.is_(None))
            )
        )
        return [str(c) for c in await _granola_accounts(s) if c not in present]


def _columns(
    rec: CanonicalRecord, thread_ids: Mapping[str, UUID], note_links: Mapping[str, UUID]
) -> dict[str, Any]:
    """The table-specific columns of an integrations-owned record."""
    match rec:
        case PersonRecord():
            return {
                "display_name": rec.display_name,
                "primary_email": rec.primary_email,
                "emails": rec.emails,
                "domains": rec.domains,
            }
        case ThreadRecord():
            return {
                "subject": rec.subject,
                "participants": rec.participants,
                "last_message_at": rec.last_message_at,
            }
        case MessageRecord():
            return {
                "thread_id": thread_ids.get(rec.thread_external_id or ""),
                "sent_at": rec.sent_at,
                "from_addr": rec.from_addr,
                "to_addrs": rec.to_addrs,
                "subject": rec.subject,
                "body_text": rec.body_text,
                "body_html_sanitized": rec.body_html_sanitized,
                "labels": rec.labels,
            }
        case NoteRecord():
            return {
                "title": rec.title,
                "start_at": rec.start_at,
                "end_at": rec.end_at,
                "attendees": rec.attendees,
                "body_text": rec.body_text,
                "action_items": rec.action_items,
                "event_external_id": rec.event_external_id,
                "event_id": note_links.get(rec.external_id),
            }
        case ArtifactRecord():
            return {"kind": rec.kind, "url": rec.url, "state": rec.state, "checks": rec.checks}
    raise TypeError(f"{type(rec).__qualname__} is not the model for {rec.record_type!r} records")


async def _thread_ids(
    s: AsyncSession, connection_id: UUID, records: Sequence[CanonicalRecord]
) -> dict[str, UUID]:
    wanted = {
        rec.thread_external_id
        for rec in records
        if isinstance(rec, MessageRecord) and rec.thread_external_id
    }
    if not wanted:
        return {}
    threads = _TABLES["thread"]
    rows = await s.execute(
        select(threads.c.external_id, threads.c.id).where(
            threads.c.connection_id == connection_id, threads.c.external_id.in_(sorted(wanted))
        )
    )
    return dict(rows.all())


def _refresh_communication(s: AsyncSession, record_type: str, connection_id: UUID) -> None:
    if record_type == "message":
        mark_changed(s, "message", connection_id)
    elif record_type == "note":
        mark_changed(s, "meeting_note", connection_id)


async def _empty_discord_threads(
    s: AsyncSession, connection_id: UUID, deleted: list[str]
) -> list[str]:
    """A thread can share its ID with its root. Keep it while any reply survives."""
    t, m = _TABLES["thread"].c, _TABLES["message"].c
    affected = select(m.thread_id).where(
        m.connection_id == connection_id, m.external_id.in_(deleted)
    )
    surviving = select(m.id).where(
        m.connection_id == connection_id,
        m.thread_id == t.id,
        m.deleted_at.is_(None),
        m.external_id.not_in(deleted),
    )
    return list(
        await s.scalars(
            select(t.external_id).where(
                t.connection_id == connection_id, t.id.in_(affected), ~surviving.exists()
            )
        )
    )


async def _deleted_ids(
    s: AsyncSession, cid: UUID, provider: str, kind: str, targets: list[str]
) -> list[str]:
    if not targets:
        return []
    if provider == "discord":
        if kind == "thread":
            return await _empty_discord_threads(s, cid, targets)
        return targets if kind == "message" else []
    if provider != "inbox_zero" or kind == "thread":
        return targets
    if kind != "message":
        return []
    # Inbox Zero tombstones threads. Message IDs can match thread IDs,
    # so only remove messages that belong to the deleted threads.
    t, m = _TABLES["thread"].c, _TABLES["message"].c
    threads = select(t.id).where(t.connection_id == cid, t.external_id.in_(targets))
    return list(
        await s.scalars(
            select(m.external_id).where(m.connection_id == cid, m.thread_id.in_(threads))
        )
    )


async def ingest_page(
    ctx: WorkspaceContext,
    connection_id: UUID,
    connector: Connector,
    page: SyncPage,
    *,
    session: AsyncSession | None = None,
) -> IngestResult:
    """Stores raw payloads, maps, upserts integrations-owned records, soft-deletes
    page.deleted. Records owned by another module (event, document) raise
    RecordTypeNotOwned before anything is written: calendar and knowledge connectors call
    their own module's upsert with the same helper."""
    by_type: dict[str, list[tuple[CanonicalRecord, RawKey]]] = {}
    for item in page.items:
        for rec in connector.map(item):
            owner = rules.record_owner(rec.record_type)
            if owner != "integrations":
                raise RecordTypeNotOwned(rec.record_type, owner)
            by_type.setdefault(rec.record_type, []).append(
                (rec, (item.record_type, item.external_id))
            )

    async with session_for(ctx, session) as s:
        source = await connection_source(s, connection_id)
        raw_ids = await store_raw_payloads(ctx, connection_id, page.items, session=s)
        stats = UpsertStats()
        for record_type in _OWN_ORDER:
            pairs = by_type.get(record_type, [])
            if not pairs:
                continue
            records = [rec for rec, _ in pairs]
            thread_ids = await _thread_ids(s, connection_id, records)
            links = (
                await _note_links(s, records)
                if record_type == "note" and connector.provider == "granola"
                else {}
            )
            changes = await upsert_records(
                s,
                _TABLES[record_type],
                connection_id,
                records,
                {rec.external_id: raw_ids[key] for rec, key in pairs},
                partial(_columns, thread_ids=thread_ids, note_links=links),
                source=source,
                conflict=_PEOPLE_KEY if record_type == "person" else CANONICAL_KEY,
            )
            stats += changes
            if changes.changed_ids:
                _refresh_communication(s, record_type, connection_id)
        deleted = 0
        for record_type in _OWN_ORDER:
            targets = await _deleted_ids(
                s, connection_id, connector.provider, record_type, page.deleted
            )
            if not targets:
                continue
            removed = await soft_delete_records(s, _TABLES[record_type], connection_id, targets)
            deleted += removed
            if removed:
                _refresh_communication(s, record_type, connection_id)
    return IngestResult(
        raw_stored=len(raw_ids),
        inserted=stats.inserted,
        updated=stats.updated,
        unchanged=stats.unchanged,
        deleted=deleted,
        changed_ids=list(stats.changed_ids),
    )


# --- Context items ----------------------------------------------------------------------------


class ContextItemOut(BaseModel):
    id: UUID
    owner_type: OwnerType
    owner_id: UUID
    target_type: TargetType
    target_id: UUID | None
    target_url: str | None
    tainted: bool
    added_by: str
    created_at: datetime
    version: int
    # P3-09: what it points at was purged (retention or a purge); the item itself stays.
    target_purged_at: datetime | None = None
    purged: bool = False

    @model_validator(mode="after")
    def _purged_from_target(self) -> "ContextItemOut":
        self.purged = self.target_purged_at is not None
        return self


TaintLookup = Callable[[AsyncSession, UUID], Awaitable[bool | None]]
_TAINT_LOOKUPS: dict[str, TaintLookup] = {}


def register_target_taint(target_type: TargetType, lookup: TaintLookup) -> None:
    """A module that owns a target type (calendar: event, knowledge: document) tells
    `link_context` how to read a target's taint; None means no such row."""
    _TAINT_LOOKUPS[target_type] = lookup


OwnerTaint = Callable[[AsyncSession, UUID], Awaitable[None]]
_OWNER_TAINT: dict[str, OwnerTaint] = {}


def register_owner_taint(owner_type: OwnerType, raise_taint: OwnerTaint) -> None:
    """A module that owns an owner type (tasks: task) tells `link_context` how to raise an
    owner's taint when a tainted item is attached to it (P2-08, SAF-1: linking only adds
    taint, never clears it). It runs in `link_context`'s transaction."""
    _OWNER_TAINT[owner_type] = raise_taint


OwnerProject = Callable[[AsyncSession, UUID], Awaitable[UUID | None]]
_OWNER_PROJECT: dict[str, OwnerProject] = {}


def register_owner_project(owner_type: OwnerType, lookup: OwnerProject) -> None:
    """A module that owns an owner type tells integrations which project an owner belongs
    to (None when the owner is missing or has no project, such as an Inbox task)."""
    _OWNER_PROJECT[owner_type] = lookup


async def _owner_project(s: AsyncSession, owner_type: str, owner_id: UUID) -> UUID | None:
    if owner_type == "project":
        return owner_id
    lookup = _OWNER_PROJECT.get(owner_type)
    if lookup is None:
        return None
    return await lookup(s, owner_id)


async def context_item_project(s: AsyncSession, item: ContextItemOut) -> UUID | None:
    """The project a context item belongs to, or None when unresolvable or not in a project."""
    return await _owner_project(s, item.owner_type, item.owner_id)


async def link_context(
    ctx: WorkspaceContext,
    *,
    owner_type: OwnerType,
    owner_id: UUID,
    target_type: TargetType,
    target_id: UUID | None = None,
    target_url: str | None = None,
    added_by: str,
    session: AsyncSession | None = None,
) -> ContextItemOut:
    """Idempotent on (owner, target). tainted = target.tainted (rules.propagate_taint); a
    tainted item raises its owner's taint through the owner module's
    `register_owner_taint` hook (P2-08).
    A record target needs `target_id` (NotFound when no such row is visible); a bare
    `url` target needs `target_url` and is tainted (outside content). Linking again
    returns the existing item (restoring it if it was deleted)."""
    if (target_type == "url") != (target_id is None) or (target_type == "url") != (
        target_url is not None
    ):
        raise ValueError("a url target takes target_url only; a record target takes target_id")
    async with session_for(ctx, session) as s:
        if target_id is None:
            tainted = rules.propagate_taint(True)
            key = _context.c.target_url
            where = _context.c.target_id.is_(None)
        else:
            tainted = rules.propagate_taint(await _target_taint(s, target_type, target_id))
            key = _context.c.target_id
            where = _context.c.target_id.is_not(None)
        insert = pg_insert(_context).values(
            owner_type=owner_type,
            owner_id=owner_id,
            target_type=target_type,
            target_id=target_id,
            target_url=target_url,
            tainted=tainted,
            added_by=added_by,
        )
        upsert = insert.on_conflict_do_update(
            index_elements=[
                _context.c.workspace_id,
                _context.c.owner_type,
                _context.c.owner_id,
                _context.c.target_type,
                key,
            ],
            index_where=where,
            set_={"deleted_at": None},
            where=_context.c.deleted_at.is_not(None),
        )
        await s.execute(upsert)
        row = (
            await s.execute(
                select(_context).where(
                    _context.c.owner_type == owner_type,
                    _context.c.owner_id == owner_id,
                    _context.c.target_type == target_type,
                    key == (target_url if target_id is None else target_id),
                    where,
                )
            )
        ).one()
        raise_taint = _OWNER_TAINT.get(owner_type)
        if row.tainted and raise_taint is not None:
            await raise_taint(s, owner_id)  # P2-08: the owner is now made from it too
    return ContextItemOut.model_validate(row._mapping)


async def get_context_item_ref(
    ctx: WorkspaceContext, context_item_id: UUID, *, session: AsyncSession | None = None
) -> ContextItemOut | None:
    """A live context item of the caller's workspace, or None: how another module checks
    an id it is asked to link (tasks, P0-18, FR-14.2)."""
    async with session_for(ctx, session) as s:
        row = (
            await s.execute(
                select(_context).where(
                    _context.c.id == context_item_id, _context.c.deleted_at.is_(None)
                )
            )
        ).first()
    return None if row is None else ContextItemOut.model_validate(row._mapping)


async def proposal_taint(s: AsyncSession, context_item_ids: Collection[UUID]) -> bool:
    """The taint a proposal made from these context items carries (P2-08, SAF-1): the OR
    of the items' stored taint (`rules.propagate_taint`). P3-07's `create_proposal` writes
    it on the create path. NotFound for an id that is not a live item of the workspace."""
    wanted = set(context_item_ids)
    rows = (
        await s.execute(
            select(_context.c.id, _context.c.tainted).where(
                _context.c.id.in_(sorted(wanted, key=str)), _context.c.deleted_at.is_(None)
            )
        )
    ).all()
    missing = wanted - {row.id for row in rows}
    if missing:
        raise NotFound("context_items", min(missing, key=str))
    return rules.propagate_taint(*(row.tainted for row in rows))


class ContextItemText(BaseModel):
    """A context item as a task packet shows it (P2-02): what it is, where it came from,
    its text and the attributes its block names (for example `from`). The text is outside
    content: the packet builder renders it in an untrusted block."""

    id: UUID
    target_type: TargetType
    source: str  # the canonical record's source kind ("email", "chat", "note", ...)
    text: str
    tainted: bool
    provider_url: str | None
    attrs: dict[str, str]


def _kind_of(source: str | None, default: str) -> str:
    """ "email:inbox_zero" -> "email"; the target's own kind when the record names none."""
    return (source or "").split(":", 1)[0] or default


def _lines(*parts: str | None) -> str:
    return "\n".join(p for p in parts if p)


def _record_text(target_type: str, row: Any) -> tuple[str, dict[str, str], str]:
    """(text, attrs, default source) of one canonical record."""
    if target_type == "message":
        attrs = {"from": row.from_addr} if row.from_addr else {}
        return _lines(row.subject, row.body_text), attrs, "email"
    if target_type == "thread":
        return _lines(row.subject), {}, "email"
    if target_type == "note":
        return _lines(row.title, row.body_text), {}, "note"
    if target_type == "person":
        return _lines(row.display_name, row.primary_email), {}, "email"
    return _lines(row.kind, row.url, row.state), {}, "artifact"  # artifact


async def owned_context_item_ids(
    s: AsyncSession, owner_type: OwnerType, owner_id: UUID
) -> list[UUID]:
    """The live context items an owner (a task, a project, a proposal) holds, oldest first."""
    rows: ScalarResult[UUID] = await s.scalars(
        select(_context.c.id)
        .where(
            _context.c.owner_type == owner_type,
            _context.c.owner_id == owner_id,
            _context.c.deleted_at.is_(None),
        )
        .order_by(_context.c.created_at, _context.c.id)
    )
    return list(rows)


async def context_item_texts(
    s: AsyncSession,
    ids: Sequence[UUID],
    *,
    project_ids: Collection[UUID] | None = None,
) -> list[ContextItemText]:
    """The live context items among `ids`, in that order, each with the text of what it
    points at: a message's subject and body, a note's title and body, a person, an
    artifact, a thread's subject; a URL's address. An event or a document (owned by
    calendar and knowledge) is named by its type and id here: its content reaches the
    packet through its own module (passages, P1-17). When `project_ids` is set, items
    whose owner cannot be resolved to one of those projects are omitted (R-28)."""
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return []
    items = {
        row.id: row
        for row in await s.execute(
            select(_context).where(_context.c.id.in_(wanted), _context.c.deleted_at.is_(None))
        )
    }
    allowed_projects = None if project_ids is None else frozenset(project_ids)
    owner_projects: dict[tuple[str, UUID], UUID | None] = {}
    out: list[ContextItemText] = []
    for item_id in wanted:
        item = items.get(item_id)
        if item is None:
            continue
        if allowed_projects is not None:
            owner_key = (str(item.owner_type), item.owner_id)
            if owner_key not in owner_projects:
                owner_projects[owner_key] = await _owner_project(
                    s, str(item.owner_type), item.owner_id
                )
            owner_project = owner_projects[owner_key]
            if owner_project is None or owner_project not in allowed_projects:
                continue
        attrs: dict[str, str] = {}
        text, source = item.target_url or "", str(item.target_type)
        table = _TABLES.get(item.target_type)
        if item.target_purged_at is not None:  # P3-09: the item stays, its content went
            text = retention.PURGED_TEXT
        elif table is not None and item.target_id is not None:
            row = (
                await s.execute(
                    select(table).where(table.c.id == item.target_id, table.c.deleted_at.is_(None))
                )
            ).first()
            if row is not None:
                text, attrs, default = _record_text(item.target_type, row)
                if item.target_type == "thread":
                    m = _TABLES["message"].c
                    messages = await s.execute(
                        select(m.from_addr, m.body_text)
                        .where(m.thread_id == row.id, m.deleted_at.is_(None))
                        .order_by(m.sent_at, m.id)
                    )
                    text = _lines(text, *(_lines(msg.from_addr, msg.body_text) for msg in messages))
                source = _kind_of(row.source, default)
        elif item.target_id is not None:
            text = f"{item.target_type} {item.target_id}"
        out.append(
            ContextItemText(
                id=item.id,
                target_type=item.target_type,
                source=source,
                text=text,
                tainted=item.tainted,
                provider_url=item.target_url,
                attrs=attrs,
            )
        )
    return out


async def _target_taint(s: AsyncSession, target_type: str, target_id: UUID) -> bool:
    if target_type in _TABLES:
        table = _TABLES[target_type]
        found: bool | None = await s.scalar(select(table.c.tainted).where(table.c.id == target_id))
    else:
        lookup = _TAINT_LOOKUPS.get(target_type)
        if lookup is None:
            raise LookupError(f"no module registered the taint of {target_type!r} targets")
        found = await lookup(s, target_id)
    if found is None:
        raise NotFound(target_type, target_id)
    return found


# --- Connections, credentials and sync cursors (P1-09; P3-02 reuses them) --------------------

DEFAULT_SCOPE: Final = "default"

_sync_state: Table = SyncState.__table__  # type: ignore[assignment]
ConnectionStatus = rules.ConnectionStatus
SyncOutcome = rules.SyncOutcome
ConnectionSettings = rules.ConnectionSettings
ProviderLimit = rules.ProviderLimit
PROVIDER_LIMITS = rules.PROVIDER_LIMITS
DEFAULT_SYNC_MIN = rules.DEFAULT_SYNC_MIN
backfill_start = rules.backfill_start
next_sync_at = rules.next_sync_at
status_after = rules.status_after
# What calendar (P1-09) still writes, and what each reads as since P3-02.
LEGACY_STATUS: Final[Mapping[str, ConnectionStatus]] = {
    "needs_reauth": ConnectionStatus.auth_required,
    "error": ConnectionStatus.degraded,
}


async def upsert_connection(
    ctx: WorkspaceContext,
    *,
    kind: ConnectorKind,
    provider: str,
    account: str,
    status: str = "ok",
    session: AsyncSession | None = None,
) -> UUID:
    """The connection for (provider, account), created or brought back (a reconnected
    account keeps its id, so its records stay attached); returns its id."""
    async with session_for(ctx, session) as s:
        insert = pg_insert(_connections).values(
            kind=kind, provider=provider, account=account, status=status
        )
        upsert = insert.on_conflict_do_update(
            index_elements=["workspace_id", "provider", "account"],
            set_={"kind": kind, "status": status, "deleted_at": None, "last_error": None},
        ).returning(_connections.c.id)
        connection_id: UUID = (await s.execute(upsert)).scalar_one()
    return connection_id


def _live_connection(connection_id: UUID) -> ColumnElement[bool]:
    """The connection, unless soft-deleted: its tokens are neither opened nor rewritten
    (a reconnect brings the row back through `upsert_connection` first)."""
    return and_(_connections.c.id == connection_id, _connections.c.deleted_at.is_(None))


def _credentials_aad(connection_id: UUID) -> bytes:
    return b"connections:" + str(connection_id).encode()


async def put_credentials(
    ctx: WorkspaceContext,
    connection_id: UUID,
    credentials: Mapping[str, Any],
    *,
    session: AsyncSession | None = None,
) -> None:
    """Seal the connection's credentials (tokens) with the workspace data key into
    `credentials_enc` (Data flow rule 5): no column holds them in plaintext."""
    async with session_for(ctx, session) as s:
        key_version, sealed = await seal_for_workspace(
            s,
            ctx.workspace_id,
            json.dumps(dict(credentials)).encode(),
            aad=_credentials_aad(connection_id),
        )
        written = await s.execute(
            update(_connections)
            .where(_live_connection(connection_id))
            .values(credentials_enc=sealed, key_version=key_version)
            .returning(_connections.c.id)
        )
        if written.one_or_none() is None:
            raise NotFound("connections", connection_id)


async def get_credentials(
    ctx: WorkspaceContext,
    connection_id: UUID,
    *,
    session: AsyncSession | None = None,
    lock: bool = False,
) -> dict[str, Any] | None:
    """The connection's credentials, opened with the workspace key; None when unset."""
    async with session_for(ctx, session) as s:
        stmt = select(_connections.c.credentials_enc).where(_live_connection(connection_id))
        sealed = await s.scalar(stmt.with_for_update() if lock else stmt)
        if sealed is None:
            return None
        plaintext = await open_for_workspace(
            s, ctx.workspace_id, bytes(sealed), aad=_credentials_aad(connection_id)
        )
    credentials: dict[str, Any] = json.loads(plaintext)
    return credentials


async def set_connection_status(
    ctx: WorkspaceContext,
    connection_id: UUID,
    status: str,
    *,
    last_error: str | None = None,
    last_sync_at: datetime | None = None,
    detail: str | None = None,
    session: AsyncSession | None = None,
) -> None:
    """Sets the status (a `ConnectionStatus`, or calendar's legacy `needs_reauth` and
    `error`, read back as `auth_required` and `degraded`) and the sentence Settings shows
    with it (`detail`)."""
    if status not in LEGACY_STATUS:
        status = ConnectionStatus(status).value  # ValueError for anything else
    values: dict[str, Any] = {"status": status, "last_error": last_error, "status_detail": detail}
    if last_sync_at is not None:
        values["last_sync_at"] = last_sync_at
    async with session_for(ctx, session) as s:
        await s.execute(
            update(_connections).where(_live_connection(connection_id)).values(**values)
        )


async def get_sync_cursor(
    ctx: WorkspaceContext,
    connection_id: UUID,
    *,
    scope: str = DEFAULT_SCOPE,
    session: AsyncSession | None = None,
) -> dict[str, Any] | None:
    """Where the connection's sync of `scope` is (None: no sync in progress)."""
    async with session_for(ctx, session) as s:
        cursor: dict[str, Any] | None = await s.scalar(
            select(_sync_state.c.cursor).where(
                _sync_state.c.connection_id == connection_id, _sync_state.c.scope == scope
            )
        )
    return cursor


async def save_sync_cursor(
    ctx: WorkspaceContext,
    connection_id: UUID,
    cursor: Mapping[str, Any] | None,
    *,
    at: datetime | None = None,
    items: int = 0,
    scope: str = DEFAULT_SCOPE,
    page_no: int | None = None,
    session: AsyncSession | None = None,
) -> None:
    """Store the cursor (one `sync_state` row per connection and scope, P3-02) in the
    caller's transaction, with the page's records, so a crash resumes after the last
    committed page. `page_no` (P3-02) is how many pages of the running sync are stored."""
    async with session_for(ctx, session) as s:
        insert = pg_insert(_sync_state).values(
            connection_id=connection_id,
            scope=scope,
            cursor=None if cursor is None else dict(cursor),
            last_page_at=at,
            items_seen=items,
            page_no=page_no or 0,
        )
        set_: dict[str, Any] = {
            "cursor": insert.excluded.cursor,
            "last_page_at": func.coalesce(insert.excluded.last_page_at, _sync_state.c.last_page_at),
            "items_seen": _sync_state.c.items_seen + insert.excluded.items_seen,
        }
        if page_no is not None:
            set_["page_no"] = insert.excluded.page_no
        await s.execute(
            insert.on_conflict_do_update(
                index_elements=[
                    _sync_state.c.workspace_id,
                    _sync_state.c.connection_id,
                    _sync_state.c.scope,
                ],
                set_=set_,
            )
        )


# --- OAuth grants in flight (P1-09; Google Docs reuses them in P3-02) ---------------------------

OAUTH_PENDING_TTL: Final = timedelta(minutes=10)  # plan default
_pending: Table = OAuthPending.__table__  # type: ignore[assignment]


class OAuthStart(BaseModel):
    pending_id: UUID
    state: str
    code_challenge: str  # S256 of the verifier, base64url without padding


class OAuthGrant(BaseModel):
    """What the worker exchanges: the code, the PKCE verifier, redirect URI, and RFC 9207 `iss`."""

    provider: str
    code: str
    code_verifier: str
    redirect_uri: str
    connection_id: UUID | None = None
    created_by: str = "system"
    iss: str | None = None


def _state_hash(state: str) -> bytes:
    return hashlib.sha256(state.encode()).digest()


def _pending_aad(pending_id: UUID, field: str) -> bytes:
    return f"oauth_pending:{pending_id}:{field}".encode()


async def begin_oauth(
    ctx: WorkspaceContext,
    provider: str,
    *,
    redirect_uri: str,
    now: datetime,
    connection_id: UUID | None = None,
    session: AsyncSession | None = None,
) -> OAuthStart:
    """A consent in flight: a random `state` (only its hash is kept) and a PKCE verifier
    (sealed); valid for OAUTH_PENDING_TTL."""
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    async with session_for(ctx, session) as s:
        pending_id: UUID = (
            await s.execute(
                pg_insert(_pending)
                .values(
                    provider=provider,
                    connection_id=connection_id,
                    state_hash=_state_hash(state),
                    key_version=0,
                    redirect_uri=redirect_uri,
                    expires_at=now + OAUTH_PENDING_TTL,
                )
                .returning(_pending.c.id)
            )
        ).scalar_one()
        key_version, sealed = await seal_for_workspace(
            s, ctx.workspace_id, verifier.encode(), aad=_pending_aad(pending_id, "verifier")
        )
        await s.execute(
            update(_pending)
            .where(_pending.c.id == pending_id)
            .values(verifier_enc=sealed, key_version=key_version)
        )
    return OAuthStart(
        pending_id=pending_id, state=state, code_challenge=challenge.decode().rstrip("=")
    )


class OAuthAccepted(BaseModel):
    """What the callback found: `accepted` (code stored), `declined` (the user or Google
    sent no code; the state is used up), `invalid` (used or expired) or `unknown` (no such
    consent in this workspace)."""

    outcome: Literal["accepted", "declined", "invalid", "unknown"]
    pending_id: UUID | None = None


async def accept_oauth_code(
    ctx: WorkspaceContext,
    provider: str | tuple[str, ...],
    *,
    state: str,
    code: str | None,
    now: datetime,
    session: AsyncSession | None = None,
) -> OAuthAccepted:
    """The callback's half: the pending consent `state` names, if it is this provider's,
    unexpired and unused, is used up and its code stored sealed."""
    providers = (provider,) if isinstance(provider, str) else provider
    async with session_for(ctx, session) as s:
        row = (
            (
                await s.execute(
                    select(
                        _pending.c.id,
                        _pending.c.used_at,
                        _pending.c.expires_at,
                        _pending.c.deleted_at,
                    )
                    .where(
                        _pending.c.state_hash == _state_hash(state),
                        _pending.c.provider.in_(providers),
                    )
                    .with_for_update()
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            return OAuthAccepted(outcome="unknown")
        pending_id: UUID = row["id"]
        if row["used_at"] is not None or row["deleted_at"] is not None or row["expires_at"] <= now:
            return OAuthAccepted(outcome="invalid", pending_id=pending_id)
        values: dict[str, Any] = {"used_at": now}
        if code is not None:
            key_version, sealed = await seal_for_workspace(
                s, ctx.workspace_id, code.encode(), aad=_pending_aad(pending_id, "code")
            )
            values |= {"code_enc": sealed, "key_version": key_version}
        await s.execute(update(_pending).where(_pending.c.id == pending_id).values(**values))
    return OAuthAccepted(outcome="declined" if code is None else "accepted", pending_id=pending_id)


async def read_oauth_grant(
    ctx: WorkspaceContext, pending_id: UUID, *, session: AsyncSession | None = None
) -> OAuthGrant | None:
    """The accepted grant, opened; None once consumed (or before a code arrived)."""
    async with session_for(ctx, session) as s:
        row = (
            (
                await s.execute(
                    select(_pending).where(
                        _pending.c.id == pending_id, _pending.c.deleted_at.is_(None)
                    )
                )
            )
            .mappings()
            .first()
        )
        if row is None or row["code_enc"] is None or row["verifier_enc"] is None:
            return None
        code = await open_for_workspace(
            s, ctx.workspace_id, bytes(row["code_enc"]), aad=_pending_aad(pending_id, "code")
        )
        verifier = await open_for_workspace(
            s,
            ctx.workspace_id,
            bytes(row["verifier_enc"]),
            aad=_pending_aad(pending_id, "verifier"),
        )
    return OAuthGrant(
        provider=row["provider"],
        connection_id=row["connection_id"],
        created_by=row["created_by"],
        code=code.decode(),
        code_verifier=verifier.decode(),
        redirect_uri=row["redirect_uri"],
        iss=row["iss"],
    )


async def consume_oauth_grant(
    ctx: WorkspaceContext, pending_id: UUID, *, session: AsyncSession | None = None
) -> None:
    """The grant was exchanged: code and verifier dropped, the row soft-deleted."""
    async with session_for(ctx, session) as s:
        await s.execute(
            update(_pending)
            .where(_pending.c.id == pending_id)
            .values(code_enc=None, verifier_enc=None, deleted_at=func.now())
        )


# --- Connections and the sync framework (P3-02) ----------------------------------------------
#
# A connection is one account of one provider. Its grant (tokens, the registered OAuth
# client and the discovered authorization server) is one blob sealed with the workspace
# data key into `credentials_enc` (Data flow rules 1 and 5): nothing the api answers
# carries it. The `connect_oauth` workflow fills it; `access_token` refreshes it under the
# connection row's lock; `connector_sync` reads pages through `fetch_page` (the provider's
# request limit) and stores each with `persist_page` (records, cursor and one
# `items.ingested`, in one transaction).


class ReauthRequired(Exception):  # noqa: N818  # the plan's name
    """The provider no longer accepts the grant (a refused refresh, an HTTP 401): the
    connection goes to `auth_required` and the user signs in again."""

    def __init__(self, provider: str, message: str) -> None:
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.message = message


class UnknownProvider(ValueError):  # noqa: N818  # reads as the condition it reports
    """No connector framework provider of this name is registered."""

    def __init__(self, provider: str) -> None:
        super().__init__(f"no provider {provider!r} is registered")
        self.provider = provider


AuthKind = Literal["oauth", "none", "bot_token"]


@dataclass(frozen=True)
class ProviderSpec:
    """A provider the framework connects and syncs (`register_provider`): its connector
    kind, how it signs in, the MCP server it talks to, how far back it keeps data (Granola
    Basic: 30 days) and the notice the user acknowledges before connecting."""

    provider: str
    kind: ConnectorKind
    label: str
    auth: AuthKind = "oauth"
    server_url: str | None = None
    backfill_cap_days: int | None = None
    consent_notice: str | None = None
    fake_only: bool = False  # listed only when TUMNIS_ADAPTERS=fake


_PROVIDERS: dict[str, ProviderSpec] = {}


def register_provider(spec: ProviderSpec) -> None:
    """Registers a provider with the sync framework (its connector registers separately
    through `register_connector`); the same name again replaces it."""
    _PROVIDERS[spec.provider] = spec


def provider_spec(provider: str) -> ProviderSpec:
    spec = _PROVIDERS.get(provider)
    if spec is None:
        raise UnknownProvider(provider)
    return spec


class ProviderOut(BaseModel):
    provider: str
    kind: ConnectorKind
    label: str
    auth: AuthKind
    backfill_cap_days: int | None
    consent_notice: str | None
    sync_every_min: int


def list_providers() -> list[ProviderOut]:
    """The providers a user can connect, by label (the fake one only with fakes)."""
    fake = current_mode() == "fake"
    return [
        ProviderOut(
            provider=spec.provider,
            kind=spec.kind,
            label=spec.label,
            auth=spec.auth,
            backfill_cap_days=spec.backfill_cap_days,
            consent_notice=spec.consent_notice,
            sync_every_min=rules.sync_every(spec.provider, ConnectionSettings()),
        )
        for spec in sorted(_PROVIDERS.values(), key=lambda s: s.label)
        if fake or not spec.fake_only
    ]


AccountLabel = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class ConnectionOut(BaseModel):
    """A connection as the api answers it: never its credentials (Data flow rule 5)."""

    id: UUID
    kind: ConnectorKind
    provider: str
    account_label: str
    status: ConnectionStatus
    status_detail: str | None
    last_success_at: datetime | None
    next_sync_at: datetime | None
    settings: ConnectionSettings
    version: int


class ConnectionCreate(BaseModel):
    bot_token: SecretStr | None = Field(default=None, repr=False)
    provider: Annotated[str, StringConstraints(min_length=1, max_length=60)]
    account_label: AccountLabel
    settings: ConnectionSettings = Field(default_factory=ConnectionSettings)
    consent_acknowledged: bool = False  # the provider's consent notice was shown and accepted


class ConnectionPatch(BaseModel):
    bot_token: SecretStr | None = Field(default=None, repr=False)
    account_label: AccountLabel | None = None
    settings: ConnectionSettings | None = None
    version: Version


class DisconnectIn(BaseModel):
    reason: Reason


class ConnectionsOAuthStart(BaseModel):
    """`POST /v1/connections/{id}/oauth/start`: the `connect_oauth` workflow to poll."""

    workflow_id: str


class AuthorizeUrlOut(BaseModel):
    """`GET /v1/connections/{id}/oauth/url`: the provider's sign-in page once the
    workflow has prepared it, else null (poll again)."""

    authorize_url: str | None


class ConsentRequired(ValueError):  # noqa: N818  # reads as the condition it reports
    """The provider shows a consent notice (Granola: meeting recording) that was not
    acknowledged."""


def _status(value: str) -> ConnectionStatus:
    return LEGACY_STATUS.get(value) or ConnectionStatus(value)


def _connection_out(row: Any) -> ConnectionOut:
    return ConnectionOut(
        id=row.id,
        kind=row.kind,
        provider=row.provider,
        account_label=row.account_label or row.account,
        status=_status(row.status),
        status_detail=row.status_detail,
        last_success_at=row.last_success_at,
        next_sync_at=row.next_sync_at,
        settings=ConnectionSettings.model_validate(row.settings or {}),
        version=row.version,
    )


def _framework() -> ColumnElement[bool]:
    """The connections the framework owns: those of a registered provider (calendar's
    Google accounts, github's and the seed's are their modules')."""
    return _connections.c.provider.in_(sorted(_PROVIDERS))


async def _row(s: AsyncSession, connection_id: UUID, *, lock: bool = False) -> Any:
    stmt = select(_connections).where(_live_connection(connection_id), _framework())
    if lock:
        stmt = stmt.with_for_update()
    row = (await s.execute(stmt)).first()
    if row is None:
        raise NotFound("connections", connection_id)
    return row


GRANOLA_NOTICE_VERSION: Final = rules.GRANOLA_NOTICE_VERSION


def _check_consent(row: Any) -> None:
    if row.provider == "discord":
        raise ProblemError(
            422, "bot_token_required", "Replace the bot token in connection settings."
        )
    if row.provider == "granola" and (
        row.consent_ack_at is None or row.consent_version != GRANOLA_NOTICE_VERSION
    ):
        raise ConsentRequired("Review the Granola recording notice before signing in.")


async def consent(s: AsyncSession, connection_id: UUID, *, now: datetime) -> ConnectionOut:
    row = await _row(s, connection_id, lock=True)
    if row.provider != "granola" or row.status == "disabled":
        raise NotFound("connections", connection_id)
    if row.consent_ack_at is None or row.consent_version != GRANOLA_NOTICE_VERSION:
        await s.execute(
            update(_connections)
            .where(_connections.c.id == connection_id)
            .values(consent_ack_at=now, consent_version=GRANOLA_NOTICE_VERSION)
        )
        # The immutable audit row records who accepted this specific notice.
        await audit.record(
            s,
            "connector.consent_acknowledged",
            target=("connection", connection_id),
            details={"provider": row.provider, "notice_version": GRANOLA_NOTICE_VERSION},
            occurred_at=now,
        )
    return _connection_out(await _row(s, connection_id))


def _discord_guild(settings: ConnectionSettings, previous: ConnectionSettings | None = None) -> str:
    try:
        return rules.discord_guild(settings, previous)
    except ValueError as exc:
        raise ProblemError(422, "invalid_discord", str(exc)) from None


async def _set_discord_token(
    s: AsyncSession, ctx: WorkspaceContext, cid: UUID, token: SecretStr | None, now: datetime
) -> None:
    value = token.get_secret_value().strip() if token else ""
    if not value or not value.isascii() or not value.isprintable() or " " in value:
        raise ProblemError(422, "invalid_bot_token", "Enter the dedicated Discord bot token.")
    await put_credentials(ctx, cid, {"bot_token": value}, session=s)
    await audit.record(
        s,
        "connector.connected",
        target=("connection", cid),
        details={"provider": "discord", "kind": "chat"},
        occurred_at=now,
    )


async def create_connection(
    ctx: WorkspaceContext,
    provider: str,
    settings: ConnectionSettings,
    *,
    account_label: str,
    bot_token: SecretStr | None = None,
    consent_acknowledged: bool = False,
    now: datetime | None = None,
    session: AsyncSession | None = None,
) -> ConnectionOut:
    """A new connection of `provider`, `pending_auth` until its OAuth completes. Its
    `account` is a placeholder (its own id) until the provider names the account (an
    assumption P3-01 checks: docs/plan/p3-02-provider-assumptions.md). UnknownProvider for
    an unregistered provider. A pending connection cannot sign in before consent."""
    spec = provider_spec(provider)
    if provider != "granola" and spec.consent_notice and not consent_acknowledged:
        raise ConsentRequired(f"{spec.label} needs its consent notice acknowledged")
    connection_id = uuid7()
    account = str(connection_id)
    discord = provider == "discord"
    if not discord and bot_token is not None:
        raise ProblemError(422, "unexpected_token", "This service does not accept a bot token.")
    if discord:
        account = str(uuid5(ctx.workspace_id, _discord_guild(settings)))
    if provider == "inbox_zero":
        target = mailbox.selected(settings.extra)
        settings = settings.model_copy(update={"extra": target})
        account = str(uuid5(ctx.workspace_id, target["server_url"] + "#" + target["mailbox"]))
    async with session_for(ctx, session) as s:
        created = await s.scalar(
            pg_insert(_connections)
            .values(
                id=connection_id,
                kind=spec.kind,
                provider=provider,
                account=account,
                account_label=account_label,
                settings=settings.model_dump(mode="json"),
                status=ConnectionStatus.ok.value
                if discord
                else ConnectionStatus.pending_auth.value,
            )
            .on_conflict_do_nothing(index_elements=["workspace_id", "provider", "account"])
            .returning(_connections.c.id)
        )
        if created is None:
            if discord:
                raise ProblemError(
                    409, "server_connected", "This Discord server is already connected."
                )
            raise ProblemError(
                409,
                "mailbox_connected",
                "This mailbox is already listed. Use its existing connection.",
            )
        if discord:
            at = now or SystemClock().now()
            await _set_discord_token(s, ctx, connection_id, bot_token, at)
            await audit.record(
                s,
                "connector.consent_acknowledged",
                target=("connection", connection_id),
                details={"provider": provider, "notice_version": 1},
                occurred_at=at,
            )
        if provider == "granola" and consent_acknowledged:
            return await consent(s, connection_id, now=now or SystemClock().now())
        return _connection_out(await _row(s, connection_id))


async def get_connection(
    ctx: WorkspaceContext, connection_id: UUID, *, session: AsyncSession | None = None
) -> ConnectionOut:
    """NotFound when it is not a live framework connection of the workspace."""
    async with session_for(ctx, session) as s:
        return _connection_out(await _row(s, connection_id))


async def list_connections(
    ctx: WorkspaceContext, *, session: AsyncSession | None = None
) -> list[ConnectionOut]:
    """The workspace's live connections, oldest first."""
    async with session_for(ctx, session) as s:
        rows = await s.execute(
            select(_connections)
            .where(_connections.c.deleted_at.is_(None), _framework())
            .order_by(_connections.c.created_at, _connections.c.id)
        )
        return [_connection_out(row) for row in rows]


async def update_connection(
    ctx: WorkspaceContext,
    connection_id: UUID,
    patch: ConnectionPatch,
    *,
    now: datetime | None = None,
    session: AsyncSession | None = None,
) -> ConnectionOut:
    """Renames the account or changes its settings at the version read (StaleVersion
    carries the connection as the api shows it, never the row with its credentials)."""
    values: dict[str, Any] = {}
    if patch.account_label is not None:
        values["account_label"] = patch.account_label
    if patch.settings is not None:
        values["settings"] = patch.settings.model_dump(mode="json")
    async with session_for(ctx, session) as s:
        current = await _row(s, connection_id)
        if current.version != patch.version:
            raise StaleVersion(current=_connection_out(current).model_dump(mode="json"))
        if patch.bot_token is not None:
            if current.provider != "discord":
                raise ProblemError(
                    422, "unexpected_token", "This service does not accept a bot token."
                )
            values.update(
                status="ok", status_detail=None, next_sync_at=None, failures=0, last_error=None
            )
        if current.provider == "discord" and patch.settings is not None:
            previous = ConnectionSettings.model_validate(current.settings)
            _discord_guild(patch.settings, previous)
            if previous.allowlist != patch.settings.allowlist:
                values["next_sync_at"] = None
        if current.provider == "inbox_zero" and patch.settings is not None:
            target = mailbox.selected(patch.settings.extra)
            if target != current.settings["extra"]:
                raise ProblemError(
                    422,
                    "invalid_inbox_zero",
                    "Create a new connection to change mailbox or server.",
                )
            values["settings"]["extra"] = target
        if not values:
            return _connection_out(current)
        try:
            await update_versioned(s, _connections, connection_id, patch.version, values)
        except StaleVersion:
            raise StaleVersion(
                current=_connection_out(await _row(s, connection_id)).model_dump(mode="json")
            ) from None
        if patch.bot_token is not None:
            await _set_discord_token(
                s, ctx, connection_id, patch.bot_token, now or SystemClock().now()
            )
        return _connection_out(await _row(s, connection_id))


async def disconnect(
    ctx: WorkspaceContext,
    connection_id: UUID,
    reason: str,
    *,
    now: datetime,
    session: AsyncSession | None = None,
) -> None:
    """Disconnects for good: credentials dropped, status `disabled`, the row soft-deleted
    and `connector.disconnected` audited with the reason, in one transaction. What it
    synced stays until a purge (P3-09)."""
    async with session_for(ctx, session) as s:
        row = await _row(s, connection_id, lock=True)
        await s.execute(
            update(_connections)
            .where(_connections.c.id == connection_id)
            .values(
                credentials_enc=None,
                account=str(connection_id)
                if row.provider in {"inbox_zero", "discord"}
                else row.account,
                key_version=None,
                status=ConnectionStatus.disabled.value,
                status_detail=None,
                next_sync_at=None,
                deleted_at=now,
            )
        )
        if row.kind in ("email", "chat"):
            mark_changed(s, "message", connection_id)
        mark_changed(s, "meeting_note", connection_id)
        await audit.record(
            s,
            "connector.disconnected",
            target=("connection", connection_id),
            reason=reason,
            details={"provider": row.provider, "kind": row.kind},
            occurred_at=now,
        )


async def set_next_sync_at(
    ctx: WorkspaceContext,
    connection_id: UUID,
    at: datetime | None,
    *,
    session: AsyncSession | None = None,
) -> None:
    """When the connection is next due; None: due now (Sync now)."""
    async with session_for(ctx, session) as s:
        await s.execute(
            update(_connections).where(_live_connection(connection_id)).values(next_sync_at=at)
        )


# Grants: one sealed blob {"tokens": {..., "expires_at"}, "client_info": {...},
# "server": {...}} per connection.

REFRESH_MARGIN: Final = timedelta(seconds=60)  # plan default: refresh a minute early


async def _blob(s: AsyncSession, ctx: WorkspaceContext, connection_id: UUID) -> dict[str, Any]:
    return await get_credentials(ctx, connection_id, session=s) or {}


async def _update_blob(
    ctx: WorkspaceContext,
    connection_id: UUID,
    changes: Mapping[str, Any],
    *,
    session: AsyncSession | None = None,
) -> None:
    async with session_for(ctx, session) as s:
        await s.execute(
            select(_connections.c.id).where(_live_connection(connection_id)).with_for_update()
        )
        blob = await _blob(s, ctx, connection_id)
        await put_credentials(ctx, connection_id, {**blob, **changes}, session=s)


def _tokens_out(stored: Mapping[str, Any] | None) -> OAuthToken | None:
    if not stored:
        return None
    return OAuthToken.model_validate({k: v for k, v in stored.items() if k != "expires_at"})


def _tokens_in(tokens: OAuthToken, now: datetime) -> dict[str, Any]:
    stored = tokens.model_dump(mode="json", exclude_none=True)
    if tokens.expires_in is not None:
        stored["expires_at"] = (now + timedelta(seconds=tokens.expires_in)).isoformat()
    return stored


class ConnectionTokenStorage:
    """The MCP SDK's `TokenStorage` over the connection's sealed grant: tokens (with the
    time they expire, which the SDK's `OAuthToken` lacks) and the registered client.
    Losing the client info would force a new registration and a new consent, so it is
    kept with the tokens."""

    def __init__(self, ctx: WorkspaceContext, connection_id: UUID, *, clock: Clock) -> None:
        self.ctx = ctx
        self.connection_id = connection_id
        self.clock = clock

    async def get_tokens(self) -> OAuthToken | None:
        async with tenant_session(self.ctx) as s:
            return _tokens_out((await _blob(s, self.ctx, self.connection_id)).get("tokens"))

    async def set_tokens(self, tokens: OAuthToken) -> None:
        await _update_blob(
            self.ctx, self.connection_id, {"tokens": _tokens_in(tokens, self.clock.now())}
        )

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        async with tenant_session(self.ctx) as s:
            info = (await _blob(s, self.ctx, self.connection_id)).get("client_info")
        return None if info is None else OAuthClientInformationFull.model_validate(info)

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        await _update_blob(
            self.ctx,
            self.connection_id,
            {"client_info": client_info.model_dump(mode="json", exclude_none=True)},
        )


async def store_oauth_server(
    ctx: WorkspaceContext,
    connection_id: UUID,
    server: OAuthServer,
    *,
    session: AsyncSession | None = None,
) -> None:
    """Keeps what discovery found with the grant, so a refresh never discovers again."""
    await _update_blob(
        ctx, connection_id, {"server": server.model_dump(mode="json")}, session=session
    )


async def oauth_server_of(
    ctx: WorkspaceContext, connection_id: UUID, *, session: AsyncSession | None = None
) -> OAuthServer | None:
    async with session_for(ctx, session) as s:
        stored = (await _blob(s, ctx, connection_id)).get("server")
    return None if stored is None else OAuthServer.model_validate(stored)


_refresh_locks: weakref.WeakValueDictionary[UUID, asyncio.Lock] = weakref.WeakValueDictionary()


def refresh_lock(connection_id: UUID) -> asyncio.Lock:
    """Coalesce simultaneous token refreshes in this worker, including shared grants."""
    lock = _refresh_locks.get(connection_id)
    if lock is None:
        lock = asyncio.Lock()
        _refresh_locks[connection_id] = lock
    return lock


async def access_token(
    ctx: WorkspaceContext, connection_id: UUID, *, oauth: OAuthPort, clock: Clock
) -> str:
    """A live access token. One expiring within REFRESH_MARGIN is refreshed outside any
    DB transaction (coalesced per connection via an in-process lock so slow OAuth HTTPS
    calls never hold a Postgres connection or row lock, #231). A refused refresh, or a
    grant with nothing to refresh with, raises ReauthRequired."""
    async with refresh_lock(connection_id):
        async with tenant_session(ctx) as s:
            row = await _row(s, connection_id)
            blob = await _blob(s, ctx, connection_id)
        tokens = blob.get("tokens") or {}
        if not tokens.get("access_token"):
            raise ReauthRequired(row.provider, "no grant")
        expires_at = tokens.get("expires_at")
        now = clock.now()
        if expires_at is None or datetime.fromisoformat(expires_at) - now > REFRESH_MARGIN:
            token: str = tokens["access_token"]
            return token
        server, client = blob.get("server"), blob.get("client_info")
        refresh_token = tokens.get("refresh_token")
        if server is None or client is None or not refresh_token:
            raise ReauthRequired(row.provider, "the grant cannot be refreshed")
        try:
            fresh = await oauth.refresh(
                OAuthServer.model_validate(server),
                OAuthClientInformationFull.model_validate(client),
                refresh_token=refresh_token,
            )
        except OAuthRefused as exc:
            raise ReauthRequired(row.provider, exc.error) from None
        if row.provider == "inbox_zero" and not mailbox.permits_monitoring(fresh.scope):
            raise ReauthRequired(row.provider, "Unexpected permission grant")
        if fresh.refresh_token is None:  # RFC 6749 section 6: the old one stays valid
            fresh = fresh.model_copy(update={"refresh_token": refresh_token})
        async with tenant_session(ctx) as s:
            await _row(s, connection_id, lock=True)
            latest_blob = await _blob(s, ctx, connection_id)
            latest_tokens = latest_blob.get("tokens") or {}
            latest_exp = latest_tokens.get("expires_at")
            if (
                latest_tokens.get("access_token")
                and not secrets.compare_digest(
                    str(latest_tokens.get("refresh_token") or ""), refresh_token
                )
                and (
                    latest_exp is None or datetime.fromisoformat(latest_exp) - now > REFRESH_MARGIN
                )
            ):
                return str(latest_tokens["access_token"])
            await put_credentials(
                ctx, connection_id, {**latest_blob, "tokens": _tokens_in(fresh, now)}, session=s
            )
        return fresh.access_token


# Paging: the provider's request limit, then one page.

_windows = SlidingWindows()


def provider_limit_key(provider: str, account: str) -> str:
    """Limits hold per provider account, not per workspace (plan)."""
    return f"provider:{provider}:{account}"


async def fetch_page(
    ctx: WorkspaceContext,
    connection_id: UUID,
    cursor: dict[str, Any] | None,
    *,
    connector: Connector,
    clock: Clock,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> SyncPage:
    """One page from the connector, once the provider account's limit
    (`rules.PROVIDER_LIMITS`) has room: a caller over the limit waits (never fails) until
    the oldest request in the window leaves it. The admission and the request happen with
    no await between them, so the window counts request starts."""
    await wait_for_slot(ctx, connection_id, clock, sleep)
    return await connector.sync(cursor)


async def wait_for_slot(
    ctx: WorkspaceContext,
    connection_id: UUID,
    clock: Clock,
    sleep: Callable[[float], Awaitable[None]],
    *,
    provider: str | None = None,
) -> None:
    """Rate-limit each operation. APIs sharing a grant can have distinct quotas."""
    async with tenant_session(ctx) as s:
        # Calendar maintains its own Google accounts, outside the MCP framework.
        row = (
            await s.execute(
                select(_connections.c.provider, _connections.c.account).where(
                    _live_connection(connection_id)
                )
            )
        ).one_or_none()
        if row is None:
            raise NotFound("connections", connection_id)
    service = provider or row.provider
    limit = rules.provider_limit(service)
    key = provider_limit_key(service, row.account)
    while (wait := _windows.admit(key, limit.requests, limit.period_s, clock.now())) is not None:
        await sleep(wait)


class ItemsIngestedOut(BaseModel):
    """What one stored page changed."""

    item_ids: list[UUID]
    more: bool


async def persist_page(
    ctx: WorkspaceContext,
    connection_id: UUID,
    connector: Connector,
    page: SyncPage,
    *,
    scope: str,
    page_no: int,
    at: datetime,
    session: AsyncSession,
) -> ItemsIngestedOut:
    """In the caller's transaction: the page's raw payloads and records (`ingest_page`),
    its tombstones, the next cursor of `scope` with the page count, and one
    `items.ingested{connection_id, item_ids}` when records changed. The cursor of a last
    page (no more) is kept as the connector's resume point; with none, the scope starts
    from its last success next time. Logs nothing of the payloads (SEC-6)."""
    if connector.provider == "discord":
        # Serialize the last permission check with edits and disconnects. This also
        # protects deletions, whose external IDs alone cannot identify their channel.
        row = await _row(session, connection_id, lock=True)
        current = ConnectionSettings.model_validate(row.settings)
        if (
            row.provider != "discord"
            or not isinstance(page, DiscordPage)
            or page.selection != current
            or any(
                item.payload.get("conversation_id") not in current.allowlist for item in page.items
            )
        ):
            return ItemsIngestedOut(item_ids=[], more=False)
        if (
            page.conversations is not None
            and current.extra.get("conversations") != page.conversations
        ):
            current.extra["conversations"] = page.conversations
            await session.execute(
                update(_connections)
                .where(_connections.c.id == connection_id)
                .values(settings=current.model_dump(mode="json"))
            )
    result = await ingest_page(ctx, connection_id, connector, page, session=session)
    following = page.next_cursor if (page.has_more or page.next_cursor) else None
    await save_sync_cursor(
        ctx,
        connection_id,
        following,
        at=at,
        items=len(page.items),
        scope=scope,
        page_no=page_no,
        session=session,
    )
    if result.changed_ids:
        await emit(
            session,
            ItemsIngestedV1(connection_id=connection_id, item_ids=result.changed_ids),
            occurred_at=at,
        )
    return ItemsIngestedOut(item_ids=result.changed_ids, more=page.has_more)


class SyncStart(BaseModel):
    """`begin_sync`'s answer: `ready` with the scopes to page through, or why not."""

    status: Literal["ready", "skipped"]
    provider: str = ""
    scopes: list[str] = Field(default_factory=list)


# The statuses a sync starts from; `syncing` only as a lapsed lease (`begin_sync`).
_SYNCABLE: Final = frozenset(
    {ConnectionStatus.ok, ConnectionStatus.degraded, ConnectionStatus.syncing}
)


def _first_cursor(scope: str, since: datetime) -> dict[str, Any]:
    return {"schema_version": 1, "scope": scope, "since": since.isoformat()}


async def begin_sync(
    ctx: WorkspaceContext, connection_id: UUID, scopes: Sequence[str], *, now: datetime
) -> SyncStart:
    """A sync starts: the connection (only `ok`, `degraded` or `syncing` ones sync) goes
    `syncing`, and every scope's page count restarts. A scope with no cursor starts at its
    backfill window (first sync, Data flow rule 3) or at the last success.

    `syncing` is a lease held by the one sync workflow that set it. Every sync is enqueued
    with the deduplication ID `sync:<id>` (the tick and `request_sync`), so at most one is
    queued or running per connection; a sync that finds `syncing` is therefore that
    workflow's own retry or recovery, or follows one that ended without its finish step
    (out of retries, DBOS ERROR). Either way it takes the lease over."""
    async with tenant_session(ctx) as s:
        row = await _row(s, connection_id, lock=True)
        if row.provider == "granola" and row.consent_version != GRANOLA_NOTICE_VERSION:
            return SyncStart(status="skipped", provider=row.provider)
        if _status(row.status) not in _SYNCABLE:
            return SyncStart(status="skipped", provider=row.provider)
        settings = ConnectionSettings.model_validate(row.settings or {})
        cap = _PROVIDERS[row.provider].backfill_cap_days
        since = row.last_success_at or rules.backfill_start(now, settings, cap)
        for scope in scopes:
            stored = await s.execute(
                select(_sync_state.c.cursor).where(
                    _sync_state.c.connection_id == connection_id, _sync_state.c.scope == scope
                )
            )
            cursor = stored.scalar_one_or_none()
            await save_sync_cursor(
                ctx,
                connection_id,
                cursor or _first_cursor(scope, since),
                scope=scope,
                page_no=0,
                session=s,
            )
        await s.execute(
            update(_connections)
            .where(_connections.c.id == connection_id)
            .values(status=ConnectionStatus.syncing.value)
        )
    return SyncStart(status="ready", provider=row.provider, scopes=list(scopes))


async def sync_position(
    ctx: WorkspaceContext, connection_id: UUID, scope: str
) -> tuple[dict[str, Any] | None, int]:
    """The stored cursor of `scope` and how many pages of the running sync are stored."""
    async with tenant_session(ctx) as s:
        row = (
            await s.execute(
                select(_sync_state.c.cursor, _sync_state.c.page_no).where(
                    _sync_state.c.connection_id == connection_id, _sync_state.c.scope == scope
                )
            )
        ).first()
    return (None, 0) if row is None else (row.cursor, row.page_no)


DETAILS: Final[Mapping[SyncOutcome, str | None]] = {
    SyncOutcome.success: None,
    SyncOutcome.transient_error: "Server error from provider, retrying",
    SyncOutcome.auth_error: "Sign in again",
}


async def finish_sync(
    ctx: WorkspaceContext,
    connection_id: UUID,
    outcome: SyncOutcome,
    *,
    now: datetime,
    jitter_s: float = 0,
    reason: str | None = None,
    retry_after_s: float | None = None,
) -> ConnectionOut:
    """A sync ended: the status the table gives (`rules.status_after`), the sentence
    Settings shows, the failures in a row and the next sync (backoff after a failure).
    Turning `auth_required` emits `connection.auth_required` (tasks queues a review item)
    in the same transaction."""
    async with tenant_session(ctx) as s:
        row = await _row(s, connection_id, lock=True)
        prev = _status(row.status)
        status = rules.status_after(prev, outcome)
        settings = ConnectionSettings.model_validate(row.settings or {})
        every = rules.sync_every(row.provider, settings)
        success = outcome == SyncOutcome.success
        failures = 0 if success else row.failures + 1
        values: dict[str, Any] = {
            "status": status.value,
            "status_detail": DETAILS[outcome],
            "failures": failures,
            "last_error": None if success else DETAILS[outcome],
            "next_sync_at": (
                None
                if status == ConnectionStatus.auth_required
                else rules.next_sync_at(
                    now,
                    now if success else row.last_success_at,
                    every,
                    failures,
                    jitter_s,
                    retry_after_s=retry_after_s,
                )
            ),
        }
        if row.provider == "discord":
            if outcome == SyncOutcome.transient_error:
                values["last_error"] = values["status_detail"] = (
                    reason or "Discord is busy. Tumnis will retry automatically."
                )
            elif outcome == SyncOutcome.auth_error:
                values["status_detail"] = "Replace the Discord bot token to resume sync."
        if row.provider in {"granola", "inbox_zero"} and outcome == SyncOutcome.transient_error:
            explanation = reason or "Check the connection and try again"
            values["last_error"] = values["status_detail"] = (
                f"{provider_spec(row.provider).label} MCP check failed. {explanation}."
            )
        if success:
            values |= {"last_success_at": now, "last_sync_at": now}
            if row.provider in {"granola", "inbox_zero"}:
                notes = row.provider == "granola"
                table = _TABLES["note" if notes else "message"]
                count = await s.scalar(
                    select(func.count())
                    .select_from(table)
                    .where(table.c.connection_id == connection_id, table.c.deleted_at.is_(None))
                )
                noun = "meeting note" if notes else "message"
                label = provider_spec(row.provider).label
                values["test_pending"] = False
                values["status_detail"] = (
                    f"{label} MCP verified. {count} saved {noun}{'' if count == 1 else 's'}."
                )
        await s.execute(
            update(_connections).where(_connections.c.id == connection_id).values(**values)
        )
        if status == ConnectionStatus.auth_required and prev != ConnectionStatus.auth_required:
            await emit(
                s,
                ConnectionAuthRequiredV1(
                    connection_id=connection_id,
                    provider=row.provider,
                    account_label=row.account_label or row.account,
                ),
                occurred_at=now,
            )
        return _connection_out(await _row(s, connection_id))


async def due_connections(ctx: WorkspaceContext, *, now: datetime) -> list[UUID]:
    """The workspace's connections a sync tick enqueues: `ok`, `degraded` or `syncing`, of
    a registered provider, and due (`next_sync_at` unset or reached). The tick leaves out
    any whose sync is queued or running, so a `syncing` one here is a lapsed lease: its
    sync ended without the finish step, and the next sync recovers it (`begin_sync`)."""
    async with tenant_session(ctx) as s:
        rows: ScalarResult[UUID] = await s.scalars(
            select(_connections.c.id)
            .where(
                _connections.c.deleted_at.is_(None),
                _framework(),
                _connections.c.test_pending.is_not(True),
                or_(
                    _connections.c.provider != "granola",
                    _connections.c.consent_version == GRANOLA_NOTICE_VERSION,
                ),
                _connections.c.status.in_([status.value for status in _SYNCABLE]),
                or_(_connections.c.next_sync_at.is_(None), _connections.c.next_sync_at <= now),
            )
            .order_by(_connections.c.next_sync_at.nulls_first(), _connections.c.id)
        )
        return list(rows)


# OAuth: the worker's half (`connect_oauth`) and the callback's.


class PreparedOAuth(BaseModel):
    """What the prepare step leaves for the exchange: the pending consent's id and the
    URL the user signs in at."""

    pending_id: UUID
    authorize_url: str


async def prepare_oauth(
    ctx: WorkspaceContext,
    connection_id: UUID,
    *,
    oauth: OAuthPort,
    redirect_uri: str,
    workflow_id: str,
    now: datetime,
) -> PreparedOAuth:
    """Discovery (once), dynamic client registration (once per connection: the client
    is kept with the grant), then a consent in flight: a random `state` (only its hash
    kept) and a PKCE verifier (sealed), valid for OAUTH_PENDING_TTL, tied to this
    connection and the waiting workflow. A sign-in page that is not https, discovered or
    stored, is refused (AdapterRejected) before anything is registered or kept."""
    async with tenant_session(ctx) as s:
        row = await _row(s, connection_id)
    _check_consent(row)
    spec = provider_spec(row.provider)
    resource = (
        mailbox.selected(row.settings["extra"])["server_url"]
        if row.provider == "inbox_zero"
        else spec.server_url
    )
    if resource is None:
        raise ValueError(f"{spec.provider} has no MCP server to sign in at")
    storage = ConnectionTokenStorage(ctx, connection_id, clock=_NoClock())
    stored = await oauth_server_of(ctx, connection_id)
    server = stored or await oauth.discover(resource)
    if row.provider == "inbox_zero":
        server = mailbox.read_server(server, resource)
    require_https(server.authorization_endpoint, "authorize")  # a stored one too (SEC-9)
    if stored is None:
        await store_oauth_server(ctx, connection_id, server)
    client = await storage.get_client_info()
    if client is None or redirect_uri not in {str(u) for u in client.redirect_uris or []}:
        client = await oauth.register(server, client_metadata(redirect_uri, server))
        await storage.set_client_info(client)
    started = await begin_oauth(ctx, row.provider, redirect_uri=redirect_uri, now=now)
    async with tenant_session(ctx) as s:
        await s.execute(
            update(_pending)
            .where(_pending.c.id == started.pending_id)
            .values(connection_id=connection_id, workflow_id=workflow_id)
        )
    query = {
        "response_type": "code",
        "client_id": client.client_id or "",
        "redirect_uri": redirect_uri,
        "state": started.state,
        "code_challenge": started.code_challenge,
        "code_challenge_method": "S256",
        "resource": server.resource,
    }
    if server.scopes:
        query["scope"] = " ".join(server.scopes)
    return PreparedOAuth(
        pending_id=started.pending_id,
        authorize_url=f"{server.authorization_endpoint}?{urlencode(query)}",
    )


def client_metadata(redirect_uri: str, server: OAuthServer) -> OAuthClientMetadata:
    """How Tumnis registers with a provider (RFC 7591): a public client using the
    authorization code with PKCE and refresh tokens, no client secret."""
    return OAuthClientMetadata(
        client_name="Tumnis Guide",
        redirect_uris=[AnyUrl(redirect_uri)],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",  # noqa: S106  # a public client: PKCE, no secret
        scope=" ".join(server.scopes) or None,
    )


class _NoClock:
    """Client info is stored without an expiry; ConnectionTokenStorage needs a clock only
    for tokens."""

    def now(self) -> datetime:  # pragma: no cover  # never called for client info
        raise RuntimeError("no clock")


class CallbackAccepted(BaseModel):
    """What the browser callback found: `accepted` (code stored, workflow told), or
    `mismatch` (no consent of this workspace has that state, or it is used or expired)."""

    outcome: Literal["accepted", "declined", "mismatch"]
    connection_id: UUID | None = None
    workflow_id: str | None = None
    pending_id: UUID | None = None


async def accept_connection_callback(
    ctx: WorkspaceContext,
    *,
    state: str,
    code: str | None,
    iss: str | None,
    now: datetime,
) -> CallbackAccepted:
    """The callback's half (no outbound call, no wait): the consent `state` names, if it
    is a connection's, unexpired and unused, is used up and its code stored sealed with
    the issuer the provider reported. A stale or unknown state is a mismatch."""
    async with tenant_session(ctx) as s:
        found = (
            await s.execute(
                select(_pending.c.connection_id, _pending.c.workflow_id, _pending.c.provider)
                .where(
                    _pending.c.state_hash == _state_hash(state),
                    _pending.c.connection_id.is_not(None),
                    _pending.c.workflow_id.is_not(None),  # only MCP has a waiting workflow
                )
                .with_for_update()
            )
        ).first()
        if found is None:
            return CallbackAccepted(outcome="mismatch")
        accepted = await accept_oauth_code(
            ctx, found.provider, state=state, code=code, now=now, session=s
        )
        if accepted.outcome in {"unknown", "invalid"}:
            return CallbackAccepted(outcome="mismatch", connection_id=found.connection_id)
        if iss is not None:
            await s.execute(
                update(_pending).where(_pending.c.id == accepted.pending_id).values(iss=iss)
            )
    return CallbackAccepted(
        outcome="accepted" if accepted.outcome == "accepted" else "declined",
        connection_id=found.connection_id,
        workflow_id=found.workflow_id,
        pending_id=accepted.pending_id,
    )


async def audit_state_mismatch(ctx: WorkspaceContext, *, now: datetime) -> None:
    """`connector.oauth_state_mismatch`, in its own committed transaction (the request
    that found it answers 400)."""
    async with tenant_session(ctx) as s:
        await audit.record(s, "connector.oauth_state_mismatch", occurred_at=now)


async def complete_oauth(
    ctx: WorkspaceContext,
    connection_id: UUID,
    pending_id: UUID,
    *,
    oauth: OAuthPort,
    clock: Clock,
    actor: str,
) -> ConnectionStatus:
    """Exchanges the stored code with the verifier, stores the tokens sealed, deletes
    the consent's `oauth_pending` row and marks the connection `ok` (due now), auditing
    `connector.connected` as `actor` (the user who started it), all but the exchange in
    one transaction. A code the server refuses consumes the consent and leaves the
    connection `pending_auth` (the user connects again)."""
    grant = await read_oauth_grant(ctx, pending_id)
    if grant is None:
        return _status((await get_connection(ctx, connection_id)).status)
    server = await oauth_server_of(ctx, connection_id)
    client = await ConnectionTokenStorage(ctx, connection_id, clock=clock).get_client_info()
    if server is None or client is None:
        raise ReauthRequired("oauth", "no registration to exchange the code with")
    if (grant.iss is not None and grant.iss.rstrip("/") != server.issuer.rstrip("/")) or (
        server.iss_parameter_supported and grant.iss is None
    ):
        await consume_oauth_grant(ctx, pending_id)
        await audit_state_mismatch(ctx, now=clock.now())
        return ConnectionStatus.pending_auth
    try:
        tokens = await oauth.exchange(
            server,
            client,
            code=grant.code,
            code_verifier=grant.code_verifier,
            redirect_uri=grant.redirect_uri,
        )
    except OAuthRefused:
        await consume_oauth_grant(ctx, pending_id)
        return ConnectionStatus.pending_auth
    if (
        await get_connection(ctx, connection_id)
    ).provider == "inbox_zero" and not mailbox.permits_monitoring(tokens.scope):
        await consume_oauth_grant(ctx, pending_id)
        return ConnectionStatus.pending_auth
    now = clock.now()
    async with tenant_session(WorkspaceContext(ctx.workspace_id, ActorRef(actor))) as s:
        row = await _row(s, connection_id, lock=True)
        blob = await _blob(s, ctx, connection_id)
        await put_credentials(
            ctx, connection_id, {**blob, "tokens": _tokens_in(tokens, now)}, session=s
        )
        # The consent is finished and the grant lives in the connection's credentials: its
        # row goes (a replayed callback finds no state, a mismatch as before).
        await s.execute(delete(_pending).where(_pending.c.id == pending_id))
        await s.execute(
            update(_connections)
            .where(_connections.c.id == connection_id)
            .values(
                status=ConnectionStatus.ok.value,
                test_pending=row.provider in {"granola", "inbox_zero"},
                status_detail={
                    "granola": (
                        "Signed in. Test the connection to import your first "
                        "notes and start syncing."
                    ),
                    "inbox_zero": (
                        "Signed in. Test the connection to verify the "
                        "mailbox, import mail and start syncing."
                    ),
                }.get(row.provider),
                failures=0,
                next_sync_at=None,
            )
        )
        await audit.record(
            s,
            "connector.connected",
            target=("connection", connection_id),
            details={"provider": row.provider, "kind": row.kind},
            occurred_at=now,
        )
    return ConnectionStatus.ok


async def expire_oauth(ctx: WorkspaceContext, connection_id: UUID) -> ConnectionStatus:
    """Nobody came back from the sign-in page in time: a connection never connected stays
    `pending_auth`; one reconnecting keeps its status."""
    return (await get_connection(ctx, connection_id)).status


# Starting work in the worker: the api only enqueues (it never calls out, principle 3).

SYNC_QUEUE: Final = "sync"  # worker.SYNC_QUEUE
SYNC_WORKFLOW: Final = "integrations_connector_sync"
CONNECT_WORKFLOW: Final = "integrations_connect_oauth"
TICK_WORKFLOW: Final = "integrations_connector_sync_tick"
AUTHORIZE_URL_EVENT: Final = "authorize_url"
OAUTH_TOPIC: Final = "oauth_callback"
CALLBACK_PATH: Final = "/v1/connections/oauth/callback"


def sync_dedup_id(connection_id: UUID | str) -> str:
    """One queued or running sync per connection: a tick and Sync now share it."""
    return f"sync:{connection_id}"


async def start_oauth(
    ctx: WorkspaceContext, connection_id: UUID, *, base_url: str
) -> ConnectionsOAuthStart:
    """Enqueues `connect_oauth` for the connection (signing in, or again after
    `auth_required`) with the callback URL and the user who started it (the actor of
    `connector.connected`); the UI polls `authorize_url` for the sign-in page."""
    async with tenant_session(ctx) as s:
        row = await _row(s, connection_id)
        _check_consent(row)
        connection = _connection_out(row)
    if connection.status == ConnectionStatus.disabled:
        raise NotFound("connections", connection_id)
    workflow_id = f"connect-oauth:{connection_id}:{uuid7()}"
    await deadletter.dbos_client().enqueue_async(
        {"queue_name": SYNC_QUEUE, "workflow_name": CONNECT_WORKFLOW, "workflow_id": workflow_id},
        str(ctx.workspace_id),
        str(connection_id),
        base_url.rstrip("/") + CALLBACK_PATH,
        str(ctx.actor),
    )
    return ConnectionsOAuthStart(workflow_id=workflow_id)


async def authorize_url(
    ctx: WorkspaceContext, connection_id: UUID, *, now: datetime
) -> AuthorizeUrlOut:
    """The sign-in page of the connection's latest consent still in flight, once its
    workflow has published it; null before that (never waits, R-30)."""
    async with tenant_session(ctx) as s:
        await _row(s, connection_id)
        workflow_id: str | None = await s.scalar(
            select(_pending.c.workflow_id)
            .where(
                _pending.c.connection_id == connection_id,
                _pending.c.used_at.is_(None),
                _pending.c.deleted_at.is_(None),
                _pending.c.expires_at > now,
            )
            .order_by(_pending.c.created_at.desc(), _pending.c.id.desc())
            .limit(1)
        )
    if workflow_id is None:
        return AuthorizeUrlOut(authorize_url=None)
    url = await deadletter.dbos_client().get_event_async(
        workflow_id, AUTHORIZE_URL_EVENT, timeout_seconds=0
    )
    return AuthorizeUrlOut(authorize_url=url if isinstance(url, str) else None)


async def deliver_callback(accepted: CallbackAccepted) -> None:
    """Tells the waiting `connect_oauth` that its code arrived (or that the user said no).
    A workflow that is gone (it timed out) is left alone: the user connects again."""
    if accepted.workflow_id is None or accepted.pending_id is None:
        return
    with contextlib.suppress(Exception):
        await deadletter.dbos_client().send_async(
            accepted.workflow_id,
            {"pending_id": str(accepted.pending_id), "outcome": accepted.outcome},
            OAUTH_TOPIC,
        )


async def request_sync(ctx: WorkspaceContext, connection_id: UUID) -> ConnectionOut:
    """Sync now: due now, and one sync enqueued (or the one already queued or running)."""
    connection = await get_connection(ctx, connection_id)
    await set_next_sync_at(ctx, connection_id, None)
    await deadletter.dbos_client().enqueue_async(
        {
            "queue_name": SYNC_QUEUE,
            "workflow_name": SYNC_WORKFLOW,
            "deduplication_id": sync_dedup_id(connection_id),
            "duplication_policy": "return-existing",
        },
        str(ctx.workspace_id),
        str(connection_id),
    )
    return connection


# Metrics: the sync age and items seen per provider, read on every /metrics scrape.

_SYNC_AGES_SQL = text("SELECT provider, age_seconds, items FROM app.connector_sync_ages()")


async def export_metrics(conn: AsyncConnection) -> None:
    """`tumnis_connector_sync_age_seconds{provider}` (the oldest live connection's time
    since its last good sync, or since it was made) and
    `tumnis_connector_items_total{provider}` (items its syncs have read). Only the
    framework's providers: calendar's and the seed's connections sync in their own modules
    and never set `last_success_at`."""
    rows = [row for row in (await conn.execute(_SYNC_AGES_SQL)).all() if row.provider in _PROVIDERS]
    CONNECTOR_SYNC_AGE.set_all({row.provider: float(row.age_seconds) for row in rows})
    CONNECTOR_ITEMS.set_all({row.provider: float(row.items) for row in rows})


# --- Artifacts: status kept fresh by the modules that read the outside system (P2-13) ---------

_artifacts: Table = _TABLES["artifact"]


class ArtifactOut(BaseModel):
    id: UUID
    connection_id: UUID
    kind: str
    external_id: str
    url: str | None
    state: str | None
    checks: dict[str, Any]
    fetched_at: datetime


def _artifact_out(row: Any) -> ArtifactOut:
    return ArtifactOut.model_validate(row._mapping)


async def upsert_artifact(  # the plan's signature
    ctx: WorkspaceContext,
    *,
    connection_id: UUID,
    kind: str,
    external_id: str,
    url: str | None,
    now: datetime,
    session: AsyncSession | None = None,
) -> ArtifactOut:
    """The artifact for (connection, external id), created with no state (nothing has read
    it yet) or, when it exists, left as it is (a soft-deleted one comes back). The status
    arrives later through `set_artifact_status`."""
    record = ArtifactRecord(
        external_id=external_id, provider_url=url, fetched_at=now, kind=kind, url=url
    )
    async with session_for(ctx, session) as s:
        source = await connection_source(s, connection_id)
        insert = pg_insert(_artifacts).values(
            connection_id=connection_id,
            external_id=external_id,
            provider_url=url,
            fetched_at=now,
            content_hash=content_hash(record),
            source=source,
            kind=kind,
            url=url,
            state=None,
            checks={},
        )
        await s.execute(
            insert.on_conflict_do_update(
                index_elements=[_artifacts.c[c] for c in CANONICAL_KEY],
                set_={"deleted_at": None},
                where=_artifacts.c.deleted_at.is_not(None),
            )
        )
        row = (
            await s.execute(
                select(_artifacts).where(
                    _artifacts.c.connection_id == connection_id,
                    _artifacts.c.external_id == external_id,
                )
            )
        ).one()
    return _artifact_out(row)


async def get_artifacts(
    ctx: WorkspaceContext, ids: Sequence[UUID], *, session: AsyncSession | None = None
) -> list[ArtifactOut]:
    """The live artifacts among `ids`, in the order of `ids`."""
    if not ids:
        return []
    async with session_for(ctx, session) as s:
        rows = (
            await s.execute(
                select(_artifacts).where(
                    _artifacts.c.id.in_(list(ids)), _artifacts.c.deleted_at.is_(None)
                )
            )
        ).all()
    found = {row.id: _artifact_out(row) for row in rows}
    return [found[i] for i in ids if i in found]


async def find_artifacts(
    ctx: WorkspaceContext,
    *,
    kind: str,
    external_ids: Sequence[str],
    session: AsyncSession | None = None,
) -> list[ArtifactOut]:
    """The live artifacts of one kind with these external ids (any connection)."""
    if not external_ids:
        return []
    async with session_for(ctx, session) as s:
        rows = (
            await s.execute(
                select(_artifacts).where(
                    _artifacts.c.kind == kind,
                    _artifacts.c.external_id.in_(list(external_ids)),
                    _artifacts.c.deleted_at.is_(None),
                )
            )
        ).all()
    return [_artifact_out(row) for row in rows]


async def list_artifacts(
    ctx: WorkspaceContext,
    *,
    kind: str,
    open_only: bool = False,
    session: AsyncSession | None = None,
) -> list[ArtifactOut]:
    """The workspace's live artifacts of one kind, oldest read first. `open_only` keeps
    those never read (no state) or still `open`: the ones worth polling."""
    stmt = select(_artifacts).where(_artifacts.c.kind == kind, _artifacts.c.deleted_at.is_(None))
    if open_only:
        stmt = stmt.where(or_(_artifacts.c.state.is_(None), _artifacts.c.state == "open"))
    async with session_for(ctx, session) as s:
        rows = (await s.execute(stmt.order_by(_artifacts.c.fetched_at, _artifacts.c.id))).all()
    return [_artifact_out(row) for row in rows]


async def set_artifact_status(
    ctx: WorkspaceContext,
    artifact_id: UUID,
    *,
    state: str | None,
    checks: Mapping[str, Any],
    fetched_at: datetime,
    session: AsyncSession | None = None,
) -> bool:
    """Stores what the outside system said and when it was read (`fetched_at` moves on
    every read). When the state or the checks differ from what was stored, emits
    `artifact.updated` in the same transaction and returns True; a read that changed
    nothing emits nothing. NotFound for an artifact that is gone."""
    async with session_for(ctx, session) as s:
        row = (
            (
                await s.execute(
                    select(_artifacts)
                    .where(_artifacts.c.id == artifact_id, _artifacts.c.deleted_at.is_(None))
                    .with_for_update()
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise NotFound("artifacts", artifact_id)
        new_checks = dict(checks)
        changed = bool(row["state"] != state or row["checks"] != new_checks)
        values: dict[str, Any] = {"fetched_at": fetched_at}
        if changed:
            record = ArtifactRecord(
                external_id=row["external_id"],
                provider_url=row["provider_url"],
                fetched_at=fetched_at,
                kind=row["kind"],
                url=row["url"],
                state=state,
                checks=new_checks,
            )
            values |= {"state": state, "checks": new_checks, "content_hash": content_hash(record)}
        await s.execute(update(_artifacts).where(_artifacts.c.id == artifact_id).values(**values))
        if changed:
            await emit(
                s,
                ArtifactUpdatedV1(
                    artifact_id=artifact_id,
                    kind=row["kind"],
                    url=row["url"],
                    state=state,
                    checks=new_checks,
                ),
                occurred_at=fetched_at,
            )
    return changed


async def get_raw_payload(
    ctx: WorkspaceContext,
    connection_id: UUID,
    record_type: str,
    external_id: str,
    *,
    session: AsyncSession | None = None,
) -> dict[str, Any] | None:
    """The stored provider JSON of one record (what `store_raw_payloads` keeps), or None."""
    async with session_for(ctx, session) as s:
        payload: dict[str, Any] | None = await s.scalar(
            select(_raw.c.payload).where(
                _raw.c.connection_id == connection_id,
                _raw.c.record_type == record_type,
                _raw.c.external_id == external_id,
                _raw.c.deleted_at.is_(None),
            )
        )
    return payload


async def context_owners(
    ctx: WorkspaceContext,
    *,
    target_type: TargetType,
    target_id: UUID,
    owner_type: OwnerType,
    session: AsyncSession | None = None,
) -> list[UUID]:
    """The owners (tasks, say) whose live context items point at this target."""
    async with session_for(ctx, session) as s:
        owners: Sequence[UUID] = (
            await s.scalars(
                select(_context.c.owner_id)
                .where(
                    _context.c.target_type == target_type,
                    _context.c.target_id == target_id,
                    _context.c.owner_type == owner_type,
                    _context.c.deleted_at.is_(None),
                )
                .order_by(_context.c.created_at, _context.c.id)
            )
        ).all()
        return list(owners)


async def context_targets(
    ctx: WorkspaceContext,
    *,
    owner_type: OwnerType,
    owner_id: UUID,
    target_type: TargetType,
    session: AsyncSession | None = None,
) -> list[UUID]:
    """The record ids of one type an owner's live context items point at, oldest first."""
    async with session_for(ctx, session) as s:
        targets: Sequence[UUID | None] = (
            await s.scalars(
                select(_context.c.target_id)
                .where(
                    _context.c.owner_type == owner_type,
                    _context.c.owner_id == owner_id,
                    _context.c.target_type == target_type,
                    _context.c.target_id.is_not(None),
                    _context.c.deleted_at.is_(None),
                )
                .order_by(_context.c.created_at, _context.c.id)
            )
        ).all()
        return [target for target in targets if target is not None]


# --- purge (P2-18, R-37; P3-09 adds connections, the status and retention) --------------------

PurgeScope = Literal["project", "connection"]  # what `POST /v1/purges` takes
PurgeKind = Literal["retention", "project", "connection"]  # what a `purges` row records
RETENTION_SECTION: Final = "integrations.retention"
PURGED_TEXT: Final = retention.PURGED_TEXT
RetentionSetting = rules.RetentionSetting
LinkRef = retention.LinkRef
Holds = retention.Holds
ProjectHolders = retention.ProjectHolders
register_retention_hold = retention.register_retention_hold
register_project_holders = retention.register_project_holders

register_section(SettingSection(RETENTION_SECTION, RetentionSetting))

_purges: Table = Purge.__table__  # type: ignore[assignment]


class PurgeIn(BaseModel):
    """`POST /v1/purges`: what to purge and why (the reason goes to the audit row).
    P2-18 purges an archived `project`; P3-09 adds `connection`."""

    scope: PurgeScope
    id: UUID
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class PurgeOut(BaseModel):
    scope: PurgeScope
    id: UUID
    status: Literal["accepted"] = "accepted"
    purge_id: UUID | None = None  # P3-09: `GET /v1/purges/{purge_id}` follows it


class PurgeStatusOut(BaseModel):
    """`GET /v1/purges/{purge_id}`: where a purge stands, and what it removed so far."""

    id: UUID
    scope: PurgeKind
    target_id: UUID | None
    reason: str
    status: Literal["queued", "running", "done"]
    counts: dict[str, int]
    created_at: datetime
    finished_at: datetime | None


def retention_purge_id(workspace_id: UUID, scheduled_at: datetime) -> UUID:
    """One retention purge per workspace and scheduled run (a retried start finds it)."""
    return uuid5(workspace_id, f"retention:{scheduled_at.isoformat()}")


async def _new_purge(  # one row's columns
    s: AsyncSession,
    *,
    purge_id: UUID,
    kind: PurgeKind,
    target_id: UUID | None,
    reason: str,
    cutoff: datetime | None = None,
    targets: Mapping[str, list[str]] | None = None,
) -> None:
    """Inserts the purge row. Its counts start at zero: the batches add what they remove
    (the audit row carries what the purge planned)."""
    await s.execute(
        pg_insert(_purges).values(
            id=purge_id,
            scope=kind,
            target_id=target_id,
            reason=reason,
            cutoff=cutoff,
            targets=dict(targets) if targets is not None else None,
            counts=dict(retention.ZERO_COUNTS),
        )
    )


async def _any_connection(s: AsyncSession, connection_id: UUID) -> None:
    """NotFound unless the workspace has, or had, this connection: a disconnected one keeps
    what it synced until it is purged."""
    found = await s.scalar(select(_connections.c.id).where(_connections.c.id == connection_id))
    if found is None:
        raise NotFound("connections", connection_id)


async def purge(s: AsyncSession, body: PurgeIn, *, now: datetime) -> PurgeOut:
    """Purge for good, audited once as `data.purged` in this transaction (the reason, the
    purge's id and the counts it plans); the deletes run in the worker (`purge.requested`
    starts `purge_scope`, workflow `purge:<id>`). Nothing is deleted at the provider.

    - `project`: 409 `not_archived` unless archived. Its records (`retention.project_targets`)
      are snapshotted into the purge first, since what its archive kept elsewhere (the
      agent server's archive, packed folders, blobs) goes meanwhile (`project.purged`
      starts `purge_project_archive`).
    - `connection` (P3-09): its messages, notes and threads with their raw payloads; 404
      for none. The connection itself stays."""
    purge_id = uuid7()
    targets: dict[str, list[str]] | None = None
    if body.scope == "project":
        targets = await retention.project_targets(s, body.id)
        scope = retention.Scope(
            kind="project",
            target_id=body.id,
            targets={t: frozenset(UUID(i) for i in ids) for t, ids in targets.items()},
        )
    else:
        await _any_connection(s, body.id)
        scope = retention.Scope(kind="connection", target_id=body.id)
    counts = await retention.plan(s, scope)
    await _new_purge(
        s,
        purge_id=purge_id,
        kind=body.scope,
        target_id=body.id,
        reason=body.reason,
        targets=targets,
    )
    details = {"purge_id": str(purge_id), "counts": counts}
    if body.scope == "project":
        await projects.purge_project(s, body.id, body.reason, now=now, details=details)
    else:
        await audit.record(
            s,
            "data.purged",
            target=("connection", body.id),
            reason=body.reason,
            details={**details, "scope": "connection"},
            occurred_at=now,
        )
    await emit(s, PurgeRequestedV1(purge_id=purge_id, scope=body.scope), occurred_at=now)
    return PurgeOut(scope=body.scope, id=body.id, purge_id=purge_id)


async def get_purge(ctx: WorkspaceContext, purge_id: UUID) -> PurgeStatusOut:
    """A purge of the caller's workspace; NotFound for any other."""
    async with tenant_session(ctx) as s:
        row = (await s.execute(select(_purges).where(_purges.c.id == purge_id))).first()
    if row is None:
        raise NotFound("purges", purge_id)
    return PurgeStatusOut(
        id=row.id,
        scope=row.scope,
        target_id=row.target_id,
        reason=row.reason,
        status=row.status,
        counts={**retention.ZERO_COUNTS, **(row.counts or {})},
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


async def retention_setting(ctx: WorkspaceContext) -> RetentionSetting:
    """The workspace's retention setting; the default (keep everything) when never set."""
    found = await get_setting(ctx, RETENTION_SECTION, RetentionSetting)
    return RetentionSetting() if found is None else found.value


async def start_retention_purge(
    ctx: WorkspaceContext, *, scheduled_at: datetime, now: datetime
) -> UUID | None:
    """This scheduled run's retention purge, recorded and audited once (as the system); an
    earlier retention purge that is still unfinished (the caller carries it on, or resumes
    its workflow if that failed; a retried start returns the purge it recorded); or None:
    the setting keeps everything, nothing is past the cutoff, or the run's purge is done."""
    setting = await retention_setting(ctx)
    cutoff = rules.purge_cutoff(now, setting)
    if cutoff is None:
        return None
    purge_id = retention_purge_id(ctx.workspace_id, scheduled_at)
    async with tenant_session(ctx) as s:
        await s.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended('purge:retention:' || :ws, 0))"),
            {"ws": str(ctx.workspace_id)},
        )
        unfinished: UUID | None = await s.scalar(
            select(_purges.c.id).where(_purges.c.scope == "retention", _purges.c.status != "done")
        )
        if unfinished is not None:
            return unfinished
        if await s.scalar(select(_purges.c.id).where(_purges.c.id == purge_id)) is not None:
            return None
        open_task, archived = await retention.holds(s)
        scope = retention.Scope(
            kind="retention", cutoff=cutoff, open_task=open_task, archived=archived
        )
        counts = await retention.plan(s, scope)
        if not any(counts[retention.COUNT_KEYS[t]] for t in retention.ORDER):
            return None
        reason = f"Retention: content older than {setting.days} days"
        await _new_purge(
            s, purge_id=purge_id, kind="retention", target_id=None, reason=reason, cutoff=cutoff
        )
        await audit.record(
            s,
            "data.purged",
            target=("workspace", ctx.workspace_id),
            reason=reason,
            details={
                "scope": "retention",
                "purge_id": str(purge_id),
                "counts": counts,
                "cutoff": cutoff.isoformat(),
            },
            occurred_at=now,
        )
    return purge_id


async def purge_batch(
    ctx: WorkspaceContext, purge_id: UUID, batch_no: int, *, limit: int, now: datetime
) -> int:
    """Batch `batch_no` of the purge, in one transaction (`retention.run_batch`): the
    records removed, -1 when it committed already, 0 when nothing is left."""
    async with tenant_session(ctx) as s:
        return await retention.run_batch(s, purge_id, batch_no, limit=limit, now=now)


async def finish_purge(ctx: WorkspaceContext, purge_id: UUID, *, now: datetime) -> dict[str, int]:
    """The purge is done; its counts."""
    async with tenant_session(ctx) as s:
        return await retention.finish(s, purge_id, now)


# --- Seed writer (the acceptance seed, Scott decision 37) -------------------------------------


async def seed_link(workspace_id: UUID, task_id: UUID, rec: LinkSeed) -> UUID:
    """A seed task's link to a bare URL, as the system actor: outside content, so the link
    and its task are tainted (P2-08)."""
    from tumnis.core.types import SYSTEM_ACTOR  # noqa: PLC0415

    item = await link_context(
        WorkspaceContext(workspace_id, SYSTEM_ACTOR),
        owner_type="task",
        owner_id=task_id,
        target_type="url",
        target_url=rec.url,
        added_by=SYSTEM_ACTOR,
    )
    return item.id


register_seed_writer("link", seed_link)


# Worker callbacks point down the dependency graph (ADR-0001).
TriageKind = triage.Kind
TriageTarget = triage.TriageTarget
Assessment = triage.Assessment
Questions = triage.Questions
triage_targets = triage.triage_targets
process_triage = triage.process_triage
register_assessor = triage.register_assessor
TriageReview = triage.Review
review_triage = triage.review_triage
register_triage_pause = triage.register_triage_pause
register_triage_review = triage.register_triage_review


async def _triage_link(
    s: AsyncSession, ctx: WorkspaceContext, project_id: UUID, kind: TriageKind, item_id: UUID
) -> UUID:
    link = await link_context(
        ctx,
        owner_type="project",
        owner_id=project_id,
        target_type=kind,
        target_id=item_id,
        added_by="system",
        session=s,
    )
    return link.id


triage.register_link(_triage_link)


class ProposalDraft(BaseModel):
    id: UUID
    title: str = Field(min_length=1)
    first_action: str | None = None


class DuplicateHit(BaseModel):
    task_id: UUID
    probability: float


DuplicateCheck = Callable[[ProposalDraft, UUID], Awaitable[list[DuplicateHit]]]
_duplicate_check: list[DuplicateCheck] = []


def register_duplicate_check(check: DuplicateCheck) -> None:
    _duplicate_check[:] = [check]


async def check_duplicates(proposal: ProposalDraft, project_id: UUID) -> list[DuplicateHit]:
    """Worker-only. The decisions module owns the search and provider calls."""
    return await _duplicate_check[0](proposal, project_id)


# --- Reviewable suggestions from a proposal run (P3-07) ------------------------------------

_proposals: Table = Proposal.__table__  # type: ignore[assignment]


class CommitmentSource(BaseModel):
    contact: str | None
    context_ids: list[UUID]
    version: int
    revision: str


async def _commitment_aliases(
    s: AsyncSession, kind: str, target_id: UUID, project_id: UUID, *, lock: bool
) -> list[UUID]:
    """The same canonical item may have both project-owned and task-owned links."""
    c = _context.c
    links = (
        select(c.id, c.owner_type, c.owner_id)
        .where(
            c.target_type == kind,
            c.target_id == target_id,
            c.deleted_at.is_(None),
            c.target_purged_at.is_(None),
        )
        .order_by(c.id)
    )
    ids = []
    for link in await s.execute(links.with_for_update() if lock else links):
        if link.owner_type == "proposal":
            p = _proposals.c
            owner = await s.scalar(
                select(p.project_id).where(p.id == link.owner_id, p.deleted_at.is_(None))
            )
        else:
            owner = await _owner_project(s, link.owner_type, link.owner_id)
        if owner == project_id:
            ids.append(link.id)
    return ids


async def commitment_source(
    s: AsyncSession, context_item_id: UUID, project_id: UUID, *, lock: bool = False
) -> CommitmentSource:
    """Resolve evidence at the time of review. Lock the target before its links
    in the same order as retention. Recheck ownership even on a previously valid id."""
    c = _context.c
    ref = (
        await s.execute(
            select(c.target_type, c.target_id).where(
                c.id == context_item_id,
                c.target_type.in_(("message", "thread", "note")),
                c.deleted_at.is_(None),
                c.target_purged_at.is_(None),
            )
        )
    ).first()
    if ref is None:
        raise NotFound("context_items", context_item_id)
    kind, target_id = ref
    table = _TABLES[kind]
    t = table.c
    cols = [t.version, t.connection_id, t.content_hash]
    if kind == "note":
        cols.append(t.attendees)
    canonical = (
        select(*cols)
        .join(_connections, t.connection_id == _connections.c.id)
        .where(t.id == target_id, t.deleted_at.is_(None), _connections.c.deleted_at.is_(None))
    )
    source = (await s.execute(canonical.with_for_update(of=table) if lock else canonical)).first()
    if source is None:
        raise NotFound("context_items", context_item_id)
    ids = await _commitment_aliases(s, kind, target_id, project_id, lock=lock)
    if context_item_id not in ids:
        raise NotFound("context_items", context_item_id)
    accounts = _connections.c
    own = await s.execute(
        select(accounts.account, accounts.settings["extra"]["mailbox"].astext).where(
            accounts.deleted_at.is_(None),
            or_(accounts.id == source.connection_id, accounts.kind == "email"),
        )
    )
    revision = hashlib.sha256(target_id.bytes + source.content_hash)
    if kind == "note":
        addresses = source.attendees
    else:
        m = _TABLES["message"].c
        messages = (
            select(m.id, m.content_hash, m.from_addr, m.labels)
            .where(
                m.thread_id == target_id if kind == "thread" else m.id == target_id,
                m.connection_id == source.connection_id,
                m.deleted_at.is_(None),
            )
            .order_by(m.id)
        )
        addresses = []
        for msg in await s.execute(messages.with_for_update() if lock else messages):
            if kind == "thread":
                # Editing an older email can leave the parent row untouched.
                # Canonical hashes exclude the sync timestamp.
                revision.update(msg.id.bytes + msg.content_hash)
            if not any(label.lower() in rules.NON_INCOMING for label in msg.labels):
                addresses.append(msg.from_addr)
    return CommitmentSource(
        version=source.version,
        revision=revision.hexdigest(),
        context_ids=ids,
        contact=rules.commitment_contact(addresses, (a for row in own for a in row if a)),
    )


class ProposalFields(BaseModel):
    title: str
    label: Literal["ai", "human", "hybrid"]
    first_action: str
    estimate_minutes: int | None = None
    acceptance_criteria: str | None = None
    due_on: date | None = None


class ProposalLinkUndo(BaseModel):
    """Only the changes made to the existing task by this decision."""

    added: bool
    previous_due_on: date | None
    changed_date: bool


class ProposalOut(ProposalFields):
    id: UUID
    project_id: UUID
    run_id: UUID
    context_item_id: UUID
    source_key: str
    status: str
    duplicate_of_task_id: UUID | None
    duplicate_prob: float | None
    checked_at: datetime | None
    tainted: bool
    accepted_task_id: UUID | None
    accepted_task_version: int | None
    link_undo: ProposalLinkUndo | None = Field(default=None, exclude=True, repr=False)
    decided_by: str | None
    decided_at: datetime | None
    version: int


class InlineContext(BaseModel):
    id: UUID
    title: str
    text: str
    source_key: str
    source_at: datetime | None
    event_id: UUID | None = None
    tainted: bool


async def get_context_item(s: AsyncSession, item_id: UUID) -> InlineContext:
    """Only display canonical text. A purged reference never exposes the old content."""
    texts = await context_item_texts(s, [item_id])
    if not texts:
        raise NotFound("context_items", item_id)
    [content] = texts
    item = (await s.execute(select(_context).where(_context.c.id == item_id))).one()
    key = f"{item.target_type}:{item.target_id or item.id}"
    title = content.text.partition("\n")[0][:500]
    at = None
    event_id = None
    if item.target_purged_at is None and item.target_type in {"thread", "message", "note"}:
        t = _TABLES[item.target_type].c
        when = {"thread": "last_message_at", "message": "sent_at", "note": "start_at"}
        parent_field = {"message": "thread_id", "note": "event_id", "thread": "id"}[
            item.target_type
        ]
        row = (
            await s.execute(
                select(
                    t.title if item.target_type == "note" else t.subject,
                    t[when[item.target_type]],
                    t[parent_field],
                ).where(t.id == item.target_id, t.deleted_at.is_(None))
            )
        ).first()
        if row is not None:
            title, at, parent = row
            if item.target_type == "message" and parent is not None:
                key = f"thread:{parent}"
            elif item.target_type == "note":
                event_id = parent
    return InlineContext(
        id=item_id,
        title=title or "Untitled",
        text=content.text,
        source_key=key,
        source_at=at,
        event_id=event_id,
        tainted=content.tainted,
    )


async def get_proposal(s: AsyncSession, proposal_id: UUID, *, lock: bool = False) -> ProposalOut:
    p = _proposals.c
    stmt = select(_proposals).where(p.id == proposal_id, p.deleted_at.is_(None))
    row = (await s.execute(stmt.with_for_update() if lock else stmt)).mappings().first()
    if row is None:
        raise NotFound("proposals", proposal_id)
    return ProposalOut.model_validate(row)


async def proposals_for_source(s: AsyncSession, source_key: str) -> list[ProposalOut]:
    p = _proposals.c
    rows = (
        await s.execute(
            select(_proposals)
            .where(p.source_key == source_key, p.deleted_at.is_(None))
            .order_by(p.id)
        )
    ).mappings()
    return [ProposalOut.model_validate(r) for r in rows]


async def create_proposal(
    s: AsyncSession,
    fields: ProposalFields,
    *,
    run_id: UUID,
    project_id: UUID,
    context_item_id: UUID,
    now: datetime,
) -> tuple[ProposalOut, bool]:
    """Save the draft and its durable worker request together. Replays consume no run quota."""
    source = await get_context_item(s, context_item_id)
    if not source.tainted or source.source_key.partition(":")[0] not in {
        "thread",
        "message",
        "note",
    }:
        raise ProblemError(422, "context_item_required", "Link the original message or meeting")
    p = _proposals.c
    result = await s.execute(
        pg_insert(_proposals)
        .values(
            **fields.model_dump(),
            run_title=fields.title,
            run_id=run_id,
            project_id=project_id,
            context_item_id=context_item_id,
            source_key=source.source_key,
            tainted=True,
        )
        .on_conflict_do_nothing(index_elements=[p.workspace_id, p.run_id, p.run_title])
        .returning(*p)
    )
    row = result.mappings().first()
    if row is None:
        existing = (
            (
                await s.execute(
                    select(_proposals).where(
                        p.run_id == run_id,
                        p.run_title == fields.title,
                        p.project_id == project_id,
                        p.context_item_id == context_item_id,
                    )
                )
            )
            .mappings()
            .one()
        )
        return ProposalOut.model_validate(existing), False
    posted = ProposalOut.model_validate(row)
    await emit(s, ProposalPostedV1(proposal_id=posted.id, project_id=project_id), occurred_at=now)
    return posted, True


async def record_duplicate_check(
    s: AsyncSession,
    proposal_id: UUID,
    hit: DuplicateHit | None,
    *,
    title_match: UUID | None = None,
    now: datetime,
) -> ProposalOut | None:
    """Claim the right to publish the review in this transaction, even on redelivery."""
    proposal = await get_proposal(s, proposal_id, lock=True)
    if proposal.checked_at is not None:
        return None
    row = await update_versioned(
        s,
        _proposals,
        proposal_id,
        proposal.version,
        {
            "checked_at": now,
            "duplicate_of_task_id": hit.task_id if hit else title_match,
            "duplicate_prob": hit.probability if hit else None,
        },
    )
    return ProposalOut.model_validate(row)


async def decide_proposal(
    s: AsyncSession,
    proposal: ProposalOut,
    *,
    action: str,
    actor: str,
    now: datetime,
    fields: ProposalFields,
    task_id: UUID | None,
    task_version: int | None,
    link_undo: ProposalLinkUndo | None = None,
) -> None:
    """Commit the decision alongside the review row and, on acceptance, the new task."""
    status = rules.proposal_status(
        proposal.status,
        action,
        actor.partition(":")[0],
        duplicate=proposal.duplicate_of_task_id is not None,
    )
    if not actor.startswith("user:"):
        raise ProblemError(403, "session_required", "Only a person can review suggestions")
    if proposal.status not in {"pending", "snoozed"} or (status == "accepted") != (
        task_id is not None
    ):
        raise ProblemError(409, "already_decided", "This proposal is no longer open")
    await update_versioned(
        s,
        _proposals,
        proposal.id,
        proposal.version,
        {
            **fields.model_dump(),
            "status": status,
            "accepted_task_id": task_id,
            "accepted_task_version": task_version,
            "link_undo": link_undo.model_dump(mode="json") if link_undo is not None else None,
            "decided_by": actor,
            "decided_at": now,
        },
    )


async def reopen_proposal(
    s: AsyncSession, proposal: ProposalOut, *, original: ProposalFields, actor: str
) -> None:
    if not actor.startswith("user:") or proposal.decided_by != actor:
        raise ProblemError(403, "not_your_decision", "Only your own decisions can be undone")
    await update_versioned(
        s,
        _proposals,
        proposal.id,
        proposal.version,
        {
            **original.model_dump(),
            "status": "pending",
            "accepted_task_id": None,
            "accepted_task_version": None,
            "link_undo": None,
            "decided_by": None,
            "decided_at": None,
        },
    )


async def seed_proposal_source(
    s: AsyncSession,
    ctx: WorkspaceContext,
    *,
    project_id: UUID | None,
    title: str,
    meeting: bool,
    now: datetime,
) -> str:
    """Acceptance fixture only. Run synthetic provider data through the canonical mappers."""
    ref = str(uuid7())
    account = "me@example.com"
    if meeting:
        connector = connector_for("granola")
        raw = RawItem(
            record_type="note",
            external_id=ref,
            fetched_at=now,
            payload={
                "id": ref,
                "title": title,
                "summary": "Confirm the pricing, timeline and design review.",
                "start_at": (now - timedelta(minutes=30)).isoformat(),
                "end_at": now.isoformat(),
                "attendees": [{"email": "jo@example.org"}],
            },
        )
    else:
        connector = connector_for("inbox_zero")
        raw = RawItem(
            record_type="thread",
            external_id=f"box:{ref}",
            fetched_at=now,
            payload={
                "threadId": ref,
                "emailAccount": {"id": "box", "email": account, "provider": "google"},
                "messages": [
                    {
                        "threadId": ref,
                        "messageId": ref,
                        "date": now.isoformat(),
                        "from": "jo@example.org",
                        "to": account,
                        "subject": title,
                        "content": "Could you send the artwork and share the launch date?",
                    }
                ],
            },
        )
    connection = await seed_connection(s, connector.kind, connector.provider, account)
    result = await ingest_page(
        ctx,
        connection,
        connector,
        SyncPage(items=[raw], next_cursor=None, has_more=False),
        session=s,
    )
    table = _TABLES[raw.record_type]
    target = (
        await s.execute(
            select(table.c.id, table.c.version).where(table.c.id.in_(result.changed_ids))
        )
    ).one()
    version = str(target.version)
    if not meeting:
        m = _TABLES["message"].c
        msg = (await s.execute(select(m.id, m.version).where(m.thread_id == target.id))).one()
        version = f"{msg.id}.{msg.version}"
    row = TriageItem(
        item_type=raw.record_type,
        item_id=target.id,
        content_version=version,
        project_id=project_id,
        route="proposal_run" if project_id else "review_project",
        actionable_prob=0.98,
        actionable_yes=0.85,
        actionable_no=0.15,
        provider="fake",
        outgoing=False,
        decided_at=now,
    )
    s.add(row)
    await s.flush()
    await triage.publish_seed(s, ctx, row)
    return f"{raw.record_type}:{target.id}"
