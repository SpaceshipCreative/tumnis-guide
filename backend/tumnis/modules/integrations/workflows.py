"""integrations DBOS workflows and steps.

P2-18: importing `archive` registers the excerpt steps of the project archive workflows.

P3-02, the sync framework:

- `connector_sync(workspace_id, connection_id)` (`integrations_connector_sync`, on the
  `sync` queue): a begin step (`api.begin_sync`: the connection goes `syncing`, each
  scope's cursor is ready), then one step per page that reads the stored cursor, fetches
  the page within the provider's request limit and persists it (records, the next cursor
  and one `items.ingested`) in one transaction; kill point
  `integrations.sync.page_<n>.persisting` fires inside that transaction, before its
  commit. A raw page is never a step's output: a resumed sync fetches the page again.
  A provider failure (`AdapterUnavailable`, `ReauthRequired`) is an outcome of the page
  step, not an error DBOS retries; the finish step (`api.finish_sync`) records it.
- `connect_oauth(workspace_id, connection_id, redirect_uri, actor)`
  (`integrations_connect_oauth`): prepare (discovery, registration, a consent in flight),
  publish the authorize URL as event `authorize_url`, wait on topic `oauth_callback` for
  the browser's callback (`OAUTH_WAIT_S`), then exchange the code, or leave the
  connection as it was when nobody came back.
- `connector_sync_tick` (`integrations_connector_sync_tick`, every minute on `sync`):
  one `connector_sync` per due connection of every workspace, deduplicated by
  `sync:<connection id>` (return-existing), skipping a connection whose sync is already
  queued or running.

P3-09, retention and purge:

- `purge_scope(workspace_id, purge_id)` (`integrations_purge_scope`, workflow
  `purge:<id>`): batch steps of `PURGE_BATCH` records (`api.purge_batch`, one transaction
  each, kill point `integrations.purge.batch_<n>.committing` inside it; the purge row's
  batch number is the resume key), then a finish step. A user's purge is enqueued on the
  maintenance queue by `purge.requested`'s subscriber.
- `retention_purge` (`integrations_retention_purge`, hourly at :17 on the maintenance
  queue): a start step records and audits each workspace's purge under its retention
  setting, then runs each as a child `purge_scope`.

The OAuth port, the connectors, the clock and the limiter's sleep come from `use()`
(tests) or the adapter registry, the system clock and `asyncio.sleep`.
"""

import asyncio
import contextvars
import logging
import secrets
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final
from uuid import UUID

from dbos import DBOS, SetEnqueueOptions, SetWorkflowID

from tumnis.core import audit, db, fake_scripts, faults
from tumnis.core.adapters.errors import AdapterUnavailable
from tumnis.core.adapters.registry import current_mode, resolve
from tumnis.core.clock import Clock, SystemClock
from tumnis.core.net import NetPolicy
from tumnis.core.tenancy import WorkspaceContext, tenant_session
from tumnis.core.types import SYSTEM_ACTOR
from tumnis.core.workflows_ops import MAINTENANCE_QUEUE
from tumnis.modules.integrations import api
from tumnis.modules.integrations import archive as _archive  # noqa: F401
from tumnis.modules.integrations.adapters.chat_discord import (
    Discord,
    DiscordClient,
    DiscordResponseError,
)
from tumnis.modules.integrations.adapters.granola_payloads import GranolaResponseError
from tumnis.modules.integrations.adapters.inbox_zero import MailResponseError
from tumnis.modules.integrations.adapters.mcp_client import McpSource
from tumnis.modules.integrations.oauth_port import ADAPTER as OAUTH_ADAPTER
from tumnis.modules.integrations.oauth_port import OAuthPort
from tumnis.modules.integrations.rules import (
    POST_MEETING_OFFSETS,
    SyncOutcome,
    post_meeting_schedule,
)

TICK_SCHEDULE_NAME: Final = "connector-sync-tick"
TICK_SCHEDULE: Final = "* * * * *"  # plan: the tick runs every minute
OAUTH_WAIT_S: Final = 900  # plan default: past the consent's 10-minute life
MAX_PAGES: Final = 1000  # one sync never pages further (a connector that never ends)
JITTER_S: Final = 30  # plan default: up to 30 s added to a backoff
_ACTIVE: Final = ["ENQUEUED", "PENDING"]
STEP_RETRY: Final[dict[str, Any]] = {
    "retries_allowed": True,
    "max_attempts": 3,
    "interval_seconds": 0.1,
}

RETENTION_SCHEDULE_NAME: Final = "retention-purge"  # testing.RETENTION_TICK
RETENTION_SCHEDULE: Final = "17 * * * *"  # plan default: hourly, off the hour
RETENTION_WORKFLOW: Final = "integrations_retention_purge"  # testing.RETENTION_WORKFLOW
PURGE_WORKFLOW: Final = "integrations_purge_scope"
PURGE_BATCH = 500  # plan default; read per run (the kill test's probe sets it)
# A purge workflow in one of these DBOS states carries itself on (retention_purge).
LIVE_WORKFLOW: Final = frozenset({"PENDING", "ENQUEUED", "DELAYED"})
PURGE_PAUSE_S = 0.2  # between batches, so a big purge never hogs the database

_log = logging.getLogger(__name__)

Sleep = Callable[[float], Awaitable[None]]

_oauth: Any = None  # None: resolved from the registry on first use
_sources: Mapping[str, Any] | None = None  # provider -> connector instance (tests)
_clock: Clock | None = None
_sleep: Sleep | None = None
_resolved_oauth: OAuthPort | None = None
_net_policy: NetPolicy | None = None  # None: the real OAuth client's default (hosted)


def use(
    *,
    oauth: Any = None,
    sources: Mapping[str, Any] | None = None,
    clock: Clock | None = None,
    sleep: Sleep | None = None,
) -> dict[str, Any]:
    """Swap the OAuth port, the connectors, the clock and the sleep the workflows use
    (tests); returns the previous values, as keywords for the next `use`."""
    global _oauth, _sources, _clock, _sleep  # the workflows' one seam for tests
    previous = {"oauth": _oauth, "sources": _sources, "clock": _clock, "sleep": _sleep}
    _oauth, _sources, _clock, _sleep = oauth, sources, clock, sleep
    return previous


def configure_net_policy(policy: NetPolicy | None) -> None:
    """The worker sets its deployment's SSRF policy, so the real OAuth client reaches a
    self-hosted MCP server on the LAN when the deployment allows it; None restores the
    default."""
    global _net_policy, _resolved_oauth  # set once at worker start
    _net_policy, _resolved_oauth = policy, None


def _oauth_port() -> OAuthPort:
    global _resolved_oauth  # noqa: PLW0603  # built once per process
    if _oauth is not None:
        port: OAuthPort = _oauth
        return port
    if _resolved_oauth is None:
        mode = current_mode()
        deps = {"policy": _net_policy} if mode == "real" and _net_policy is not None else {}
        _resolved_oauth = resolve(OAUTH_ADAPTER, mode, **deps)
    return _resolved_oauth


async def _connector(
    provider: str, ctx: WorkspaceContext, conn: UUID, clock: Clock
) -> api.Connector:
    if provider == "discord":
        settings = (await api.get_connection(ctx, conn)).settings
        if _sources is not None and provider in _sources:
            return Discord(source=_sources[provider], settings=settings, clock=clock)
        if current_mode() == "fake":
            return api.connector_for(provider, settings=settings, clock=clock)
        credentials = await api.get_credentials(ctx, conn)
        if not credentials or not credentials.get("bot_token"):
            raise api.ReauthRequired(provider, "Connect the bot again")

        async def wait() -> None:
            await api.wait_for_slot(ctx, conn, clock, _sleep or asyncio.sleep)

        reader = DiscordClient(
            token=credentials["bot_token"], clock=clock, policy=_net_policy, wait=wait
        )
        return api.connector_for(provider, settings=settings, clock=clock, source=reader)
    if _sources is not None and provider in _sources:
        connector: api.Connector = _sources[provider]
        return connector
    if provider in {"granola", "inbox_zero"} and current_mode() == "real":
        deps: dict[str, Any] = {}
        if provider == "inbox_zero":
            target = (await api.get_connection(ctx, conn)).settings.extra
            server_url = target["server_url"]
            deps["mailbox"] = target["mailbox"]
        else:
            server_url = api.provider_spec(provider).server_url

        async def token() -> str:
            await api.wait_for_slot(ctx, conn, clock, _sleep or asyncio.sleep)
            return await api.access_token(ctx, conn, oauth=_oauth_port(), clock=clock)

        source = McpSource(
            provider=provider,
            server_url=server_url,
            token=token,
            policy=_net_policy,
        )
        return api.connector_for(provider, source=source, clock=clock, **deps)
    return api.connector_for(provider)


def _now_clock() -> Clock:
    return _clock or SystemClock()


async def _stamp() -> datetime:
    """The time a purge stamps its rows with: the swapped clock (tests), else the api's
    fixed test clock in fakes mode while one is set, else the system clock (decision 86)."""
    return _clock.now() if _clock is not None else await fake_scripts.worker_now()


def _ctx(workspace_id: str) -> WorkspaceContext:
    return WorkspaceContext(UUID(workspace_id), SYSTEM_ACTOR)


# --- Sync ---------------------------------------------------------------------------------------


@DBOS.step(name="integrations_sync_begin", **STEP_RETRY)
async def sync_begin(workspace_id: str, connection_id: str) -> dict[str, Any]:
    started = await api.begin_sync(
        _ctx(workspace_id),
        UUID(connection_id),
        [api.DEFAULT_SCOPE],
        now=_now_clock().now(),
    )
    return started.model_dump(mode="json")


@DBOS.step(name="integrations_sync_page", **STEP_RETRY)
async def sync_page(
    workspace_id: str, connection_id: str, provider: str, scope: str, page_no: int
) -> dict[str, Any]:
    """Page `page_no` (1-based) of `scope`: from the stored cursor, fetched and persisted
    in one step. Answers `more`, `done`, or the failure outcome."""
    ctx, conn = _ctx(workspace_id), UUID(connection_id)
    cursor, stored = await api.sync_position(ctx, conn, scope)
    if stored >= page_no:  # this page committed before a retry of the step
        return {"outcome": "more" if cursor is not None else "done"}
    clock = _now_clock()
    try:
        connector = await _connector(provider, ctx, conn, clock)
        page = await api.fetch_page(
            ctx, conn, cursor, connector=connector, clock=clock, sleep=_sleep or asyncio.sleep
        )
    except api.ReauthRequired:
        return {"outcome": SyncOutcome.auth_error.value}
    except (GranolaResponseError, MailResponseError, DiscordResponseError) as exc:
        return {"outcome": SyncOutcome.transient_error.value, "reason": exc.message}
    except AdapterUnavailable as exc:
        if provider == "discord" and exc.retry_after_s is not None:
            return {
                "outcome": SyncOutcome.transient_error.value,
                "retry_after_s": exc.retry_after_s,
            }
        return {"outcome": SyncOutcome.transient_error.value}
    async with tenant_session(ctx) as s:
        persisted = await api.persist_page(
            ctx, conn, connector, page, scope=scope, page_no=page_no, at=clock.now(), session=s
        )
        faults.killpoint(f"integrations.sync.page_{page_no}.persisting")
    return {"outcome": "more" if persisted.more else "done", "items": len(persisted.item_ids)}


@DBOS.step(name="integrations_sync_finish", **STEP_RETRY)
async def sync_finish(
    workspace_id: str,
    connection_id: str,
    outcome: str,
    reason: str | None = None,
    retry_after_s: float | None = None,
) -> str:
    finished = await api.finish_sync(
        _ctx(workspace_id),
        UUID(connection_id),
        SyncOutcome(outcome),
        reason=reason,
        retry_after_s=retry_after_s,
        now=_now_clock().now(),
        jitter_s=secrets.randbelow(JITTER_S + 1),
    )
    return str(finished.status)


@DBOS.workflow(name=api.SYNC_WORKFLOW)
async def connector_sync(workspace_id: str, connection_id: str) -> dict[str, Any]:
    started = await sync_begin(workspace_id, connection_id)
    if started["status"] != "ready":
        return {"status": "skipped"}
    reason: str | None = None
    retry_after_s: float | None = None
    outcome = SyncOutcome.success.value
    try:
        for scope in started["scopes"]:
            for page_no in range(1, MAX_PAGES + 1):
                result = await sync_page(
                    workspace_id, connection_id, started["provider"], scope, page_no
                )
                if result["outcome"] != "more":
                    break
            if result["outcome"] == "more" and started["provider"] in {"inbox_zero", "discord"}:
                outcome = SyncOutcome.transient_error.value
                reason = "The import reached its page limit. Run it again to continue"
                break
            if result["outcome"] in {SyncOutcome.transient_error, SyncOutcome.auth_error}:
                outcome = result["outcome"]
                reason = result.get("reason")
                retry_after_s = result.get("retry_after_s")
                break
    except Exception:  # a step out of retries: the connection must not stay `syncing`
        outcome = SyncOutcome.transient_error.value
    status = await sync_finish(workspace_id, connection_id, outcome, reason, retry_after_s)
    return {"status": status}


# --- Connecting through OAuth --------------------------------------------------------------------


@DBOS.step(name="integrations_oauth_prepare", **STEP_RETRY)
async def oauth_prepare(
    workspace_id: str, connection_id: str, redirect_uri: str, workflow_id: str
) -> dict[str, Any]:
    prepared = await api.prepare_oauth(
        _ctx(workspace_id),
        UUID(connection_id),
        oauth=_oauth_port(),
        redirect_uri=redirect_uri,
        workflow_id=workflow_id,
        now=_now_clock().now(),
    )
    return prepared.model_dump(mode="json")


@DBOS.step(name="integrations_oauth_complete", **STEP_RETRY)
async def oauth_complete(workspace_id: str, connection_id: str, pending_id: str, actor: str) -> str:
    status = await api.complete_oauth(
        _ctx(workspace_id),
        UUID(connection_id),
        UUID(pending_id),
        oauth=_oauth_port(),
        clock=_now_clock(),
        actor=actor,
    )
    return status.value


@DBOS.step(name="integrations_oauth_expire", **STEP_RETRY)
async def oauth_expire(workspace_id: str, connection_id: str) -> str:
    return str(await api.expire_oauth(_ctx(workspace_id), UUID(connection_id)))


@DBOS.workflow(name=api.CONNECT_WORKFLOW)
async def connect_oauth(
    workspace_id: str, connection_id: str, redirect_uri: str, actor: str
) -> dict[str, Any]:
    workflow_id = DBOS.workflow_id or ""
    prepared = await oauth_prepare(workspace_id, connection_id, redirect_uri, workflow_id)
    await DBOS.set_event_async(api.AUTHORIZE_URL_EVENT, prepared["authorize_url"])
    message = await DBOS.recv_async(api.OAUTH_TOPIC, timeout_seconds=OAUTH_WAIT_S)
    if (
        not isinstance(message, dict)
        or message.get("outcome") != "accepted"
        or message.get("pending_id") != prepared["pending_id"]
    ):
        return {"status": await oauth_expire(workspace_id, connection_id)}
    status = await oauth_complete(workspace_id, connection_id, prepared["pending_id"], actor)
    return {"status": status}


# --- Scheduled sync -----------------------------------------------------------------------------


@DBOS.step(name="integrations_due_syncs")
async def due_syncs() -> list[tuple[str, str]]:
    """(workspace, connection) for every due connection whose sync is not already queued
    or running. The running syncs are read first: one still running then is left out, and
    one that ended before has left its connection not due (its finish sets the next sync
    in the same transaction), so a due `syncing` connection here is a lapsed lease, never
    one whose sync just ended."""
    now = _now_clock().now()
    running = await DBOS.list_workflows_async(
        name=api.SYNC_WORKFLOW, status=_ACTIVE, load_output=False
    )
    busy = {str(f.input["args"][1]) for f in running if f.input and len(f.input["args"]) > 1}
    async with db.app_sessionmaker()() as s, s.begin():
        workspaces = [str(w) for w in await audit.workspace_ids(s)]
    due: list[tuple[str, str]] = []
    for workspace_id in workspaces:
        found = await api.due_connections(_ctx(workspace_id), now=now)
        due += [(workspace_id, str(conn)) for conn in found if str(conn) not in busy]
    return due


@DBOS.workflow(name=api.TICK_WORKFLOW)
async def connector_sync_tick(scheduled_at: datetime, context: Any) -> None:
    """Every minute on the sync queue: one `connector_sync` per due connection."""
    for workspace_id, connection_id in await due_syncs():
        with SetEnqueueOptions(
            deduplication_id=api.sync_dedup_id(connection_id),
            duplication_policy="return-existing",
        ):
            await DBOS.enqueue_workflow_async(
                api.SYNC_QUEUE, connector_sync, workspace_id, connection_id
            )


# --- Retention and purge (P3-09) -----------------------------------------------------------------


@DBOS.step(name="integrations_purge_batch", **STEP_RETRY)
async def purge_batch(workspace_id: str, purge_id: str, batch_no: int, limit: int) -> int:
    """Batch `batch_no` in one transaction; kill point
    `integrations.purge.batch_<n>.committing` fires inside it, before its commit."""
    return await api.purge_batch(
        _ctx(workspace_id), UUID(purge_id), batch_no, limit=limit, now=await _stamp()
    )


@DBOS.step(name="integrations_purge_finish", **STEP_RETRY)
async def purge_finish(workspace_id: str, purge_id: str) -> dict[str, int]:
    return await api.finish_purge(_ctx(workspace_id), UUID(purge_id), now=await _stamp())


@DBOS.workflow(name=PURGE_WORKFLOW)
async def purge_scope(workspace_id: str, purge_id: str) -> dict[str, int]:
    """One purge, `PURGE_BATCH` records a batch with `PURGE_PAUSE_S` between batches (both
    read per run, so a test can shrink them). A batch that committed before a retry
    answers -1 and the next one follows; only 0 (nothing is left) ends the batches, so a
    purge is never marked done with records left."""
    limit, pause = PURGE_BATCH, PURGE_PAUSE_S
    batch_no = 1
    while await purge_batch(workspace_id, purge_id, batch_no, limit) != 0:
        if pause > 0:
            await DBOS.sleep_async(pause)
        batch_no += 1
    return await purge_finish(workspace_id, purge_id)


@DBOS.step(name="integrations_retention_start", **STEP_RETRY)
async def retention_start(scheduled_at: str) -> list[tuple[str, str]]:
    """(workspace, purge id) of each workspace whose retention setting purges now. The
    cutoff counts back from the scheduled time (a test tick's is the test clock's)."""
    at = datetime.fromisoformat(scheduled_at)
    async with db.app_sessionmaker()() as s, s.begin():
        workspaces = [str(w) for w in await audit.workspace_ids(s)]
    started: list[tuple[str, str]] = []
    for workspace_id in workspaces:
        try:
            purge_id = await api.start_retention_purge(_ctx(workspace_id), scheduled_at=at, now=at)
        except Exception:  # one workspace's failure never holds up the others
            _log.exception("retention purge: workspace %s", workspace_id)
            continue
        if purge_id is not None:
            started.append((workspace_id, str(purge_id)))
    return started


@DBOS.workflow(name=RETENTION_WORKFLOW)
async def retention_purge(scheduled_at: datetime, context: Any) -> int:
    """Hourly on the maintenance queue: each workspace's retention purge, run here as a
    child workflow `purge:<id>` (not enqueued: the maintenance queue runs one workflow at
    a time, and this one holds it). An unfinished purge with a live workflow is left to
    it. One whose workflows all ended without finishing it (a batch out of retries, a
    cancel) runs again as a fork of `purge:<id>` (`purge:<id>:retry:<scheduled time>`) on
    the maintenance queue, so after this run; a resume would replay the recorded step
    error, and the batches already done answer -1. How many purges ran or were retried."""
    started = await retention_start(scheduled_at.isoformat())
    ran = 0
    for workspace_id, purge_id in started:
        workflow_id = f"purge:{purge_id}"
        runs = await DBOS.list_workflows_async(
            workflow_id_prefix=workflow_id, load_input=False, load_output=False
        )
        if any(run.status in LIVE_WORKFLOW for run in runs):
            continue
        ran += 1
        if not runs:
            with SetWorkflowID(workflow_id):
                await purge_scope(workspace_id, purge_id)
            continue
        with SetWorkflowID(f"{workflow_id}:retry:{scheduled_at.isoformat()}"):
            await DBOS.fork_workflow_async(
                workflow_id,
                1,
                application_version=DBOS.application_version,
                queue_name=MAINTENANCE_QUEUE,
            )
    return ran


async def start_purge(workspace_id: str, purge_id: str) -> None:
    """`purge.requested`'s subscriber: enqueue `purge:<id>` once (DBOS returns the
    existing workflow for an id in use). Subscribers run inside a DBOS step, which may not
    start a workflow, so the enqueue runs in a fresh context (as projects' `_enqueue`)."""

    async def enqueue() -> None:
        with SetWorkflowID(f"purge:{purge_id}"):
            await DBOS.enqueue_workflow_async(
                MAINTENANCE_QUEUE, purge_scope, workspace_id, purge_id
            )

    await asyncio.get_running_loop().create_task(enqueue(), context=contextvars.Context())


def schedules() -> list[Any]:
    """This module's DBOS schedules, applied by the worker after launch."""
    return [
        {
            "schedule_name": TICK_SCHEDULE_NAME,
            "workflow_fn": connector_sync_tick,
            "schedule": TICK_SCHEDULE,
            "queue_name": api.SYNC_QUEUE,
        },
        {
            "schedule_name": RETENTION_SCHEDULE_NAME,
            "workflow_fn": retention_purge,
            "schedule": RETENTION_SCHEDULE,
            "queue_name": MAINTENANCE_QUEUE,
        },
    ]


GRANOLA_OFFSETS = tuple(int(offset.total_seconds()) for offset in POST_MEETING_OFFSETS)


async def schedule_granola(
    workspace_id: str, calendar_id: UUID, start: datetime, end: datetime
) -> None:
    now = _now_clock().now()
    events = await api.granola_candidates(
        _ctx(workspace_id),
        calendar_id,
        max(start, now - timedelta(seconds=GRANOLA_OFFSETS[-1])),
        min(end, now + timedelta(days=1)),
    )

    async def schedule() -> None:
        for event in events:
            if (
                not now - timedelta(seconds=GRANOLA_OFFSETS[-1])
                <= event.end
                <= now + timedelta(days=1)
            ):
                continue
            # Sleep outside the bounded sync queue. Only actual pulls take a slot.
            with SetWorkflowID(f"granola:{event.id}"):
                await DBOS.start_workflow_async(
                    granola_after_meeting,
                    workspace_id,
                    str(event.id),
                    event.end.isoformat(),
                    list(GRANOLA_OFFSETS),
                )

    await asyncio.get_running_loop().create_task(schedule(), context=contextvars.Context())


@DBOS.step(name="granola_missing", **STEP_RETRY)
async def granola_missing(workspace_id: str, event_id: str, end: str) -> list[str]:
    faults.killpoint("granola.before_pull")
    return await api.missing_meeting_notes(
        _ctx(workspace_id), UUID(event_id), datetime.fromisoformat(end)
    )


@DBOS.step(name="granola_clock")
async def granola_clock() -> str:
    return _now_clock().now().isoformat()


@DBOS.workflow(name="granola_after_meeting")
async def granola_after_meeting(
    workspace_id: str, event_id: str, end: str, offsets: list[int]
) -> None:
    times = post_meeting_schedule(
        datetime.fromisoformat(end), [timedelta(seconds=n) for n in offsets]
    )
    for at in times:
        remaining = (at - datetime.fromisoformat(await granola_clock())).total_seconds()
        if remaining > 0:
            await DBOS.sleep_async(remaining)
        missing = await granola_missing(workspace_id, event_id, end)
        if not missing:
            return
        for conn in missing:
            with SetEnqueueOptions(
                deduplication_id=api.sync_dedup_id(conn), duplication_policy="return-existing"
            ):
                handle = await DBOS.enqueue_workflow_async(
                    api.SYNC_QUEUE, connector_sync, workspace_id, conn
                )
            await handle.get_result()
        if not await granola_missing(workspace_id, event_id, end):
            return


@DBOS.step(retries_allowed=True, max_attempts=3, interval_seconds=1)
async def assess_item(
    workspace_id: str, item_type: api.TriageKind, item_id: str, content_version: str
) -> str:
    target = api.TriageTarget(item_type, UUID(item_id), content_version)
    route = await api.process_triage(_ctx(workspace_id), target, _now_clock())
    faults.killpoint("triage.after_commit")
    return route


@DBOS.workflow()
async def triage_item(
    workspace_id: str, item_type: api.TriageKind, item_id: str, content_version: str
) -> str:
    return await assess_item(workspace_id, item_type, item_id, content_version)


async def schedule_triage(workspace_id: str, item_ids: list[UUID]) -> None:
    targets = await api.triage_targets(_ctx(workspace_id), item_ids)

    async def enqueue() -> None:
        for t in targets:
            job = f"triage:{t.item_type}:{t.item_id}:{t.content_version}"
            with SetWorkflowID(job):
                await DBOS.enqueue_workflow_async(
                    "decisions",
                    triage_item,
                    workspace_id,
                    t.item_type,
                    str(t.item_id),
                    t.content_version,
                )

    # An outbox subscriber is itself a DBOS step, so enqueue in a fresh context.
    await asyncio.get_running_loop().create_task(enqueue(), context=contextvars.Context())
