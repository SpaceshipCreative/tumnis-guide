"""Daemon reliability: queued cancel, shutdown, replay ordering, mirrors, archive (#228)."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import signal
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from tumnis_daemon import archive, main, worktree
from tumnis_daemon.config import DaemonConfig
from tumnis_daemon.protocol import (
    Archive,
    Cancel,
    Registered,
    RepoLocation,
    Run,
    envelope,
    make_stream,
)
from tumnis_daemon.state import StateStore


def _run_msg(run_id: uuid.UUID, profile: str = "acme-site") -> Run:
    return Run(
        **envelope(f"run:{run_id}"),
        run_id=run_id,
        profile=profile,
        skill="work",
        packet={"prompt_text": "hello"},
        output_schema={"family": "results", "name": "task_result", "version": 1},
        workdir_policy="none",
        timeout_s=30,
    )


@pytest.mark.req("REL-2", "FR-5.11")
@pytest.mark.wp("P2-07")
async def test_issue_228_cancel_queued_run_before_semaphore_acquired(
    cfg: DaemonConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-228-01
    A `Cancel` arriving while a claimed run is waiting on `max_concurrent_runs` cancels
    that run immediately with a `cancelled` result and never launches `run_skill`.
    """
    state = StateStore(cfg.state_dir)
    state.protocol_version = 2
    sent: list[dict[str, Any]] = []

    class SpyWs:
        async def send(self, frame: str) -> None:
            sent.append(json.loads(frame))

    state.ws = SpyWs()
    runs = asyncio.Semaphore(1)
    await runs.acquire()  # occupy the single concurrency slot

    launched: list[uuid.UUID] = []

    async def spy_run_skill(msg: Run, _state: StateStore, _cfg: DaemonConfig) -> None:
        launched.append(msg.run_id)

    monkeypatch.setattr(main, "run_skill", spy_run_skill)

    tasks: set[asyncio.Task[None]] = set()
    run_id = uuid.uuid4()
    main._handle(_run_msg(run_id), state, runs, tasks, cfg)
    await asyncio.sleep(0)  # queued task is now waiting on the semaphore

    cancel = Cancel(
        **envelope(f"run:{run_id}"),
        run_id=run_id,
        reason="user_cancelled",
    )
    main._handle(cancel, state, runs, tasks, cfg)
    await asyncio.wait_for(asyncio.gather(*list(tasks)), timeout=2.0)

    runs.release()
    state.close()

    assert launched == []
    results = [m for m in sent if m.get("type") == "result" and m.get("run_id") == str(run_id)]
    assert len(results) == 1
    assert results[0]["status"] == "cancelled"


@pytest.mark.req("REL-2", "FR-5.11")
@pytest.mark.wp("P2-07")
async def test_issue_228_replay_before_ws_and_clean_close_wakes_heartbeat(
    cfg: DaemonConfig,
) -> None:
    """T-ISSUE-228-02
    `_session` replays unacked outbox frames before exposing `state.ws` to live tasks, and
    returns promptly when the WebSocket closes cleanly instead of stalling on `heartbeat_loop`.
    """
    state = StateStore(cfg.state_dir)
    ws_during_replay: list[Any] = []
    orig_replay = state.replay_unacked

    async def spy_replay(ws: Any) -> None:
        ws_during_replay.append(state.ws)
        await orig_replay(ws)

    state.replay_unacked = spy_replay  # type: ignore[method-assign]

    reg = Registered(
        **envelope("reg"),
        runner_id=uuid.uuid4(),
        heartbeat_interval_s=15,
        protocol_version=2,
    )

    class CleanCloseWs:
        def __init__(self) -> None:
            self.sent: list[str] = []

        async def send(self, frame: str) -> None:
            self.sent.append(frame)

        async def recv(self) -> str:
            return reg.model_dump_json()

        async def close(self) -> None:
            return None

        def __aiter__(self) -> CleanCloseWs:
            return self

        async def __anext__(self) -> str:
            raise StopAsyncIteration

    ws = CleanCloseWs()
    await asyncio.wait_for(
        main._session(
            ws,  # type: ignore[arg-type]
            state=state,
            runs=asyncio.Semaphore(1),
            tasks=set(),
            cfg=cfg,
            hermes="1.0.0",
        ),
        timeout=2.0,
    )
    state.close()
    assert ws_during_replay == [None]


@pytest.mark.req("REL-2", "FR-5.11")
@pytest.mark.wp("P2-07")
async def test_issue_228_outbox_eviction_sends_gap_immediately(cfg: DaemonConfig) -> None:
    """T-ISSUE-228-03
    When outbox size eviction drops log frames while connected, the resulting `gap` status
    notice is sent immediately over the live socket rather than waiting until reconnect.
    """
    state = StateStore(cfg.state_dir, outbox_max_bytes=500)
    state.protocol_version = 2
    sent: list[dict[str, Any]] = []

    class SpyWs:
        async def send(self, frame: str) -> None:
            sent.append(json.loads(frame))

    state.ws = SpyWs()
    run_id = uuid.uuid4()
    for seq in range(1, 6):
        await state.send_reliably(make_stream(run_id, f"run:{run_id}", seq, "log", "x" * 180))
    state.close()

    gaps = [m for m in sent if m.get("type") == "status" and m.get("state") == "gap"]
    assert gaps


@pytest.mark.req("SEC-8", "R-26")
@pytest.mark.wp("P2-07")
def test_issue_228_allowed_roots_accumulates_multiple_readwritepaths(
    cfg: DaemonConfig, tmp_path: Path
) -> None:
    """T-ISSUE-228-04
    `worktree.allowed_roots` accumulates entries across multiple `ReadWritePaths=` lines in
    the systemd drop-in instead of discarding all but the last line.
    """
    dir_a = tmp_path / "repo_a"
    dir_b = tmp_path / "repo_b"
    dir_a.mkdir()
    dir_b.mkdir()
    local_cfg = dataclasses.replace(cfg, paths_dropin=tmp_path / "paths.conf")
    local_cfg.paths_dropin.write_text(
        f"[Service]\nReadWritePaths={dir_a}\nReadWritePaths={dir_b}\n",
        encoding="utf-8",
    )
    roots = worktree.allowed_roots(local_cfg)
    assert dir_a.resolve() in roots
    assert dir_b.resolve() in roots


@pytest.mark.req("REL-2", "SEC-8")
@pytest.mark.wp("P2-07")
def test_issue_228_failed_mirror_clone_leaves_no_partial_mirror(
    cfg: DaemonConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-ISSUE-228-05
    A failed initial `git clone --mirror` cleans up its temp directory and never leaves a
    corrupted partial mirror directory at `mirror_path(cfg, url)`.
    """
    url = "https://github.com/example/repo.git"
    mirror = worktree.mirror_path(cfg, url)

    def failing_git(_cwd: Path | None, *args: str, **_kwargs: Any) -> str:
        if "clone" in args:
            dest = Path(args[-1])
            dest.mkdir(parents=True, exist_ok=True)
            (dest / "HEAD").write_text("partial")
            raise subprocess.CalledProcessError(128, ["git", *args])
        return ""

    monkeypatch.setattr(worktree, "_git", failing_git)
    with pytest.raises(subprocess.CalledProcessError):
        worktree.prepare(cfg, str(uuid.uuid4()), RepoLocation(clone_url=url))
    assert not mirror.exists()


@pytest.mark.req("FR-5.10", "REL-2")
@pytest.mark.wp("P2-18")
async def test_issue_228_archive_replay_rejects_mismatched_profile(
    cfg: DaemonConfig, tmp_path: Path
) -> None:
    """T-ISSUE-228-06
    Replaying an existing `archive_id` with a different `profile` name must be rejected
    (`invalid_name`) and must never delete the second profile's home directory.
    """
    local_cfg = dataclasses.replace(
        cfg,
        hermes_home=tmp_path / "hermes",
        hermes_profiles_dir=tmp_path / "hermes" / "profiles",
        agent_home=tmp_path / "agent",
    )
    home_a = archive._home(local_cfg, "alpha")
    home_b = archive._home(local_cfg, "beta")
    home_a.mkdir(parents=True)
    home_b.mkdir(parents=True)
    (home_a / "config.yaml").write_text("a: 1\n")
    (home_b / "config.yaml").write_text("b: 2\n")

    archive_id = str(uuid.uuid4())
    first = Archive(
        message_id=uuid.uuid4(),
        correlation_id="wf-1",
        sent_at=datetime.now(UTC),
        profile="alpha",
        archive_id=archive_id,
    )
    done_a = await archive.handle_archive(first, local_cfg)
    assert done_a.error_code is None
    assert not home_a.exists()

    second = Archive(
        message_id=uuid.uuid4(),
        correlation_id="wf-2",
        sent_at=datetime.now(UTC),
        profile="beta",
        archive_id=archive_id,
    )
    done_b = await archive.handle_archive(second, local_cfg)
    assert done_b.error_code == "invalid_name"
    assert home_b.is_dir()
    assert (home_b / "config.yaml").read_text() == "b: 2\n"


@pytest.mark.req("REL-2", "FR-5.11")
@pytest.mark.wp("P2-07")
async def test_issue_228_main_installs_sigterm_and_drains_tasks_before_state_close(
    cfg: DaemonConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-ISSUE-228-07
    `main` installs a `SIGTERM` handler and cancels/awaits background tasks before closing
    the SQLite `StateStore`.
    """
    events: list[str] = []
    installed_sigs: list[signal.Signals] = []
    loop = asyncio.get_running_loop()
    orig_add = loop.add_signal_handler
    orig_remove = loop.remove_signal_handler

    def spy_add(sig: Any, cb: Any, *args: Any) -> None:
        installed_sigs.append(sig)
        orig_add(sig, cb, *args)

    monkeypatch.setattr(loop, "add_signal_handler", spy_add)
    monkeypatch.setattr(loop, "remove_signal_handler", orig_remove)

    orig_close = StateStore.close

    def spy_close(self: StateStore) -> None:
        events.append("state_close")
        orig_close(self)

    monkeypatch.setattr(StateStore, "close", spy_close)

    async def fake_session(
        _ws: Any, *, tasks: set[asyncio.Task[None]], stop: asyncio.Event | None = None, **_kw: Any
    ) -> None:
        async def bg() -> None:
            try:
                await asyncio.sleep(60)
            finally:
                events.append("task_done")

        main._spawn(tasks, bg())
        await asyncio.sleep(0)
        if stop is not None:
            stop.set()

    class OneConn:
        def __init__(self) -> None:
            self._done = False

        def __aiter__(self) -> OneConn:
            return self

        async def __anext__(self) -> Any:
            if self._done:
                raise StopAsyncIteration
            self._done = True
            return object()

    async def fake_hermes_version(_cfg: DaemonConfig) -> str:
        return "1.0.0"

    monkeypatch.setattr(main, "connect", lambda *_a, **_kw: OneConn())
    monkeypatch.setattr(main, "_session", fake_session)
    monkeypatch.setattr(main, "hermes_version", fake_hermes_version)

    await asyncio.wait_for(main.main(cfg), timeout=2.0)
    assert signal.SIGTERM in installed_sigs
    assert events == ["task_done", "state_close"]
