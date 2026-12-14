"""Session-only Google Drive links. The worker verifies every selected file with Drive."""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import Table, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from tumnis.core.errors import ProblemError
from tumnis.core.live import mark_changed
from tumnis.core.tenancy import WorkspaceContext
from tumnis.core.versioning import NotFound
from tumnis.modules.calendar import api as calendar
from tumnis.modules.knowledge import rules
from tumnis.modules.knowledge.models import Document, GoogleDriveLink
from tumnis.modules.projects import api as projects

DriveID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,256}$")]
links: Table = GoogleDriveLink.__table__  # type: ignore[assignment]
docs: Table = Document.__table__  # type: ignore[assignment]


class GoogleAccountOut(BaseModel):
    connection_id: UUID
    google_email: str
    picker_granted: bool
    folder_granted: bool


class GoogleLinkOut(BaseModel):
    id: UUID
    connection_id: UUID
    project_id: UUID
    file_id: str
    folder: bool
    name: str
    status: str
    status_detail: str | None
    document_id: UUID | None
    provider_url: str | None
    last_sync_at: datetime | None


class GoogleSourcesOut(BaseModel):
    project_name: str
    accounts: list[GoogleAccountOut]
    client_id: str
    picker_api_key: str
    project_number: str
    folder_mode_allowed: bool
    links: list[GoogleLinkOut]


class GoogleAuthorizeIn(BaseModel, extra="forbid"):
    connection_id: UUID
    folder: bool = False


class GoogleAuthorizeOut(BaseModel):
    url: str


class GoogleFileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: DriveID
    name: str = Field(min_length=1, max_length=1024)
    mime_type: str = Field(alias="mimeType")

    @field_validator("mime_type")
    @classmethod
    def workspace_file(cls, mime: str) -> str:
        if rules.export_mime_for(mime) is None:
            raise ValueError("Choose a Google Doc, Sheet or Slide presentation.")
        return mime


class GooglePicksIn(BaseModel, extra="forbid"):
    connection_id: UUID
    project_id: UUID
    files: list[GoogleFileIn] = Field(min_length=1, max_length=100)


class GoogleFolderIn(BaseModel, extra="forbid"):
    connection_id: UUID
    project_id: UUID
    folder_id: DriveID


def _folder_check(mode: str) -> None:
    if not rules.folder_mode_allowed(mode):
        raise ProblemError(
            403, "folder_mode_unavailable", "Folder imports require a self-hosted workspace."
        )


async def authorize(
    ctx: WorkspaceContext,
    s: AsyncSession,
    body: GoogleAuthorizeIn,
    *,
    mode: str,
    base_url: Callable[[], str],
    now: datetime,
) -> GoogleAuthorizeOut:
    if body.folder:
        _folder_check(mode)
    scope = calendar.DRIVE_READONLY_SCOPE if body.folder else calendar.DRIVE_FILE_SCOPE
    try:
        url = await calendar.request_scope(
            ctx, body.connection_id, scope, base_url=base_url(), now=now, session=s
        )
    except calendar.OAuthNotConfigured:
        raise ProblemError(
            404, "calendar_oauth_not_configured", "Set up Google in Calendar settings first."
        ) from None
    return GoogleAuthorizeOut(url=url)


async def _accounts(ctx: WorkspaceContext, s: AsyncSession, mode: str) -> list[GoogleAccountOut]:
    accounts = []
    for account in await calendar.list_accounts(ctx, session=s):
        tokens = await calendar.account_tokens(ctx, account.connection_id, session=s)
        scopes = (
            set((tokens.get("scope") or "").split()) if account.status == "connected" else set()
        )
        accounts.append(
            GoogleAccountOut(
                connection_id=account.connection_id,
                google_email=account.google_email,
                picker_granted=calendar.DRIVE_FILE_SCOPE in scopes,
                folder_granted=rules.folder_mode_allowed(mode)
                and calendar.DRIVE_READONLY_SCOPE in scopes,
            )
        )
    return accounts


async def list_sources(
    ctx: WorkspaceContext, s: AsyncSession, project_id: UUID, *, mode: str
) -> GoogleSourcesOut:
    project = await projects.get_project(s, project_id)
    rows = await s.execute(
        select(links, docs.c.provider_url)
        .outerjoin(docs, docs.c.id == links.c.document_id)
        .where(
            links.c.project_id == project_id,
            links.c.deleted_at.is_(None),
            links.c.parent_id.is_(None),
        )
        .order_by(links.c.name, links.c.id)
    )
    return GoogleSourcesOut(
        project_name=project.name,
        accounts=await _accounts(ctx, s, mode),
        folder_mode_allowed=rules.folder_mode_allowed(mode),
        links=[GoogleLinkOut.model_validate(dict(row)) for row in rows.mappings()],
        **await calendar.picker_config(ctx),
    )


async def add_link(
    s: AsyncSession,
    *,
    connection_id: UUID,
    project_id: UUID,
    file_id: str,
    name: str,
    folder: bool,
    parent_id: UUID | None = None,
) -> UUID | None:
    """One file per account. Never move an existing version history across projects."""
    owner = await s.scalar(
        select(docs.c.project_id).where(
            docs.c.connection_id == connection_id, docs.c.external_id == file_id
        )
    )
    if owner is not None and owner != project_id:
        return None
    created: UUID | None = await s.scalar(
        insert(links)
        .values(
            project_id=project_id,
            connection_id=connection_id,
            file_id=file_id,
            name=name,
            folder=folder,
            parent_id=parent_id,
        )
        .on_conflict_do_nothing(
            index_elements=[links.c.workspace_id, links.c.connection_id, links.c.file_id],
            index_where=links.c.deleted_at.is_(None),
        )
        .returning(links.c.id)
    )
    if created is not None:
        mark_changed(s, "project", project_id)
        return created
    existing: UUID | None = await s.scalar(
        select(links.c.id).where(
            links.c.project_id == project_id,
            links.c.connection_id == connection_id,
            links.c.file_id == file_id,
            links.c.folder == folder,
            links.c.parent_id == parent_id,
            links.c.deleted_at.is_(None),
        )
    )
    return existing


async def pick(
    ctx: WorkspaceContext,
    s: AsyncSession,
    body: GooglePicksIn | GoogleFolderIn,
    *,
    mode: str,
) -> GoogleSourcesOut:
    folder = isinstance(body, GoogleFolderIn)
    if folder:
        _folder_check(mode)
    project = await projects.get_project(s, body.project_id)
    if project.archived_at or project.archive_state:
        raise ProblemError(409, "project_archived", "Restore this project before linking files.")
    account = next(
        (a for a in await _accounts(ctx, s, mode) if a.connection_id == body.connection_id), None
    )
    if account is None:
        raise NotFound("calendar_accounts", body.connection_id)
    if not (account.folder_granted if folder else account.picker_granted):
        raise ProblemError(
            403, "drive_consent_required", "Grant this Google account access before linking."
        )
    picks = (
        [(body.folder_id, f"Drive folder · {body.folder_id}")]
        if isinstance(body, GoogleFolderIn)
        else [(file.id, file.name) for file in body.files]
    )
    for key, name in sorted(picks):
        link = await add_link(
            s,
            project_id=body.project_id,
            connection_id=body.connection_id,
            file_id=key,
            name=name,
            folder=folder,
        )
        if link is None:
            raise ProblemError(
                409, "drive_file_linked", "A file already belongs to another link or project."
            )
    return await list_sources(ctx, s, body.project_id, mode=mode)


async def trash(s: AsyncSession, ids: list[UUID], now: datetime) -> None:
    if ids:
        await s.execute(
            update(docs)
            .where(docs.c.id.in_(ids), docs.c.deleted_at.is_(None))
            .values(deleted_at=now)
        )


async def unlink(s: AsyncSession, link_id: UUID, *, now: datetime) -> None:
    live = links.c.deleted_at.is_(None)
    project_id = await s.scalar(
        select(links.c.project_id)
        .where(links.c.id == link_id, live, links.c.parent_id.is_(None))
        .with_for_update()
    )
    if project_id is None:
        raise NotFound("google_drive_links", link_id)
    documents = await s.scalars(
        update(links)
        .where(or_(links.c.id == link_id, links.c.parent_id == link_id), live)
        .values(deleted_at=now)
        .returning(links.c.document_id)
    )
    await trash(s, [doc for doc in documents if doc is not None], now)
    mark_changed(s, "project", project_id)
