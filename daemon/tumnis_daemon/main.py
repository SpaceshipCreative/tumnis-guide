"""The daemon's entry point (P1-04, P2-07, FR-5.11, R-25, R-26).

`tumnis-daemon run --config /etc/tumnis/daemon.toml` refuses to run as root (exit 78, before
it reads anything), removes worktrees a crash left behind, then dials `<server_url>/ws/runner`
with the device token, registers (protocols 1 and 2), replays its outbox, heartbeats, runs
skills, cancels them, answers health checks and archives, restores and purges profiles
(P2-18; `register` lists the live profiles only). Server messages are acked in the session's
style: `ack{ack_of}` on protocol 1, `ack{message_ids}` on protocol 2. The websockets
reconnect iterator backs off and dials again when the connection drops
(https://websockets.readthedocs.io/en/stable/reference/asyncio/client.html); a fatal
handshake error ends the loop and the unit's restart policy takes over.
"""

import argparse
import asyncio
import contextlib
import logging
import os
import signal
import socket
import sys
from collections.abc import Coroutine
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Final, Literal

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from tumnis_daemon import archive
from tumnis_daemon.config import DaemonConfig, load_config
from tumnis_daemon.protocol import (
    PROTOCOL_2,
    Ack,
    AckBatch,
    Archive,
    Cancel,
    HealthCheck,
    InvalidFrame,
    Nack,
    ProtocolError,
    Provision,
    PurgeArchive,
    Registered,
    Restore,
    Run,
    ServerMessage,
    make_ack,
    make_ack_batch,
    make_heartbeat,
    make_register,
    make_status,
    parse_server,
)
from tumnis_daemon.provision import provision
from tumnis_daemon.runner import as_v2, build_result, check_health, hermes_version, run_skill
from tumnis_daemon.state import Sender, StateStore
from tumnis_daemon.worktree import cleanup_stale_worktrees

__all__ = ["EX_CONFIG", "cli", "connect", "main", "os", "refuse_root"]

log = logging.getLogger("tumnis_daemon")

EX_CONFIG: Final = 78  # sysexits: configuration error (running as root)
REGISTER_TIMEOUT_S: Final = 10.0  # plan default
MAX_FRAME: Final = 2 * 1024 * 1024  # plan default: 2 MiB per frame
RECONNECT_PAUSE_S: Final = 1.0  # after a clean close, before dialling again
ROOT_MESSAGE: Final = "tumnis-daemon: refusing to run as root; run it as tumnis-agent"


class ProtocolFailure(RuntimeError):  # noqa: N818  # the plan's word
    """The server answered `register` with something other than `registered`."""


def refuse_root() -> None:
    """R-26: the daemon runs as `tumnis-agent`, never as root (checked before anything)."""
    if os.geteuid() == 0:
        print(ROOT_MESSAGE, file=sys.stderr)  # before logging is set up
        log.error("refusing_to_run_as_root")
        raise SystemExit(EX_CONFIG)


def _daemon_version() -> str:
    try:
        return version("tumnis-daemon")
    except PackageNotFoundError:
        return "0.0.0"


def _os() -> Literal["linux", "darwin"]:
    return "darwin" if sys.platform == "darwin" else "linux"


async def _shutdown_tasks(tasks: set[asyncio.Task[None]]) -> None:
    """Cancel and await every background task before closing SQLite (#228)."""
    pending = list(tasks)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


async def _wait_or_stop(stop: asyncio.Event, delay_s: float) -> bool:
    """Sleep up to `delay_s`; returns True if `stop` fired first."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=delay_s)
    except TimeoutError:
        return False
    return True


async def main(cfg: DaemonConfig) -> None:
    refuse_root()
    removed = await asyncio.to_thread(cleanup_stale_worktrees, cfg)
    if removed:
        log.info("stale_worktrees_removed", extra={"count": len(removed)})
    state = StateStore(cfg.state_dir, outbox_max_bytes=cfg.outbox_max_bytes)
    runs = asyncio.Semaphore(cfg.max_concurrent_runs)
    tasks: set[asyncio.Task[None]] = set()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    installed_signals: list[signal.Signals] = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(sig, stop.set)
            installed_signals.append(sig)
    hermes = await hermes_version(cfg)

    async def _connect_loop() -> None:
        conn_iter = connect(
            f"{cfg.server_url}/ws/runner",
            additional_headers={"Authorization": f"Bearer {cfg.read_token()}"},
            ping_interval=20,
            max_size=MAX_FRAME,
        )
        async for ws in conn_iter:
            if stop.is_set():
                break
            try:
                await _session(
                    ws, state=state, runs=runs, tasks=tasks, cfg=cfg, hermes=hermes, stop=stop
                )
            except* ConnectionClosed:
                log.info("disconnected")
            finally:
                state.ws = None
            if stop.is_set() or await _wait_or_stop(stop, RECONNECT_PAUSE_S):
                break

    loop_task = asyncio.create_task(_connect_loop())
    stop_task = asyncio.create_task(stop.wait())
    try:
        done, pending = await asyncio.wait(
            {loop_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for t in pending:
            t.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await t
        if loop_task in done and not loop_task.cancelled():
            loop_task.result()
    finally:
        for t in (loop_task, stop_task):
            if not t.done():
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t
        for sig in installed_signals:
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.remove_signal_handler(sig)
        await _shutdown_tasks(tasks)
        state.close()


async def _session(
    ws: ClientConnection,
    *,
    state: StateStore,
    runs: asyncio.Semaphore,
    tasks: set[asyncio.Task[None]],
    cfg: DaemonConfig,
    hermes: str | None,
    stop: asyncio.Event | None = None,
) -> None:
    register = make_register(
        runner_name=cfg.runner_name,
        host=socket.gethostname(),
        os=_os(),
        daemon_version=_daemon_version(),
        hermes_version=hermes,
        profiles=archive.live_profiles(cfg),
        running_run_ids=state.running_run_ids(),
    )
    await ws.send(register.model_dump_json())
    reg = parse_server(await asyncio.wait_for(ws.recv(), timeout=REGISTER_TIMEOUT_S))
    if not isinstance(reg, Registered):
        raise ProtocolFailure(getattr(reg, "code", reg.type))  # unsupported_protocol_version
    state.protocol_version = reg.protocol_version
    await ack(ws, state, reg)
    log.info("registered", extra={"runner_id": str(reg.runner_id)})
    # Replay older unacked frames BEFORE exposing `state.ws` to live background tasks (#228).
    await state.replay_unacked(ws)
    state.ws = ws
    closed = asyncio.Event()
    async with asyncio.TaskGroup() as tg:
        tg.create_task(heartbeat_loop(ws, reg.heartbeat_interval_s, state, cfg, closed=closed))
        tg.create_task(receive_loop(ws, state, runs, tasks, cfg, closed=closed))
        if stop is not None:

            async def _watch_stop() -> None:
                stop_wait = asyncio.create_task(stop.wait())
                closed_wait = asyncio.create_task(closed.wait())
                try:
                    done, pending = await asyncio.wait(
                        {stop_wait, closed_wait}, return_when=asyncio.FIRST_COMPLETED
                    )
                    for t in pending:
                        t.cancel()
                        with contextlib.suppress(asyncio.CancelledError):
                            await t
                    if stop_wait in done and stop.is_set():
                        closed.set()
                        with contextlib.suppress(Exception):
                            await ws.close()
                finally:
                    for t in (stop_wait, closed_wait):
                        if not t.done():
                            t.cancel()

            tg.create_task(_watch_stop())


async def heartbeat_loop(
    ws: ClientConnection,
    interval_s: float,
    state: StateStore,
    cfg: DaemonConfig,
    *,
    closed: asyncio.Event | None = None,
) -> None:
    seq = 0
    while closed is None or not closed.is_set():
        depth = state.outbox.depth() if state.protocol_version >= PROTOCOL_2 else None
        beat = make_heartbeat(cfg.runner_name, seq, state.running_run_ids(), depth)
        await ws.send(beat.model_dump_json())
        seq += 1
        if closed is None:
            await asyncio.sleep(interval_s)
        elif await _wait_or_stop(closed, interval_s):
            return


async def ack(ws: Sender, state: StateStore, message: ServerMessage) -> None:
    """Ack a server message the session's way."""
    if state.protocol_version >= PROTOCOL_2:
        frame = make_ack_batch(message.correlation_id, [message.message_id])
        await ws.send(frame.model_dump_json())
    else:
        await ws.send(make_ack(message).model_dump_json())


async def _finish_cancelled_before_start(msg: Run, state: StateStore) -> None:
    """Report a queued run cancelled before Hermes ever launched (#228)."""
    try:
        await state.send_reliably(
            make_status(
                msg.run_id,
                msg.correlation_id,
                "cancelling",
                detail=state.cancel_reason(msg.run_id),
            )
        )
        cancelled = as_v2(
            build_result(msg, [], None, exit_code=None, timed_out=False, duration_ms=0),
            status="cancelled",
            output_json=None,
            error="cancelled",
        )
        await state.send_reliably(cancelled)
    finally:
        state.release(msg.run_id)
        state.running.discard(msg.run_id)


async def _wait_with_cancel(wait_coro: Coroutine[Any, Any, Any], cancel: asyncio.Event) -> bool:
    """Await `wait_coro` unless `cancel` fires first; returns True when `wait_coro` finished
    normally (without cancel winning) and always cancels/awaits helper tasks on cancellation."""
    waiter = asyncio.create_task(wait_coro)
    cancelled = asyncio.create_task(cancel.wait())
    try:
        done, pending = await asyncio.wait({waiter, cancelled}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if cancelled in done and cancel.is_set():
            return False
        await waiter
        return True
    finally:
        for task in (waiter, cancelled):
            if not task.done():
                task.cancel()
            with contextlib.suppress(BaseException):
                await task


async def _guarded_run(
    runs: asyncio.Semaphore, msg: Run, state: StateStore, cfg: DaemonConfig
) -> None:
    """Wait for a concurrency slot (and any in-flight archive of the profile) while honoring
    `Cancel` immediately so queued runs never launch after being cancelled (#228)."""
    cancel = state.cancel_switch(msg.run_id)
    if cancel.is_set():
        await _finish_cancelled_before_start(msg, state)
        return
    if not await _wait_with_cancel(state.wait_if_archiving(msg.profile), cancel):
        await _finish_cancelled_before_start(msg, state)
        return
    if cancel.is_set():
        await _finish_cancelled_before_start(msg, state)
        return
    acquire = asyncio.create_task(runs.acquire())
    cancelled = asyncio.create_task(cancel.wait())
    acquired = False
    released = False
    try:
        done, pending = await asyncio.wait(
            {acquire, cancelled}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        acquired = acquire in done and not acquire.cancelled() and acquire.exception() is None
        if cancelled in done and cancel.is_set():
            if acquired:
                runs.release()
                released = True
                acquired = False
            await _finish_cancelled_before_start(msg, state)
            return
        if not acquired:
            await acquire
            acquired = True
        await run_skill(msg, state, cfg)
    finally:
        for task in (acquire, cancelled):
            if not task.done():
                task.cancel()
            with contextlib.suppress(BaseException):
                await task
        if not released and (
            acquired or (acquire.done() and not acquire.cancelled() and acquire.exception() is None)
        ):
            runs.release()
        if msg.run_id in state.running:
            state.release(msg.run_id)
            state.running.discard(msg.run_id)


def _spawn(tasks: set[asyncio.Task[None]], work: Coroutine[Any, Any, None]) -> None:
    task = asyncio.create_task(work)
    tasks.add(task)
    task.add_done_callback(tasks.discard)


async def receive_loop(
    ws: ClientConnection,
    state: StateStore,
    runs: asyncio.Semaphore,
    tasks: set[asyncio.Task[None]],
    cfg: DaemonConfig,
    *,
    closed: asyncio.Event | None = None,
) -> None:
    try:
        async for frame in ws:
            try:
                msg: ServerMessage = parse_server(frame)
            except InvalidFrame as exc:
                log.warning("invalid_frame", extra={"reason": str(exc)})
                continue
            _handle(msg, state, runs, tasks, cfg)
            if not isinstance(msg, Ack | AckBatch | Nack):
                await ack(ws, state, msg)
    finally:
        if closed is not None:
            closed.set()


def _handle(
    msg: ServerMessage,
    state: StateStore,
    runs: asyncio.Semaphore,
    tasks: set[asyncio.Task[None]],
    cfg: DaemonConfig,
) -> None:
    match msg:
        case Run():  # both versions; a resent run: running, or its result kept
            if state.claim_run(msg.run_id, msg.message_id):
                state.run_profiles[msg.run_id] = msg.profile
                _spawn(tasks, _guarded_run(runs, msg, state, cfg))
        case Cancel():
            if not state.cancel(msg.run_id, msg.reason):
                log.info("cancel_for_idle_run", extra={"run_id": str(msg.run_id)})
        case HealthCheck():
            _spawn(tasks, check_health(msg, state, cfg))
        case Provision():  # P1-06
            _spawn(tasks, provision(msg, state, cfg))
        case Ack():
            state.ack(msg.ack_of)
        case AckBatch():
            state.acked(msg.message_ids)
        case Nack():  # refused for good: drop it from the outbox
            log.warning("nacked", extra={"code": msg.code})
            state.acked([msg.nack_of])
        case Archive() | Restore() | PurgeArchive():  # P2-18
            _spawn(tasks, archive.dispatch(msg, state, cfg))
        case ProtocolError():
            log.warning("server_error", extra={"code": msg.code})
        case Registered():
            pass


def cli(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="tumnis-daemon")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="dial in to Tumnis and run agent work")
    run.add_argument("--config", type=Path, default=Path("/etc/tumnis/daemon.toml"))
    args = parser.parse_args(argv)
    refuse_root()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(main(load_config(args.config)))


if __name__ == "__main__":
    cli()
