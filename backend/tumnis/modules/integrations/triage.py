"""Worker-side communication triage. Keep the queue and outbox free of message text."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tumnis.core import tenancy
from tumnis.core.clock import Clock
from tumnis.core.errors import ProblemError
from tumnis.core.outbox import emit
from tumnis.core.tenancy import WorkspaceContext, tenant_session
from tumnis.core.versioning import NotFound
from tumnis.modules.integrations import rules
from tumnis.modules.integrations.models import (
    Connection,
    Message,
    Note,
    Person,
    RawPayload,
    Thread,
    TriageItem,
)
from tumnis.modules.integrations.payloads import ProposalRequestedV1
from tumnis.modules.projects import api as projects

Kind = Literal["message", "thread", "note"]
KindAdapter: TypeAdapter[Kind] = TypeAdapter(Kind)


@dataclass(frozen=True)
class TriageTarget:
    item_type: Kind
    item_id: UUID
    content_version: str


async def triage_targets(ctx: WorkspaceContext, ids: Sequence[UUID]) -> list[TriageTarget]:
    """Resolve a whole page in two reads. An edit to an older reply reuses the
    job ID of the newest one. Message IDs also distinguish replies at version 1."""
    if not ids:
        return []
    async with tenant_session(ctx) as s:
        out = [
            TriageTarget("note", n.id, str(n.version))
            for n in await s.execute(select(Note.id, Note.version).where(Note.id.in_(ids)))
        ]
        parents = select(Message.thread_id).where(
            Message.id.in_(ids), Message.thread_id.is_not(None)
        )
        owner = func.coalesce(Message.thread_id, Message.id)
        ranked = (
            select(
                Message.id,
                Message.version,
                Message.thread_id,
                func.row_number()
                .over(
                    partition_by=owner,
                    order_by=(Message.sent_at.desc().nulls_last(), Message.id.desc()),
                )
                .label("rank"),
            )
            .where(
                Message.deleted_at.is_(None),
                Message.id.in_(ids) | Message.thread_id.in_(ids) | Message.thread_id.in_(parents),
            )
            .subquery()
        )
        for m in await s.execute(select(ranked).where(ranked.c.rank == 1)):
            if m.thread_id:
                out.append(TriageTarget("thread", m.thread_id, f"{m.id}.{m.version}"))
            else:
                out.append(TriageTarget("message", m.id, str(m.version)))
        return out


@dataclass(frozen=True)
class Source:
    item: rules.CanonicalItem
    subject_id: UUID
    outgoing: bool = False
    key: bytes | None = None


async def _source(s: AsyncSession, t: TriageTarget) -> Source | None:  # noqa: PLR0911  # stale, missing or disconnected
    """Re-read at execution. A delayed job cannot claim a newer revision."""
    if t.item_type == "note":
        n = await s.get(Note, t.item_id)
        if n is None or n.deleted_at or str(n.version) != t.content_version:
            return None
        c = await s.get(Connection, n.connection_id)
        if c is None or c.deleted_at or c.status in ("disabled", "pending_auth"):
            return None
        if c.provider == "granola" and (
            not c.consent_ack_at or c.consent_version != rules.GRANOLA_NOTICE_VERSION
        ):
            return None
        body = (n.body_text or "").partition("## Private notes")[0].strip()
        return Source(
            rules.CanonicalItem(
                kind="note",
                subject=n.title,
                participants=tuple(a for a in n.attendees if isinstance(a, str)),
                body=body,
            ),
            n.id,
        )

    thread = None
    if t.item_type == "thread":
        thread = await s.get(Thread, t.item_id)
        if thread is None or thread.deleted_at:
            return None
        m = await s.scalar(
            select(Message)
            .where(Message.thread_id == t.item_id, Message.deleted_at.is_(None))
            .order_by(Message.sent_at.desc().nulls_last(), Message.id.desc())
            .limit(1)
        )
        if m is None or f"{m.id}.{m.version}" != t.content_version:
            return None
    else:
        m = await s.get(Message, t.item_id)
        if m is None or m.deleted_at or str(m.version) != t.content_version:
            return None
    c = await s.get(Connection, m.connection_id)
    if c is None or c.deleted_at or c.status in ("disabled", "pending_auth"):
        return None
    return await _message_source(s, c, m, thread)


async def _message_source(
    s: AsyncSession, c: Connection, m: Message, thread: Thread | None
) -> Source | None:
    participants = [*(thread.participants if thread else ()), *m.to_addrs]
    channel = None
    if c.kind == "chat" and c.provider == "discord":
        if not m.labels or not m.labels[0].startswith("discord:"):
            return None
        channel = m.labels[0].removeprefix("discord:")
        name = m.from_addr
    else:
        name = await s.scalar(
            select(Person.display_name).where(
                Person.connection_id == c.id,
                Person.primary_email == m.from_addr,
                Person.deleted_at.is_(None),
            )
        )
    item = rules.CanonicalItem(
        kind=c.kind,
        channel=channel,
        sender_email=None if channel else m.from_addr,
        sender_name=name,
        subject=m.subject,
        thread_subject=thread.subject if thread else None,
        participants=tuple(dict.fromkeys(a for a in participants if isinstance(a, str))),
        body=m.body_text or "",
    )
    sent = "sent" in {label.casefold() for label in m.labels}
    key = None
    if c.kind == "email":
        if m.from_addr and not sent:
            accounts = await s.execute(
                select(Connection.account, Connection.settings).where(
                    Connection.kind == "email", Connection.deleted_at.is_(None)
                )
            )
            sent = any(
                m.from_addr.casefold()
                in {
                    account.casefold(),
                    str(settings.get("extra", {}).get("mailbox", "")).casefold(),
                }
                for account, settings in accounts
            )
        # The compact provider response already carries its mailbox-independent
        # logical key. A missing raw row falls back to the canonical fields.
        raw = await s.get(RawPayload, m.raw_payload_id) if m.raw_payload_id else None
        identity = None
        if raw and c.provider == "inbox_zero":
            for msg in raw.payload.get("messages", []):
                if m.external_id == f"{raw.payload['emailAccount']['id']}:{msg['messageId']}":
                    identity = msg.get("messageKey") or msg.get("internetMessageId")
                    break
        if not identity and m.from_addr and m.sent_at:
            identity = (
                f"{m.from_addr.casefold()}|{m.sent_at.isoformat()}|{m.subject}|{item.body[:200]}"
            )
        if identity:
            key = sha256(str(identity).encode()).digest()
    return Source(item, m.id, sent, key)


@dataclass(frozen=True)
class Assessment:
    project_id: UUID | None = None
    confidence: float | None = None
    threshold: float = 1
    probability: float | None = None
    yes: float = 1
    no: float = 0
    provider: str = "none"
    match_id: UUID | None = None
    action_id: UUID | None = None


@dataclass(frozen=True)
class Questions:
    source: Source
    options: list[rules.ProjectLite]
    local_hint: UUID | None

    def matching(self) -> dict[str, object]:
        return {
            **rules.match_inputs(self.source.item),
            "projects": [p.option() for p in self.options],
        }

    def actionability(self) -> dict[str, object]:
        return rules.actionability_inputs(self.source.item)


Assess = Callable[[Questions, Clock], Awaitable[Assessment]]
_assess: list[Assess] = []


def register_assessor(assess: Assess) -> None:
    _assess[:] = [assess]


Link = Callable[[AsyncSession, WorkspaceContext, UUID, Kind, UUID], Awaitable[UUID]]
_link: list[Link] = []


def register_link(link: Link) -> None:
    _link[:] = [link]


async def _apply(s: AsyncSession, ctx: WorkspaceContext, row: TriageItem) -> None:
    if row.project_id is None:
        return
    link = await _link[0](
        s, ctx, row.project_id, KindAdapter.validate_python(row.item_type), row.item_id
    )
    if row.route == rules.TriageRoute.proposal_run and row.duplicate_of is None:
        await emit(
            s,
            ProposalRequestedV1(triage_id=row.id, project_id=row.project_id, context_item_id=link),
            occurred_at=row.decided_at,
        )


async def _reuse(
    s: AsyncSession, ctx: WorkspaceContext, t: TriageTarget, source: Source
) -> str | None:
    # A row lock alone cannot protect a key that has never been inserted.
    # Serialize first arrivals as well. The transaction releases the lock on
    # rollback (including process death). Unique indexes are the final guard.
    key = source.key or t.item_id.bytes
    lock = sha256(ctx.workspace_id.bytes + key).digest()[:8]
    await s.execute(select(func.pg_advisory_xact_lock(int.from_bytes(lock, signed=True))))
    prior = await s.scalar(
        select(TriageItem).where(
            TriageItem.item_type == t.item_type,
            TriageItem.item_id == t.item_id,
            TriageItem.content_version == t.content_version,
        )
    )
    if prior is not None:
        return rules.TriageRoute.duplicate_item if prior.duplicate_of else prior.route
    if source.key is None:
        return None
    first = await s.scalar(
        select(TriageItem)
        .where(TriageItem.message_key == source.key, TriageItem.duplicate_of.is_(None))
        .with_for_update()
    )
    if first is None:
        return None
    copy = TriageItem(
        item_type=t.item_type,
        item_id=t.item_id,
        content_version=t.content_version,
        duplicate_of=first.id,
        project_id=first.project_id,
        message_key=source.key,
        route=first.route,
        match_conf=first.match_conf,
        actionable_prob=first.actionable_prob,
        provider=first.provider,
        outgoing=source.outgoing,
        decided_at=first.decided_at,
        reviewed_by=first.reviewed_by,
    )
    s.add(copy)
    await s.flush()
    await _apply(s, ctx, copy)
    return rules.TriageRoute.duplicate_item


async def process_triage(ctx: WorkspaceContext, t: TriageTarget, clock: Clock) -> str:
    async with tenant_session(ctx) as s:
        source = await _source(s, t)
        if source is None:
            return rules.TriageRoute.skip
        previous = await _reuse(s, ctx, t, source)
        if previous is not None:
            return previous
        directory = [
            rules.ProjectLite(**p.model_dump()) for p in await projects.matching_projects(s)
        ]
        hint = rules.local_only_hint(source.item, directory)
        options = rules.match_options(source.item, directory, local=hint is not None)
        a = await _assess[0](Questions(source, options, hint), clock)
        if await _source(s, t) != source:
            return rules.TriageRoute.skip
        match = (
            rules.ProjectMatch(str(a.project_id), a.confidence)
            if a.project_id and a.confidence is not None
            else None
        )
        archived = (
            a.project_id is not None and a.project_id not in await projects.active_project_ids(s)
        )
        paused = a.project_id is not None and await _paused[0](s, a.project_id)
        route = rules.route_item(
            rules.TriageInputs(
                already_triaged_route=None,
                deleted=False,
                match=match,
                match_threshold=a.threshold,
                project_archived=archived,
                project_paused=paused,
                actionable=a.probability,
                actionable_threshold=a.yes,
                from_self_only=source.outgoing,
                no_threshold=a.no,
            )
        )
        row = TriageItem(
            item_type=t.item_type,
            item_id=t.item_id,
            content_version=t.content_version,
            message_key=source.key,
            project_id=a.project_id,
            route=route,
            match_conf=a.confidence,
            actionable_prob=a.probability,
            actionable_yes=a.yes,
            actionable_no=a.no,
            provider=a.provider,
            action_decision_id=a.action_id,
            outgoing=source.outgoing,
            decided_at=clock.now(),
        )
        s.add(row)
        await s.flush()
        await _apply(s, ctx, row)
        await _queue(s, t, row, source, a.match_id, paused=paused)
        return route


@dataclass(frozen=True)
class Review:
    target: TriageTarget
    triage_id: UUID
    project_id: UUID | None
    kind: str | None
    subject: str
    sender: str | None
    decision_id: UUID | None
    at: datetime
    paused: bool


PauseCheck = Callable[[AsyncSession, UUID], Awaitable[bool]]
ReviewSink = Callable[[AsyncSession, Review], Awaitable[None]]
_paused: list[PauseCheck] = []
_review: list[ReviewSink] = []


def register_triage_pause(check: PauseCheck) -> None:
    _paused[:] = [check]


def register_triage_review(sink: ReviewSink) -> None:
    _review[:] = [sink]


async def _queue(
    s: AsyncSession,
    t: TriageTarget,
    row: TriageItem,
    source: Source,
    match_id: UUID | None,
    *,
    paused: bool,
) -> None:
    kind = {
        rules.TriageRoute.review_project: "project_match",
        rules.TriageRoute.review_actionable: "actionability_check",
    }.get(rules.TriageRoute(row.route))
    await _review[0](
        s,
        Review(
            t,
            row.id,
            row.project_id,
            kind,
            (source.item.subject or "Untitled")[:300],
            source.item.sender_email or source.item.sender_name,
            match_id if kind == "project_match" else row.action_decision_id,
            row.decided_at,
            paused,
        ),
    )


async def review_triage(
    s: AsyncSession,
    triage_id: UUID,
    *,
    action: str,
    project_id: UUID | None,
    actor: str,
    now: datetime,
) -> None:
    """Only local state changes in this API transaction. A project answer
    reuses the logged request assessment or asks the human when inconclusive."""
    ctx = tenancy.current()
    if ctx is None:
        raise RuntimeError("triage review outside a workspace")
    row = await s.get(TriageItem, triage_id, with_for_update=True)
    if row is None or row.route not in ("review_project", "review_actionable"):
        raise ProblemError(409, "triage_closed", "This item has already been reviewed.")
    t = TriageTarget(KindAdapter.validate_python(row.item_type), row.item_id, row.content_version)
    source = await _source(s, t)
    if source is None and action != "reject":
        raise ProblemError(409, "triage_stale", "This communication changed or was removed.")
    row.reviewed_by = actor
    row.decided_at = now
    if action == "reject":
        row.route = rules.TriageRoute.context_only
        await _update_copies(s, ctx, row)
        return
    if project_id is not None:
        row.project_id = project_id
    if row.project_id is None or row.project_id not in await projects.active_project_ids(s):
        raise ProblemError(422, "invalid_project", "Choose an active project.")
    paused = await _paused[0](s, row.project_id)
    if paused and action == "accept":
        raise ProblemError(409, "agents_paused", "Resume the project before requesting a proposal.")
    row.route = rules.route_item(
        rules.TriageInputs(
            already_triaged_route=None,
            deleted=False,
            match=rules.ProjectMatch(str(row.project_id), 1),
            match_threshold=1,
            project_archived=False,
            project_paused=paused,
            actionable=1 if action == "accept" else row.actionable_prob,
            actionable_threshold=row.actionable_yes if row.actionable_yes is not None else 1,
            from_self_only=row.outgoing,
            no_threshold=row.actionable_no,
        )
    )
    await _apply(s, ctx, row)
    await _update_copies(s, ctx, row)
    if row.route == rules.TriageRoute.review_actionable and source:
        await _queue(s, t, row, source, None, paused=paused)


async def _update_copies(s: AsyncSession, ctx: WorkspaceContext, row: TriageItem) -> None:
    for copy in await s.scalars(select(TriageItem).where(TriageItem.duplicate_of == row.id)):
        copy.project_id = row.project_id
        copy.reviewed_by = row.reviewed_by
        copy.route = row.route
        copy.decided_at = row.decided_at
        await _apply(s, ctx, copy)


async def publish_seed(s: AsyncSession, ctx: WorkspaceContext, row: TriageItem) -> None:
    """Start at the same handoff as a completed assessment in the acceptance seed."""
    await _apply(s, ctx, row)
    if row.project_id is None:
        target = TriageTarget(
            KindAdapter.validate_python(row.item_type), row.item_id, row.content_version
        )
        source = await _source(s, target)
        if source is None:
            raise NotFound("triage_items", row.id)
        await _queue(s, target, row, source, None, paused=False)
