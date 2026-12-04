"""Performance and regression tests for #233: runner OOM, SQLite outbox optimization,
touched_files debouncing, and jev-mcp client reuse."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import stat
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest

from tumnis_daemon import outbox as outbox_mod
from tumnis_daemon import runner
from tumnis_daemon.config import DaemonConfig
from tumnis_daemon.protocol import Run, envelope, make_stream
from tumnis_daemon.state import StateStore


def _run_msg() -> Run:
    run_id = uuid.uuid4()
    return Run(
        **envelope(f"run:{run_id}"),
        run_id=run_id,
        profile="acme-site",
        skill="work",
        packet={"prompt_text": "hello"},
        output_schema={"family": "results", "name": "task_result", "version": 1},
        workdir_policy="none",
        timeout_s=30,
    )


@pytest.mark.req("PERF-1", "REL-2")
@pytest.mark.wp("P2-07")
async def test_issue_233_execute_streams_without_buffering_all_events(
    cfg: DaemonConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-ISSUE-233-01
    `runner.execute` tracks only the latest terminal `result` record (passing an empty
    events list to `build_result`) instead of accumulating all stream-json events in RAM.
    """
    fake_hermes = tmp_path / "fake-hermes"
    fake_hermes.write_text(
        f"#!{sys.executable}\n"
        "import json\n"
        "for i in range(50):\n"
        "    print(json.dumps({'type': 'assistant', 'text': f'line-{i}'}), flush=True)\n"
        "out = json.dumps({'ok': True})\n"
        "print(json.dumps({'type': 'result', 'text': out}), flush=True)\n",
        encoding="utf-8",
    )
    fake_hermes.chmod(stat.S_IRWXU)
    local_cfg = dataclasses.replace(cfg, hermes_bin=str(fake_hermes))

    seen_events_arg: list[int] = []
    orig_build = runner.build_result

    def spy_build(msg: Any, events: list[dict[str, Any]], final: Any, **kw: Any) -> Any:
        seen_events_arg.append(len(events))
        return orig_build(msg, events, final, **kw)

    monkeypatch.setattr(runner, "build_result", spy_build)
    streamed = 0

    async def on_rec(_r: dict[str, Any]) -> None:
        nonlocal streamed
        streamed += 1

    res = await asyncio.wait_for(runner.execute(_run_msg(), local_cfg, on_record=on_rec), timeout=5)
    assert res.status == "succeeded"
    assert res.output_json == {"ok": True}
    assert streamed == 51
    assert seen_events_arg == [0]


@pytest.mark.req("PERF-1", "REL-2")
@pytest.mark.wp("P2-07")
def test_issue_233_outbox_indexes_incremental_total_and_batched_replay(tmp_path: Path) -> None:
    """T-ISSUE-233-02
    `Outbox` creates eviction/gap indexes, maintains `_total_bytes` incrementally across
    `put`/`ack`/eviction, and streams `iter_unacked` in bounded batches.
    """
    ob = outbox_mod.Outbox(tmp_path / "state.db", max_bytes=50_000)
    try:
        idx_names = {
            row[0]
            for row in ob._db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'outbox'"
            ).fetchall()
        }
        assert "ix_outbox_evict" in idx_names
        assert "ix_outbox_gap" in idx_names

        run_id = uuid.uuid4()
        ids: list[str] = []
        for seq in range(1, 8):
            m = json.loads(
                make_stream(run_id, f"run:{run_id}", seq, "log", f"msg-{seq}").model_dump_json()
            )
            ids.append(m["message_id"])
            ob.put(m)

        sql_total = ob._db.execute("SELECT COALESCE(SUM(size), 0) FROM outbox").fetchone()[0]
        assert ob._total() == sql_total

        replayed = list(ob.iter_unacked(batch_size=2))
        assert [m["seq"] for m in replayed] == list(range(1, 8))

        ob.ack(ids[:3])
        sql_total_after = ob._db.execute("SELECT COALESCE(SUM(size), 0) FROM outbox").fetchone()[0]
        assert ob._total() == sql_total_after
    finally:
        ob.close()

    # Also verify incremental _total_bytes stays exact across eviction + gap merging.
    small = outbox_mod.Outbox(tmp_path / "small.db", max_bytes=1000)
    try:
        run_id2 = uuid.uuid4()
        for seq in range(1, 10):
            m = json.loads(
                make_stream(run_id2, f"run:{run_id2}", seq, "log", "x" * 120).model_dump_json()
            )
            small.put(m)
        small_sql = small._db.execute("SELECT COALESCE(SUM(size), 0) FROM outbox").fetchone()[0]
        assert small._total() == small_sql
    finally:
        small.close()


@pytest.mark.req("PERF-1", "FR-5.11")
@pytest.mark.wp("P2-07")
async def test_issue_233_run_stream_debounces_touched_files_and_flushes_on_force(
    cfg: DaemonConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-ISSUE-233-03
    `_RunStream.files()` debounces rapid tool-call git status scans, while `force=True`
    at end of run flushes any newly touched files.
    """
    state = StateStore(cfg.state_dir)
    state.protocol_version = 2
    try:
        calls = 0

        async def spy_touched(_wt: Path) -> list[str]:
            nonlocal calls
            calls += 1
            return ["a.py"] if calls == 1 else ["a.py", "b.py"]

        monkeypatch.setattr(runner, "touched_files", spy_touched)
        stream = runner._RunStream(_run_msg(), state, tmp_path, debounce_s=60.0)
        await stream.record({"type": "tool_use", "name": "edit", "input": {}})
        await stream.record({"type": "tool_use", "name": "edit", "input": {}})
        await stream.record({"type": "tool_use", "name": "edit", "input": {}})
        assert calls == 1
        assert stream.touched == {"a.py"}

        await stream.files(force=True)
        assert calls == 2
        assert stream.touched == {"a.py", "b.py"}
    finally:
        state.close()
