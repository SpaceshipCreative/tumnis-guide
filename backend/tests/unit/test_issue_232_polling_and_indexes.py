"""Regression and performance tests for #232: event-driven long_poll_decision, keyset run
streaming, batched live pg_notify & digest context lookup, open-only review graph, persistent
Obsidian hash cache, and CONCURRENTLY HNSW index."""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from tumnis.core import live
from tumnis.core.clock import FixedClock
from tumnis.core.tenancy import WorkspaceContext
from tumnis.core.types import ActorRef
from tumnis.modules.agents import digest, human
from tumnis.modules.agents.adapters import hermes
from tumnis.modules.knowledge import embeddings
from tumnis.modules.knowledge.adapters.obsidian import folder as obs_folder
from tumnis.modules.tasks import review


@pytest.mark.req("PERF-1", "FR-5.6")
@pytest.mark.wp("P2-05")
async def test_issue_232_long_poll_decision_uses_dbos_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-232-01
    `long_poll_decision` waits on `dbos_client().get_event_async(workflow_id, 'decision')`
    rather than sleeping in a 0.5 s polling loop when `workflow_id` is known.
    """
    now = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)
    qid = uuid.uuid4()
    run_id = uuid.uuid4()
    pending = human.HumanWaitOut(
        id=qid,
        kind="question",
        run_id=run_id,
        status="pending",
        created_at=now,
    )
    answered = pending.model_copy(update={"status": "answered", "answer": "yes"})
    reads = 0
    event_waits: list[tuple[str, str]] = []

    async def fake_read(_ctx: Any, _kind: Any, _out: Any) -> tuple[human.HumanWaitOut, str | None]:
        nonlocal reads
        reads += 1
        return (pending, "question:wf-1") if reads == 1 else (answered, "question:wf-1")

    class FakeDbosClient:
        async def get_event_async(self, wf_id: str, key: str, *, timeout_seconds: float) -> str:
            event_waits.append((wf_id, key))
            return "answered"

    async def fail_sleep(_s: float) -> None:
        raise AssertionError("asyncio.sleep must not be used when DBOS event wait succeeds")

    monkeypatch.setattr(human, "_read_with_workflow", fake_read)
    monkeypatch.setattr(human.deadletter, "dbos_client", FakeDbosClient)
    monkeypatch.setattr(human.asyncio, "sleep", fail_sleep)

    ctx = WorkspaceContext(uuid.uuid4(), ActorRef(f"user:{uuid.uuid4()}"))
    out = await human.long_poll_decision(ctx, "question", pending)
    assert out.status == "answered"
    assert event_waits == [("question:wf-1", "decision")]
    assert reads == 2


@pytest.mark.req("PERF-1", "FR-5.11")
@pytest.mark.wp("P2-07")
async def test_issue_232_daemon_transport_events_after_uses_keyset_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-232-02
    `DaemonTransport._events_after` adds a `(created_at, id) > cursor` keyset predicate on
    subsequent calls so streaming never re-reads prior run events.
    """
    now = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)
    run_id = uuid.uuid4()
    ev_id = uuid.uuid4()
    msg_id = uuid.uuid4()
    compiled_sqls: list[str] = []

    class FakeMappings:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self._rows = rows

        def all(self) -> list[dict[str, Any]]:
            return self._rows

    class FakeResult:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self._rows = rows

        def mappings(self) -> FakeMappings:
            return FakeMappings(self._rows)

    call_n = 0

    class FakeSession:
        async def execute(self, stmt: Any) -> FakeResult:
            nonlocal call_n
            call_n += 1
            compiled_sqls.append(str(stmt))
            if call_n == 1:
                return FakeResult(
                    [
                        {
                            "id": ev_id,
                            "run_id": run_id,
                            "message_id": msg_id,
                            "kind": "log",
                            "payload": {"text": "line 1"},
                            "created_at": now,
                        }
                    ]
                )
            return FakeResult([])

    @contextlib.asynccontextmanager
    async def fake_tenant_session(_ctx: Any) -> AsyncIterator[FakeSession]:
        yield FakeSession()

    monkeypatch.setattr(hermes, "tenant_session", fake_tenant_session)
    ctx = WorkspaceContext(uuid.uuid4(), ActorRef(f"user:{uuid.uuid4()}"))
    transport = hermes.DaemonTransport(ctx, FixedClock(now))
    seen: set[uuid.UUID] = set()
    first, cursor = await transport._events_after(run_id, seen, None)
    assert len(first) == 1
    assert cursor == (now, ev_id)
    second, cursor2 = await transport._events_after(run_id, seen, cursor)
    assert second == []
    assert cursor2 == cursor
    assert ">" in compiled_sqls[1]


@pytest.mark.req("PERF-1", "R-05")
@pytest.mark.wp("P0-22")
def test_issue_232_live_emit_marked_batches_pg_notify() -> None:
    """T-ISSUE-232-03
    `core.live._emit_marked` batches all marked entities in a commit into a single
    `unnest(...)` SQL execution instead of N+1 round trips.
    """
    executed: list[tuple[str, dict[str, Any]]] = []

    class FakeConn:
        def execute(self, stmt: Any, params: dict[str, Any]) -> None:
            executed.append((str(stmt), params))

    class FakeSession:
        def __init__(self) -> None:
            self.info: dict[str, Any] = {}

        def connection(self) -> FakeConn:
            return FakeConn()

    s = FakeSession()
    s.info = {live._MARKS: {("task", "1"), ("task", "2"), ("project", "3")}}
    live._emit_marked(s)  # type: ignore[arg-type]
    assert len(executed) == 1
    sql_text, params = executed[0]
    assert "unnest" in sql_text
    assert params["entities"] == ["project", "task", "task"]
    assert params["ids"] == ["3", "1", "2"]


@pytest.mark.req("PERF-1", "FR-13.1")
@pytest.mark.wp("P2-03")
async def test_issue_232_read_digest_batches_context_item_texts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-232-04
    `agents.digest.read_digest` fetches all `context_linked` items on a page in a single
    batched `integrations.context_item_texts` call instead of one query per entry.
    """
    now = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)
    c1, c2 = uuid.uuid4(), uuid.uuid4()
    batch_calls: list[list[uuid.UUID]] = []

    async def spy_texts(_s: Any, ids: list[uuid.UUID], *, project_ids: Any = None) -> list[Any]:
        del project_ids
        batch_calls.append(list(ids))
        return []

    class FakeMappings:
        def all(self) -> list[dict[str, Any]]:
            return [
                {
                    "id": uuid.uuid4(),
                    "event_id": uuid.uuid4(),
                    "kind": "context_linked",
                    "scope": "workspace",
                    "project_id": None,
                    "task_id": None,
                    "occurred_at": now,
                    "data": {"context_item_id": str(c1)},
                    "tx": 1,
                    "seq": 1,
                },
                {
                    "id": uuid.uuid4(),
                    "event_id": uuid.uuid4(),
                    "kind": "context_linked",
                    "scope": "workspace",
                    "project_id": None,
                    "task_id": None,
                    "occurred_at": now,
                    "data": {"context_item_id": str(c2)},
                    "tx": 1,
                    "seq": 2,
                },
            ]

    class FakeResult:
        def mappings(self) -> FakeMappings:
            return FakeMappings()

    class FakeSession:
        async def execute(self, *_a: Any, **_kw: Any) -> FakeResult:
            return FakeResult()

    async def fake_key(_s: Any, _ws: uuid.UUID, _purpose: str) -> bytes:
        return b"k" * 32

    async def fake_lock(_s: Any, _cid: uuid.UUID, _kn: str) -> tuple[Any, Any]:
        return digest.Pos(0, 0), digest.Pos(0, 0)

    monkeypatch.setattr(digest.integrations, "context_item_texts", spy_texts)
    monkeypatch.setattr(digest.settings_store, "purpose_key", fake_key)
    monkeypatch.setattr(digest, "_lock_cursor", fake_lock)

    ctx = WorkspaceContext(uuid.uuid4(), ActorRef(f"user:{uuid.uuid4()}"))
    out = await digest.read_digest(
        FakeSession(),  # type: ignore[arg-type]
        ctx,
        consumer_id=uuid.uuid4(),
        scope="workspace",
        project_id=None,
        since=None,
    )
    assert len(out.entries) == 2
    assert batch_calls == [[c1, c2]]


@pytest.mark.req("PERF-1")
@pytest.mark.wp("P0-18")
async def test_issue_232_review_graph_skips_done_tasks_for_workspace_scope() -> None:
    """T-ISSUE-232-05
    `tasks.review._graph` filters out `done` tasks in SQL for workspace/project impact
    scopes so historical completed tasks are not loaded on every task edit.
    """
    seen_sql: list[str] = []

    class FakeResult:
        def all(self) -> list[Any]:
            return []

    class FakeSession:
        async def execute(self, stmt: Any) -> FakeResult:
            seen_sql.append(str(stmt))
            return FakeResult()

    await review._graph(FakeSession(), "workspace", None)  # type: ignore[arg-type]
    assert "tasks.status !=" in seen_sql[0]


@pytest.mark.req("PERF-1", "FR-15.10")
@pytest.mark.wp("P3-12")
def test_issue_232_obsidian_vault_hash_cache_persists_across_instances(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-ISSUE-232-06
    `VaultFiles` shares a bounded process-wide hash cache so unchanged vault files are
    not re-hashed when a fresh `FolderReader` / `VaultFiles` runs on the next sync.
    """
    note = tmp_path / "note.md"
    note.write_text("# hello\n", encoding="utf-8")
    hash_calls = 0
    orig_hash = obs_folder._hash

    def spy_hash(fd: int) -> str:
        nonlocal hash_calls
        hash_calls += 1
        return orig_hash(fd)

    monkeypatch.setattr(obs_folder, "_hash", spy_hash)
    first = obs_folder.VaultFiles(tmp_path).list_files()
    second = obs_folder.VaultFiles(tmp_path).list_files()
    assert len(first) == 1
    assert first[0].etag == second[0].etag
    assert hash_calls == 1


@pytest.mark.req("PERF-1", "REL-4")
@pytest.mark.wp("P3-10")
def test_issue_232_hnsw_index_uses_concurrently(monkeypatch: pytest.MonkeyPatch) -> None:
    """T-ISSUE-232-07
    `knowledge.embeddings.create_embedding_index` issues `CREATE INDEX CONCURRENTLY`.
    """
    ddls: list[str] = []

    class FakeCursor:
        def fetchone(self) -> None:
            return None

    class FakeConn:
        def __enter__(self) -> FakeConn:
            return self

        def __exit__(self, *_a: Any) -> None:
            return None

        def execute(self, stmt: Any, *_a: Any) -> FakeCursor:
            ddls.append(str(stmt))
            return FakeCursor()

    import psycopg  # noqa: PLC0415

    monkeypatch.setattr(psycopg, "connect", lambda *_a, **_kw: FakeConn())
    embeddings.create_embedding_index("postgresql://user:pw@localhost/db", "BAAI/bge-m3", 1024)
    assert any("CREATE INDEX CONCURRENTLY IF NOT EXISTS" in s for s in ddls)
