"""Ingested client requests through Postgres, the provider chain and DBOS."""

from __future__ import annotations

import asyncio
import json
from importlib import import_module
from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest

from tumnis.core.adapters.errors import AdapterUnavailable
from tumnis.core.tenancy import use_workspace
from tumnis.modules.integrations import api
from tumnis.modules.integrations.tests.integration._connections import (
    advancing_sleep,
    rows,
    wait_for,
    wired,
)
from tumnis.modules.integrations.tests.integration._triage import RECORDINGS, Inbox, email, script
from tumnis.modules.tasks import api as tasks

if TYPE_CHECKING:
    from dbos import DBOS, DBOSClient

    from tests.fixtures import MasterKeyFile, WorkerKillerFactory

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket, pytest.mark.wp("P3-06")]


@pytest.mark.req("FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
async def test_matched_and_actionable_starts_proposal_run(inbox: Inbox, dbos: DBOS) -> None:
    """T-P3-06-04"""
    project = await inbox.project()
    assert await inbox.run(await inbox.ingest(email())) == "proposal_run"
    (request,) = inbox.proposals()
    assert request["project_id"] == str(project)
    assert request["context_item_id"]
    assert not inbox.reviews()


@pytest.mark.req("FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
async def test_unmatched_asks_which_project(inbox: Inbox, dbos: DBOS) -> None:
    """T-P3-06-05"""
    project = await inbox.project()
    script(inbox.jev, "unknown")
    assert (
        await inbox.run(await inbox.ingest(email(sender="unknown@example.net"))) == "review_project"
    )
    (review,) = inbox.reviews()
    assert review["kind"] == "project_match"
    assert not inbox.proposals()
    with use_workspace(inbox.ctx):
        await tasks.decide_review_item(
            review["id"],
            action="answer",
            payload={"project_id": str(project)},
            snooze_until=None,
            version=review["version"],
            actor=inbox.ctx.actor,
            now=inbox.clock.now(),
        )
    assert [r["project_id"] for r in inbox.proposals()] == [str(project)]


@pytest.mark.req("FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
async def test_same_email_two_mailboxes_same_project_once(inbox: Inbox, dbos: DBOS) -> None:
    """T-P3-06-06"""
    project = await inbox.project()
    second = email()
    second.payload["messages"][0]["messageId"] = "different-mailbox-id"
    first_event, second_event = await inbox.ingest(email()), await inbox.ingest(second)
    routes = await asyncio.gather(inbox.run(first_event), inbox.run(second_event))
    assert set(routes) == {"proposal_run", "duplicate_item"}
    assert len(inbox.proposals()) == 1
    assert [c.point for c in inbox.jev.calls].count("project_match") == 1
    assert len(rows(inbox.db, "SELECT * FROM messages")) == 2
    assert (
        len(
            rows(
                inbox.db,
                "SELECT DISTINCT target_id FROM context_items "
                "WHERE owner_type='project' AND owner_id=%s",
                project,
            )
        )
        == 2
    )


@pytest.mark.req("FR-11.4", "FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
async def test_local_only_project_items_never_reach_jev(inbox: Inbox, dbos: DBOS) -> None:
    """T-P3-06-08"""
    await inbox.project(private=True)
    assert await inbox.run(await inbox.ingest(email())) == "proposal_run"
    assert inbox.jev.calls == []
    assert [c.point for c in inbox.local.calls] == ["project_match", "actionability"]
    assert [r["provider"] for r in rows(inbox.db, "SELECT provider FROM decision_log")] == [
        "vllm",
        "vllm",
    ]


@pytest.mark.req("FR-11.3")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
async def test_decisions_down_goes_to_review(inbox: Inbox, dbos: DBOS) -> None:
    """T-P3-06-09"""
    await inbox.project()
    for provider in (inbox.jev, inbox.local):
        provider.script(
            "project_match", fail=AdapterUnavailable(provider.provider, "ask", "offline")
        )
    assert await inbox.run(await inbox.ingest(email())) == "review_project"
    assert [r["kind"] for r in inbox.reviews()] == ["project_match"]
    assert not inbox.proposals()


@pytest.mark.slow
@pytest.mark.req("FR-11.9")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
async def test_triage_burst_stays_under_jev_limit(
    inbox: Inbox, dbos: DBOS, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-P3-06-11"""
    limiter = import_module("tumnis.modules.decisions.limiter")
    await inbox.project()
    targets = await inbox.targets(await inbox.ingest(*(email(n) for n in range(2000))))
    limiter.limiter_for(
        limiter.credential_fingerprint(f"workspace:{inbox.workspace.id}"),
        clock=inbox.clock,
        sleep=advancing_sleep(inbox.clock),
    )
    times = []
    ask = inbox.jev.ask

    async def timed(*args: Any, **kwargs: Any) -> Any:
        times.append(inbox.clock.now())
        return await ask(*args, **kwargs)

    monkeypatch.setattr(inbox.jev, "ask", timed)
    wf = import_module("tumnis.modules.integrations.workflows")
    with wired(inbox.clock):
        for t in targets:
            assert (
                await wf.triage_item(
                    str(inbox.workspace.id), t.item_type, str(t.item_id), t.content_version
                )
                == "proposal_run"
            )
    assert len(inbox.proposals()) == 2000
    assert len(times) >= 2000
    assert all((b - a).total_seconds() >= 60 for a, b in zip(times, times[1200:], strict=False))


@pytest.mark.req("REL-3")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
async def test_replayed_event_triages_once(
    inbox: Inbox, dbos: DBOS, dbos_client: DBOSClient
) -> None:
    """T-P3-06-12"""
    await inbox.project()
    event = await inbox.ingest(email())
    subscriber = import_module("tumnis.modules.integrations.events").triage_ingested
    await subscriber(event)
    await subscriber(event)
    (target,) = await inbox.targets(event)
    assert (
        await wait_for(
            dbos_client, f"triage:{target.item_type}:{target.item_id}:{target.content_version}"
        )
        == "SUCCESS"
    )
    assert len(rows(inbox.db, "SELECT * FROM triage_items")) == len(inbox.proposals()) == 1


@pytest.mark.req("FR-11.5")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
async def test_every_triage_decision_logged(inbox: Inbox, dbos: DBOS) -> None:
    """T-P3-06-13"""
    await inbox.project()
    await inbox.run(await inbox.ingest(email()))
    log = rows(inbox.db, "SELECT * FROM decision_log")
    assert sorted(r["decision_point"] for r in log) == ["actionability", "project_match"]
    assert all(
        r["model_version"] and r["outcome"] == "applied" and r["subject_type"] == "message"
        for r in log
    )


@pytest.mark.req("REL-3")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
async def test_triage_resumes_after_commit(
    inbox: Inbox, worker_killer: WorkerKillerFactory, master_key_file: MasterKeyFile
) -> None:
    """T-P3-06-15"""
    await inbox.project()
    (t,) = await inbox.targets(await inbox.ingest(email()))
    killer = worker_killer("triage.after_commit", events=0)
    job = f"triage:{t.item_type}:{t.item_id}:{t.content_version}"
    code = await killer.enqueue_until_killed(
        queue_name="decisions",
        workflow_name="triage_item",
        workflow_id=job,
        args=(str(inbox.workspace.id), t.item_type, str(t.item_id), t.content_version),
    )
    assert code == 137, killer.log_tail()
    assert await killer.restart_until_done(job) == "SUCCESS", killer.log_tail()
    assert len(rows(inbox.db, "SELECT * FROM triage_items")) == 1
    assert len(inbox.reviews()) == 1


@pytest.mark.req("FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
async def test_only_latest_incoming_and_edited_notes(inbox: Inbox, dbos: DBOS) -> None:
    """T-P3-06-16"""

    await inbox.project()
    thread = email()
    thread.payload["messages"].append(
        {
            **thread.payload["messages"][0],
            "messageId": "out",
            "from": "me@example.com",
            "date": "2026-03-09T11:59:00Z",
            "messageKey": "out",
        }
    )
    assert await inbox.run(await inbox.ingest(thread)) == "context_only"
    assert not inbox.proposals()
    note = api.RawItem.model_validate(
        json.loads((RECORDINGS / "granola/basic_plan.json").read_text())["raw"]
    )
    event = await inbox.ingest(note)
    assert await inbox.run(event) == "proposal_run"
    note.payload["summary"] = "Updated"
    script(inbox.jev, actionable=0.5)
    edit = await inbox.ingest(note, cid=UUID(event.payload["connection_id"]))
    assert await inbox.run(edit) == "review_actionable"
    (review,) = inbox.reviews()
    assert review["kind"] == "actionability_check"
    with use_workspace(inbox.ctx):
        await tasks.decide_review_item(
            review["id"],
            action="reject",
            payload=None,
            snooze_until=None,
            version=review["version"],
            actor=inbox.ctx.actor,
            now=inbox.clock.now(),
        )
    assert len(inbox.proposals()) == 1
    assert rows(inbox.db, "SELECT route FROM triage_items WHERE reviewed_by IS NOT NULL") == [
        {"route": "context_only"}
    ]
