"""Live updates (P0-22, ADR-0004, R-05): committed changes reach the browsers of their
workspace as `{entity, id}` over `/ws`, never data, so every byte still comes through the
API and row-level security on the refetch.

Writers mark changed rows with `mark_changed(session, entity, id)`, or declare
`__live_entity__ = "<entity>"` on an ORM model (an `after_flush` hook marks new, changed and
deleted instances). Just before the transaction commits, a `before_commit` hook sends one
`pg_notify('tumnis_live', '{"ws": ..., "entity": ..., "id": ...}')` per marked row (the
workspace comes from the transaction's own context); NOTIFY is delivered at commit, so a
rollback tells nobody. Payloads are about 120 bytes, far under Postgres's 8,000.

Each api process runs one `LiveHub`: LISTEN on the direct URL (never PgBouncer), fanning
each notification out to the sockets of its workspace. After a lost connection it closes
every socket (1012), so browsers reconnect and refetch what they missed.
"""

import asyncio
import contextlib
import json
import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Final, Literal
from urllib.parse import urlsplit
from uuid import UUID

import anyio
import psycopg
from fastapi import WebSocket
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, UOWTransaction
from starlette.websockets import WebSocketDisconnect

from tumnis.core.cache import libpq_url
from tumnis.core.principal import Principal

LIVE_CHANNEL: Final = "tumnis_live"
LIVE_ATTR: Final = "__live_entity__"
PING_S: Final = 25.0  # keeps idle sockets open through proxies (plan default)
POLL_S: Final = 1.0
RETRY_S: Final = 1.0
RETRY_MAX_S: Final = 30.0
QUEUE_MAX: Final = 1000
POLICY_VIOLATION: Final = 1008
SERVICE_RESTART: Final = 1012
# Who may listen: people signed in, and unrestricted workspace API keys holding `tasks:read`.
LIVE_KINDS: Final = frozenset({"session", "api_key"})
LIVE_READ_SCOPES: Final = frozenset({"tasks:read"})
_WS_TO_HTTP: Final = {"ws": "http", "wss": "https", "http": "http", "https": "https"}

_MARKS: Final = "tumnis_live_marks"
_REVOKES: Final = "tumnis_live_revokes"
_NOTIFY_BATCH = text(
    "SELECT pg_notify(:channel, json_build_object("
    "'ws', current_setting('app.workspace_id', true), "
    "'entity', m.entity, 'id', m.row_id)::text) "
    "FROM unnest(CAST(:entities AS text[]), CAST(:ids AS text[])) AS m(entity, row_id)"
)
_REVOKE_NOTIFY = text(
    "SELECT pg_notify(:channel, json_build_object("
    "'ws', COALESCE(CAST(:ws AS text), current_setting('app.workspace_id', true)), "
    "'revoke', CAST(:kind AS text), 'id', CAST(:id AS text))::text)"
)
_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LiveMessage:
    entity: str
    id: str


_Queue = asyncio.Queue[LiveMessage]
RESYNC: Final = LiveMessage("", "")  # the hub lost notifications: close, the client refetches
REVOKED: Final = LiveMessage("__revoked__", "")  # session/key revoked: close with 1008


@dataclass(frozen=True)
class _Subscription:
    queue: _Queue
    loop: asyncio.AbstractEventLoop
    kind: str | None = None
    credential_id: UUID | None = None
    subject_id: UUID | None = None


# --- Writers --------------------------------------------------------------------------------


def mark_changed(session: AsyncSession | Session, entity: str, id: UUID) -> None:
    """Announce `entity`/`id` to the workspace's browsers when this transaction commits."""
    sync = session.sync_session if isinstance(session, AsyncSession) else session
    sync.info.setdefault(_MARKS, set()).add((entity, str(id)))


def revoke_live(
    session: AsyncSession | Session,
    kind: Literal["session", "api_key", "user"],
    target_id: UUID,
    *,
    workspace_id: UUID | None = None,
) -> None:
    """Disconnect open `/ws` sockets owned by a revoked session, API key, or user when
    this transaction commits (#217)."""
    sync = session.sync_session if isinstance(session, AsyncSession) else session
    ws_str = "" if workspace_id is None else str(workspace_id)
    sync.info.setdefault(_REVOKES, set()).add((kind, str(target_id), ws_str))


@event.listens_for(Session, "after_flush")
def _mark_models(session: Session, _flush: UOWTransaction) -> None:
    for obj in (*session.new, *session.dirty, *session.deleted):
        entity = getattr(type(obj), LIVE_ATTR, None)
        row_id = getattr(obj, "id", None)
        if isinstance(entity, str) and row_id is not None:
            mark_changed(session, entity, row_id)


@event.listens_for(Session, "before_commit")
def _emit_marked(session: Session) -> None:
    marks: set[tuple[str, str]] | None = session.info.pop(_MARKS, None)
    revokes: set[tuple[str, str, str]] | None = session.info.pop(_REVOKES, None)
    if not marks and not revokes:
        return
    connection = session.connection()
    if marks:
        ordered = sorted(marks)
        connection.execute(
            _NOTIFY_BATCH,
            {
                "channel": LIVE_CHANNEL,
                "entities": [entity for entity, _ in ordered],
                "ids": [row_id for _, row_id in ordered],
            },
        )
    for kind, target_id, ws_str in sorted(revokes or ()):
        connection.execute(
            _REVOKE_NOTIFY,
            {"channel": LIVE_CHANNEL, "ws": ws_str or None, "kind": kind, "id": target_id},
        )


@event.listens_for(Session, "after_rollback")
def _drop_marks(session: Session) -> None:
    session.info.pop(_MARKS, None)
    session.info.pop(_REVOKES, None)


# --- The hub -------------------------------------------------------------------------------


class LiveHub:
    """LISTEN tumnis_live and fan out to the subscribed sockets of each workspace."""

    def __init__(self, url: str) -> None:
        self._dsn = libpq_url(url)
        # Each queue with the event loop of the socket reading it: delivery goes through
        # call_soon_threadsafe, so a socket served on another loop (tests) is safe too.
        self._subscribers: defaultdict[UUID, dict[_Queue, _Subscription]] = defaultdict(dict)
        self.listening = False

    def subscribe(
        self,
        workspace_id: UUID,
        *,
        principal_kind: str | None = None,
        credential_id: UUID | None = None,
        subject_id: UUID | None = None,
    ) -> _Queue:
        queue: _Queue = asyncio.Queue(QUEUE_MAX)
        self._subscribers[workspace_id][queue] = _Subscription(
            queue=queue,
            loop=asyncio.get_running_loop(),
            kind=principal_kind,
            credential_id=credential_id,
            subject_id=subject_id,
        )
        return queue

    def unsubscribe(self, workspace_id: UUID, queue: _Queue) -> None:
        queues = self._subscribers.get(workspace_id)
        if queues is not None:
            queues.pop(queue, None)
            if not queues:
                del self._subscribers[workspace_id]

    @staticmethod
    def _put(queue: _Queue, message: LiveMessage) -> None:
        try:
            queue.put_nowait(message)
        except asyncio.QueueFull:
            # Drain stale backlog and enqueue RESYNC so a slow client closes with 1012
            # and refetches instead of silently dropping RESYNC or updates (#234).
            while not queue.empty():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(RESYNC)

    def _deliver(self, queue: _Queue, loop: asyncio.AbstractEventLoop, msg: LiveMessage) -> None:
        with contextlib.suppress(RuntimeError):  # that socket's loop has closed
            loop.call_soon_threadsafe(self._put, queue, msg)

    def _matches_revoke(self, sub: _Subscription, kind: str, target_id: UUID) -> bool:
        if kind == "session":
            return sub.kind == "session" and sub.credential_id == target_id
        if kind == "api_key":
            return sub.kind == "api_key" and sub.credential_id == target_id
        if kind == "user":
            return sub.kind == "session" and sub.subject_id == target_id
        return False

    def dispatch(self, payload: str) -> None:
        body: Any = None
        try:
            body = json.loads(payload)
            workspace_id = UUID(body["ws"])
            if "revoke" in body:
                revoke_kind = str(body["revoke"])
                target_id = UUID(body["id"])
                for sub in tuple(self._subscribers.get(workspace_id, {}).values()):
                    if self._matches_revoke(sub, revoke_kind, target_id):
                        self._deliver(sub.queue, sub.loop, REVOKED)
                return
            message = LiveMessage(str(body["entity"]), str(body["id"]))
        except (ValueError, KeyError, TypeError):
            if isinstance(body, dict) and "revoke" in body:
                _log.warning("dropped live revocation payload without valid workspace/id")
            return  # no workspace in context, or not ours
        for sub in tuple(self._subscribers.get(workspace_id, {}).values()):
            self._deliver(sub.queue, sub.loop, message)

    def _resync_all(self) -> None:
        for subs in tuple(self._subscribers.values()):
            for sub in tuple(subs.values()):
                self._deliver(sub.queue, sub.loop, RESYNC)

    async def run(self, stop: asyncio.Event) -> None:
        delay = RETRY_S
        while not stop.is_set():
            try:
                async with await psycopg.AsyncConnection.connect(
                    self._dsn, autocommit=True
                ) as conn:
                    # nosemgrep: tumnis-sql-fstring  # LIVE_CHANNEL is a module constant
                    await conn.execute(f"LISTEN {LIVE_CHANNEL}")
                    self.listening = True
                    delay = RETRY_S
                    while not stop.is_set():
                        async for notify in conn.notifies(timeout=POLL_S):
                            self.dispatch(notify.payload)
            except (psycopg.OperationalError, OSError):
                _log.warning("live hub lost its connection; retrying")
            if self.listening:
                self.listening = False
                self._resync_all()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), delay)
            delay = min(delay * 2, RETRY_MAX_S)


# --- The socket ----------------------------------------------------------------------------


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def origin_allowed(
    origin: str | None,
    host: str | None,
    public_base_url: str | None,
    *,
    scheme: str | None = None,
) -> bool:
    """Browsers send cookies on cross-site WebSocket handshakes, so the Origin must be this
    app: PUBLIC_BASE_URL's origin, else the same scheme and host the handshake was sent to."""
    if not origin:
        return False
    given = origin.lower().rstrip("/")
    parsed = urlsplit(given)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    if public_base_url:
        return given == _origin(public_base_url)
    if not host or parsed.netloc != host.lower():
        return False
    if scheme is not None:
        expected = _WS_TO_HTTP.get(scheme.lower())
        if expected is None or parsed.scheme != expected:
            return False
    return True


def _principal_allowed(principal: object) -> bool:
    if (
        not isinstance(principal, Principal)
        or principal.anonymous
        or principal.workspace_id is None
        or principal.kind not in LIVE_KINDS
        or principal.project_ids is not None
    ):
        return False
    return not (principal.kind == "api_key" and not (principal.scopes & LIVE_READ_SCOPES))


async def live_socket(websocket: WebSocket) -> None:
    """`WS /ws` (mounted by create_app). 1. Origin (scheme + host) must match this app,
    2. a session or unrestricted read-scoped workspace API key must be signed in, else 1008;
    3. accept, then forward `{entity, id}` for this workspace only, closing on revocation
    or ping every 25 s."""
    settings = getattr(websocket.app.state, "settings", None)
    public_base_url = getattr(settings, "public_base_url", None)
    if not origin_allowed(
        websocket.headers.get("origin"),
        websocket.headers.get("host"),
        public_base_url,
        scheme=websocket.url.scheme,
    ):
        await websocket.close(code=POLICY_VIOLATION)
        return
    principal = getattr(websocket.state, "principal", None)
    if not _principal_allowed(principal):
        await websocket.close(code=POLICY_VIOLATION)
        return
    assert isinstance(principal, Principal)  # noqa: S101
    assert principal.workspace_id is not None  # noqa: S101
    hub: LiveHub = websocket.app.state.live_hub
    credential_id = principal.session_id if principal.kind == "session" else principal.subject_id
    queue = hub.subscribe(
        principal.workspace_id,
        principal_kind=principal.kind,
        credential_id=credential_id,
        subject_id=principal.subject_id,
    )
    try:
        await websocket.accept()
        await _serve(websocket, queue)
    except WebSocketDisconnect:
        pass
    finally:
        hub.unsubscribe(principal.workspace_id, queue)


async def _serve(websocket: WebSocket, queue: _Queue) -> None:
    """Forward the queue to the socket until either side ends. An anyio task group, so
    a server shutdown's cancellation unwinds both halves cleanly."""
    async with anyio.create_task_group() as group:

        async def forward() -> None:
            while True:
                message: LiveMessage | None = None
                with anyio.move_on_after(PING_S):
                    message = await queue.get()
                if message is None:
                    await websocket.send_json({"type": "ping"})
                elif message is RESYNC:
                    await websocket.close(code=SERVICE_RESTART)
                    break
                elif message is REVOKED:
                    await websocket.close(code=POLICY_VIOLATION)
                    break
                else:
                    await websocket.send_json({"entity": message.entity, "id": message.id})
            group.cancel_scope.cancel()

        async def drain() -> None:  # the client sends nothing; this notices it leaving
            while (await websocket.receive())["type"] != "websocket.disconnect":
                pass
            group.cancel_scope.cancel()

        group.start_soon(forward)
        group.start_soon(drain)
