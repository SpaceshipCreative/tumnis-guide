"""The folder backup manifest (P1-15, REL-1): every Tumnis-made folder is backed up; an
existing folder only when the project opted in."""

from __future__ import annotations

from typing import TYPE_CHECKING

import psycopg
import pytest

from tests._pg import OWNER
from tumnis.modules.knowledge.tests.integration._folder_runner import SELF_HOSTED

if TYPE_CHECKING:
    from pathlib import Path
    from uuid import UUID

    from tests._pg import DbUrls
    from tests._services import SftpEndpoint
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]


@pytest.mark.req("REL-1")
@pytest.mark.wp("P1-15")
async def test_manifest_includes_tumnis_made_and_opted_in_only(
    db: DbUrls, knowledge_ws: WorkspaceHandle, clock: FixedClock, tmp_location: Path
) -> None:
    """T-P1-15-11
    `backup_sources()` lists each Tumnis-made folder and each `existing` folder with
    `backup_opt_in`, as the path rclone copies from and a destination unique to the
    project under the backup remote; an existing folder without the opt-in is left out,
    and so is a deleted project folder.
    """
    from tumnis.core.tenancy import tenant_session  # noqa: PLC0415
    from tumnis.modules.knowledge import api as knowledge  # noqa: PLC0415
    from tumnis.modules.projects import api as projects  # noqa: PLC0415

    ws = knowledge_ws
    async with tenant_session(ws.ctx) as s:
        location = await knowledge.create_location(
            s,
            knowledge.LocationIn(name="disk", kind="server_path", root=str(tmp_location)),
            net=SELF_HOSTED,
        )
    ids: dict[str, UUID] = {}
    roots: dict[str, str] = {}
    for name in ("Made", "Existing", "Opted in", "Gone"):
        async with tenant_session(ws.ctx) as s:
            project = await projects.create_project(
                s, ws.ctx.actor, projects.ProjectCreate(name=name), now=clock.now()
            )
            folder = await knowledge.assign_project_folder(s, project.id)
        assert folder is not None
        ids[name], roots[name] = project.id, folder.root_path
    with psycopg.connect(db.libpq(OWNER)) as conn:
        conn.execute(
            "UPDATE project_folders SET mode = 'existing' WHERE project_id = ANY(%s)",
            ([ids["Existing"], ids["Opted in"]],),
        )
        conn.execute(
            "UPDATE project_folders SET backup_opt_in = true WHERE project_id = %s",
            (ids["Opted in"],),
        )
        conn.execute(
            "UPDATE project_folders SET deleted_at = now() WHERE project_id = %s", (ids["Gone"],)
        )

    async with tenant_session(ws.ctx) as s:
        sources = await knowledge.backup_sources(s)

    got = {(src.project_id, src.location_id, src.source, src.dest, src.mode) for src in sources}
    assert got == {
        (
            ids["Made"],
            location.id,
            f"{tmp_location}/{roots['Made']}",
            f"{ws.id}/{ids['Made']}",
            "tumnis_made",
        ),
        (
            ids["Opted in"],
            location.id,
            f"{tmp_location}/{roots['Opted in']}",
            f"{ws.id}/{ids['Opted in']}",
            "existing",
        ),
    }


@pytest.mark.req("REL-1", "FR-15.12")
@pytest.mark.wp("P3-14")
@pytest.mark.parametrize("absolute", [False, True])
async def test_audit_02_sftp_backup_names_the_remote_and_preserves_the_root(
    knowledge_ws: WorkspaceHandle, clock: FixedClock, sftp_server: SftpEndpoint, absolute: bool
) -> None:
    """T-P3-14-20
    Both home-relative and absolute roots must stay on the configured SFTP server.
    """
    from tumnis.core.tenancy import tenant_session  # noqa: PLC0415
    from tumnis.modules.knowledge import api as knowledge  # noqa: PLC0415
    from tumnis.modules.knowledge.tests._sftp import make_root  # noqa: PLC0415
    from tumnis.modules.knowledge.tests.integration._locations import (  # noqa: PLC0415
        pinned_sftp_location,
    )
    from tumnis.modules.projects import api as projects  # noqa: PLC0415

    root = await make_root(sftp_server)
    if absolute:
        root = "/" + root
    location, _ = await pinned_sftp_location(knowledge_ws, sftp_server, default=True, root=root)
    ctx = knowledge_ws.ctx
    async with tenant_session(ctx) as s:
        project = await projects.create_project(
            s, ctx.actor, projects.ProjectCreate(name="Client notes"), now=clock.now()
        )
        folder = await knowledge.assign_project_folder(s, project.id)
        [source] = await knowledge.backup_sources(s)

    assert folder is not None
    assert source.source == f"tumnis-{location.id}:{root}/{folder.root_path}"
    assert source.dest == f"{knowledge_ws.id}/{project.id}"
