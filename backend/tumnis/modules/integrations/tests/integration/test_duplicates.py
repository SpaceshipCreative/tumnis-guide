from __future__ import annotations

from importlib import import_module
from uuid import uuid4

import pytest

from tests.fixtures import make_envelope
from tumnis.core.tenancy import tenant_session, use_workspace
from tumnis.modules.integrations.tests.integration._triage import Inbox
from tumnis.modules.search import api as search
from tumnis.modules.tasks import api as tasks

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]


@pytest.mark.wp("P3-06")
@pytest.mark.req("FR-11.4")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
async def test_duplicate_detected_against_open_tasks(inbox: Inbox) -> None:
    """T-P3-06-10"""
    project = await inbox.project()
    async with tenant_session(inbox.ctx) as s:
        for title in ("Print proof", "Print cover proof"):
            task = await tasks.create_task(
                s, inbox.ctx.actor, tasks.TaskCreate(project_id=project, title=title)
            )
            await search.index_event(
                s,
                make_envelope(
                    "task.created",
                    {"task_id": str(task.id), "project_id": str(project), "doc": {"title": title}},
                    inbox.workspace,
                ),
            )
    inbox.jev.script(
        "duplicate",
        {"dup_1": {"type": "noul", "noul": 0.92}, "dup_2": {"type": "noul", "noul": 0.8}},
    )
    api = import_module("tumnis.modules.integrations.api")
    with use_workspace(inbox.ctx):
        draft = api.ProposalDraft(id=uuid4(), title="Print", first_action="proof")
        hits = await api.check_duplicates(draft, project)
    assert len(hits) == 1
    assert hits[0].probability == 0.92
    assert [c.point for c in inbox.jev.calls] == ["duplicate"]
    assert set(inbox.jev.calls[0].request.questions) == {"dup_1", "dup_2"}
