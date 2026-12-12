"""Offline captures keep one task identity past response-cache expiry."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest

from tumnis.modules.tasks.tests.conftest import outbox

if TYPE_CHECKING:
    from tests._auth import SessionClient
    from tests._pg import DbUrls
    from tumnis.core.clock import FixedClock
    from tumnis.modules.tasks.tests.conftest import MakeProject

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]


@pytest.mark.req("FR-3.10", "REL-2")
@pytest.mark.wp("P0-25")
async def test_audit_04_lost_capture_response_after_expiry(
    session_client: SessionClient, make_project: MakeProject, db: DbUrls, clock: FixedClock
) -> None:
    """T-P0-25-15
    A capture is committed before its response is lost. Even after the ordinary replay
    record expires, a retry must reconcile with that task without duplicating events.
    """
    project = await make_project()
    body = {"title": "Call back", "project_id": str(project.id)}
    headers = {"Idempotency-Key": f"capture:{uuid.uuid4()}"}
    first = await session_client.post("/v1/tasks", json=body, headers=headers)
    assert first.status_code == 201, first.text
    original = first.json()["id"]

    clock.advance(hours=23)
    cached = await session_client.post("/v1/tasks", json=body, headers=headers)
    assert cached.headers["Idempotent-Replayed"] == "true"
    assert cached.json() == first.json()

    clock.advance(hours=2)
    late = await session_client.post("/v1/tasks", json=body, headers=headers)
    assert late.status_code == 201, late.text
    assert late.json()["id"] == original
    assert [e["task_id"] for e in outbox(db, "task.created")] == [original]

    other = await make_project(name="Another project")
    clock.advance(hours=25)
    mismatch = await session_client.post(
        "/v1/tasks", json={**body, "project_id": str(other.id)}, headers=headers
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["code"] == "idempotency_mismatch"

    intentional = await session_client.post(
        "/v1/tasks", json=body, headers={"Idempotency-Key": f"capture:{uuid.uuid4()}"}
    )
    assert intentional.status_code == 201
    assert intentional.json()["id"] != original
    assert len(outbox(db, "task.created")) == 2


@pytest.mark.req("FR-3.10", "REL-2")
@pytest.mark.wp("P0-25")
async def test_audit_04_late_capture_does_not_recreate_a_trashed_task(
    session_client: SessionClient, make_project: MakeProject, db: DbUrls, clock: FixedClock
) -> None:
    """T-P0-25-18"""
    project = await make_project()
    body = {"title": "Obsolete reminder", "project_id": str(project.id)}
    headers = {"Idempotency-Key": f"capture:{uuid.uuid4()}"}
    first = await session_client.post("/v1/tasks", json=body, headers=headers)
    assert first.status_code == 201
    task = first.json()
    removed = await session_client.request(
        "DELETE", f"/v1/tasks/{task['id']}", json={"version": task["version"]}
    )
    assert removed.status_code == 200, removed.text

    clock.advance(hours=25)
    late = await session_client.post("/v1/tasks", json=body, headers=headers)
    assert late.status_code == 404
    assert [e["task_id"] for e in outbox(db, "task.created")] == [task["id"]]
