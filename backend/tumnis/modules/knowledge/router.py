"""knowledge FastAPI router; thin calls into api.py.

The router takes no prefix: the brief read sits under /v1/projects/{id}/brief (P0-24), and
every other route spells out its /v1/knowledge path.

Storage locations (P1-14, FR-15.7), all `auth="session"` (the Settings screen):
`GET /knowledge/locations` (every location; a workspace has a handful, so a bare list),
`POST /knowledge/locations` (201), `POST /knowledge/locations/{storage_location_id}/test`
(test the connection now; drains queued writes when healthy), `POST
/knowledge/locations/{storage_location_id}/host-key` (P3-14: pin the SFTP server's key
when the fingerprint typed matches the key it shows; a reason when re-pinning), `POST
/knowledge/locations/{storage_location_id}/default` (versioned),
and `PUT /knowledge/projects/{project_id}/folder` (move an empty project folder to another
location). Each handler finds its row (404) before any rule about the body. Storage calls
take the deployment's SSRF policy from the settings.

S3 buckets as linked sources (P3-13, FR-15.11), `auth="session"` (Settings): `GET` and
`POST /knowledge/s3-sources` (201; the MinIO webhook token in the answer is shown once),
`GET` and `DELETE /knowledge/s3-sources/{connection_id}`. MinIO's bucket notifications
arrive at `POST /webhooks/minio/{connection_id}` with no session: the bearer token made at
create is the proof (MinIO does not sign the body; plan deviation for Scott).
"""

from collections.abc import Callable, Coroutine, Mapping
from pathlib import Path
from typing import Annotated, Any, Final, Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import Depends, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import AnyHttpUrl, BaseModel, Field, StringConstraints
from starlette.exceptions import HTTPException as StarletteHTTPException

from tumnis.core import agent_surface
from tumnis.core.audit_router import require_session
from tumnis.core.clock import Clock
from tumnis.core.errors import ProblemError
from tumnis.core.idempotency import SessionDep
from tumnis.core.ids import uuid7
from tumnis.core.net import NetPolicy
from tumnis.core.pagination import Page, PageParams, page_params
from tumnis.core.principal import principal_of
from tumnis.core.routing import (
    RoutePolicy,
    TumnisRoute,
    authorize,
    public_base_url,
    route_policy,
    v1_router,
)
from tumnis.core.tenancy import WorkspaceContext, tenant_session
from tumnis.core.versioning import Version
from tumnis.modules.knowledge import api, move, uploads
from tumnis.modules.knowledge import mcp as tools
from tumnis.modules.knowledge.mcp import Markdown, TextEntryIn, Title
from tumnis.modules.knowledge.obsidian import vaults
from tumnis.modules.knowledge.rules import MAX_UPLOAD_BYTES, ActorKind

# `POST /knowledge/documents/text` and `.../link` (R-36) sit at the same depth as the
# GET, PATCH and DELETE `/knowledge/documents/{document_id}` routes, which match the
# literal segment too. The id routes decline the literal paths, so another method there
# answers 405 with `Allow: POST` (RFC 9110, 15.5.6), not a 422 for an id that is not a
# UUID, and the 405 handler leaves their methods out of `Allow`.
LITERAL_DOCUMENT_PATHS: Final = frozenset({"text", "link"})
_DOCUMENT_ROUTE: Final = "/knowledge/documents/{document_id}"


class _KnowledgeRoute(TumnisRoute):
    def declines(self, path_params: Mapping[str, Any]) -> bool:
        return (
            self.path.endswith(_DOCUMENT_ROUTE)
            and path_params.get("document_id") in LITERAL_DOCUMENT_PATHS
        )

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()
        if not self.path.endswith(_DOCUMENT_ROUTE):
            return handler

        async def literal_first(request: Request) -> Response:
            if self.declines(request.path_params):
                raise StarletteHTTPException(405)
            return await handler(request)

        return literal_first


router = v1_router("knowledge", tags=["knowledge"])
router.route_class = _KnowledgeRoute


def _origin(request: Request) -> Literal["user_text", "agent"]:
    """Who wrote a text entry (FR-15.5): a person (a session) writes trusted text; any
    other caller (an API key or a task token) writes untrusted text."""
    person = principal_of(request).kind == "session"
    return "user_text" if person else "agent"


async def _tainted(request: Request) -> bool:
    """Whether what the caller writes is tainted (SAF-1): an API key with no run (R-31) or
    a tainted run's token (P2-08), as for `add_document`; a person's session never is."""
    principal = principal_of(request)
    if principal.kind == "session":
        return False
    return agent_surface.caller_tainted(await agent_surface.resolve_caller(principal))


Session = Annotated[WorkspaceContext, Depends(require_session)]


# --- P1-14: storage locations and project folders ---------------------------------------


class DefaultIn(BaseModel):
    version: Version


class FolderIn(BaseModel):
    location_id: UUID


def _net(request: Request) -> NetPolicy:
    policy: NetPolicy = request.app.state.settings.net_policy()
    return policy


@router.get("/knowledge/locations")
@route_policy(
    RoutePolicy(
        auth="session",
        unpaginated_reason="a workspace's storage locations: a handful, set up by hand",
    )
)
async def list_locations(ctx: Session) -> list[api.LocationOut]:
    async with tenant_session(ctx) as s:
        return await api.list_locations(s)


@router.post("/knowledge/locations", status_code=201)
@route_policy(RoutePolicy(auth="session", idempotent=True))
async def create_location(
    body: api.LocationIn, request: Request, _ctx: Session, session: SessionDep
) -> api.LocationOut:
    return await api.create_location(session, body, net=_net(request))


@router.post("/knowledge/locations/{storage_location_id}/test")
@route_policy(
    RoutePolicy(
        auth="session",
        idempotent=False,
        not_idempotent_reason="a connection test must reach the location again, never replay",
    )
)
async def test_location(
    storage_location_id: UUID, request: Request, ctx: Session
) -> api.LocationOut:
    async with tenant_session(ctx) as s:
        return await api.check_location(s, storage_location_id, net=_net(request))


class HostKeyIn(BaseModel):
    sha256: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    reason: Annotated[str, StringConstraints(max_length=500)] | None = None


@router.post("/knowledge/locations/{storage_location_id}/host-key")
@route_policy(
    RoutePolicy(
        auth="session",
        idempotent=False,
        not_idempotent_reason="pinning reads the server's key again, never a replay",
    )
)
async def confirm_host_key(
    storage_location_id: UUID, body: HostKeyIn, request: Request, ctx: Session
) -> api.LocationOut:
    async with tenant_session(ctx) as s:
        return await api.confirm_host_key(
            s, storage_location_id, body.sha256, reason=body.reason, net=_net(request)
        )


@router.post("/knowledge/locations/{storage_location_id}/default")
@route_policy(RoutePolicy(auth="session", idempotent=True))
async def set_default_location(
    storage_location_id: UUID, body: DefaultIn, _ctx: Session, session: SessionDep
) -> api.LocationOut:
    return await api.set_default_location(session, storage_location_id, body.version)


@router.put("/knowledge/projects/{project_id}/folder")
@route_policy(RoutePolicy(auth="session", idempotent=True))
async def set_project_folder(
    project_id: UUID, body: FolderIn, request: Request, _ctx: Session, session: SessionDep
) -> api.ProjectFolderOut:
    return await api.set_project_location(session, project_id, body.location_id, net=_net(request))


# --- P3-14: existing folders, deletes of outside files, moving a folder --------------------


class ExistingFolderIn(BaseModel):
    location_id: UUID
    path: Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class DeleteOut(BaseModel):
    outcome: str


class DeleteAtSourceIn(BaseModel):
    confirm_token: Annotated[str, StringConstraints(min_length=16, max_length=200)]
    reason: Annotated[str, StringConstraints(min_length=1, max_length=500)]


@router.post("/knowledge/projects/{project_id}/existing-folder")
@route_policy(
    RoutePolicy(
        auth="session",
        idempotent=False,
        not_idempotent_reason="setup checks the folder on the location each time",
    )
)
async def use_existing_folder(
    project_id: UUID, body: ExistingFolderIn, request: Request, ctx: Session
) -> api.ProjectFolderOut:
    """Make a folder the user already keeps the project's folder (Tumnis writes only in
    its `Tumnis/` subfolder)."""
    async with tenant_session(ctx) as s:
        return await api.use_existing_folder(
            s, project_id, location_id=body.location_id, path=body.path, net=_net(request)
        )


@router.post("/knowledge/projects/{project_id}/folder/move", status_code=202)
@route_policy(
    RoutePolicy(
        auth="session",
        idempotent=False,
        not_idempotent_reason="each call starts a move job; the job refuses a busy target",
    )
)
async def move_project_folder(
    project_id: UUID, body: ExistingFolderIn, ctx: Session
) -> api.MoveStarted:
    """Copy the project's folder to another location, verify every hash, switch; the old
    copy is kept. A target that cannot take the folder is refused here (409, or 422 for an
    unsafe path), not after a 202."""
    async with tenant_session(ctx) as s:
        await move.precheck(s, project_id, body.location_id, body.path)
    return await api.enqueue_move(ctx, project_id, body.location_id, body.path)


@router.delete(
    "/knowledge/documents/{document_id}",
    response_model=DeleteOut,
    responses={204: {"description": "Trashed: hidden until restored (P1-17)"}},
)
@route_policy(
    RoutePolicy(
        auth="session_or_key",
        scopes=frozenset({"knowledge:write"}),
        idempotent=False,
        not_idempotent_reason="a repeated delete finds no document (404); nothing to replay",
        project_param="lookup:knowledge",
    )
)
async def delete_document(document_id: UUID, request: Request) -> DeleteOut | Response:
    """Delete a document. To the trash (FR-15.6, P1-17): 204, hidden from lists, reads and
    search until restored; this is every text entry, link and upload, and Tumnis's own
    folder file. An outside file in an existing folder (FR-15.12, P3-14) is only unindexed
    and stays where it is: 200 `{"outcome": "index_only"}`. An agent may not delete an
    outside file (403, audited). A Document a connection syncs (an Obsidian note, P3-12)
    is 409 `read_only_source`: delete it at its source."""
    principal = principal_of(request)
    ctx = principal.workspace_context()
    actor = ActorKind.user if principal.kind == "session" else ActorKind.agent
    try:
        async with tenant_session(ctx) as s:
            outcome = await api.delete_document(s, document_id, actor=actor)
        if outcome == "trash":
            return Response(status_code=204)
        return DeleteOut(outcome=outcome)
    except ProblemError as exc:
        if exc.code == api.EXTERNAL_DELETE_FORBIDDEN:
            await api.record_delete_refused(ctx, document_id)
        raise


@router.post("/knowledge/documents/{document_id}/delete-confirmation")
@route_policy(
    RoutePolicy(
        auth="session",
        idempotent=False,
        not_idempotent_reason="each dialog is issued a new one-time token",
    )
)
async def issue_delete_confirmation(
    document_id: UUID, request: Request, ctx: Session
) -> api.DeleteConfirmationOut:
    """A one-time token for the delete-at-source dialog."""
    user_id = principal_of(request).subject_id
    assert user_id is not None  # noqa: S101  # a signed-in session has its user
    async with tenant_session(ctx) as s:
        return await api.issue_delete_confirmation(s, document_id, user_id=user_id)


@router.post("/knowledge/documents/{document_id}/delete-at-source", status_code=202)
@route_policy(
    RoutePolicy(
        auth="session",
        idempotent=False,
        not_idempotent_reason="the confirmation token is used once",
    )
)
async def delete_at_source(
    document_id: UUID, body: DeleteAtSourceIn, request: Request, ctx: Session
) -> DeleteOut:
    """Delete an outside file at its source, with the dialog's token and a reason; the
    next folder sync deletes it."""
    user_id = principal_of(request).subject_id
    assert user_id is not None  # noqa: S101  # a signed-in session has its user
    async with tenant_session(ctx) as s:
        outcome = await api.delete_at_source(
            s, document_id, confirm_token=body.confirm_token, reason=body.reason, user_id=user_id
        )
    return DeleteOut(outcome=outcome)


# --- P0-24: the project page's Brief rail -----------------------------------------------
# The brief read sits under /v1/projects/{id}/brief and the text-entry edit under
# /v1/knowledge/documents/{id}. Keep this block separate.


class TextDocumentPatch(BaseModel):
    """A document edit (P0-24's body, P1-17's title, tags and pin); at least one field."""

    body_md: Markdown | None = None
    title: Title | None = None
    tags: list[str] | None = Field(default=None, max_length=api.MAX_TAGS)
    pinned: bool | None = None
    version: Version


@router.get("/projects/{project_id}/brief")
@route_policy(
    RoutePolicy(
        auth="session_or_key",
        scopes=frozenset({"context:read"}),
        project_param="path:project_id",
    )
)
async def get_brief(project_id: UUID, session: SessionDep) -> api.DocumentDTO:
    """The project's pinned brief (a text entry); 404 until the project's subscriber ran."""
    return await api.get_brief(project_id, session=session)


@router.patch("/knowledge/documents/{document_id}")
@route_policy(
    RoutePolicy(
        auth="session_or_key",
        scopes=frozenset({"knowledge:write"}),
        idempotent=True,
        project_param="lookup:knowledge",
    )
)
async def update_document(
    document_id: UUID, body: TextDocumentPatch, request: Request, session: SessionDep
) -> api.DocumentDTO:
    """Edit a document: a text entry's Markdown body (a new version, its note file
    rewritten), any document's title, tags or pin. 409 `stale_version` with the current
    document; 409 `not_text` for a body on anything but a text entry; 409
    `read_only_source` for a Document a connection syncs (an Obsidian note, P3-12)."""
    return await api.edit_document(
        session,
        document_id,
        expected_version=body.version,
        body_md=body.body_md,
        title=body.title,
        tags=body.tags,
        pinned=body.pinned,
        net=_net(request),
        origin=_origin(request),
        tainted=await _tainted(request),
    )


# --- P1-17: knowledge items, search, passages and quota -----------------------------------
# Text entries and links (`POST /knowledge/documents/text`, the later `add_document` twin,
# R-36; `.../link`), the project's list, trash and restore, versions, trust (a person
# only, audited), full-text search (`q`) and the quota.

_WRITE = RoutePolicy(
    auth="session_or_key",
    scopes=frozenset({"knowledge:write"}),
    idempotent=True,
    project_param="lookup:knowledge",
)


class LinkIn(BaseModel):
    project_id: UUID | None = None
    url: AnyHttpUrl
    title: Title | None = None


class TrustIn(BaseModel):
    trusted: bool
    # The version the person reviewed: a later edit makes the request 409
    # `stale_version`, so nobody promotes text they have not seen.
    version: Version | None = None


def _scoped_ctx(request: Request, project_id: UUID | None) -> None:
    """A project-limited key may not write to the workspace knowledge base (R-28: 404)."""
    if project_id is None and principal_of(request).project_ids is not None:
        raise ProblemError(404, "not_found", "Not found")


@router.get("/knowledge/documents")
@route_policy(
    RoutePolicy(
        auth="session_or_key",
        scopes=frozenset({"context:read"}),
        paginated=True,
        project_param="query:project_id",
    )
)
async def list_documents(
    request: Request,
    session: SessionDep,
    page: Annotated[PageParams, Depends(page_params)],
    project_id: UUID | None = None,
) -> Page[api.DocumentDTO]:
    """A project's knowledge items (none: the workspace knowledge base's), oldest first."""
    _scoped_ctx(request, project_id)
    return await api.list_documents(
        session,
        project_id,
        cursor=page.cursor,
        limit=page.limit,
        project_ids=principal_of(request).project_ids,
    )


@router.post("/knowledge/documents/text", status_code=201)
@route_policy(
    RoutePolicy(
        auth="session_or_key",
        scopes=frozenset({"knowledge:write"}),
        idempotent=True,
        project_param="body:project_id",
    )
)
async def create_text_entry(
    body: TextEntryIn, request: Request, session: SessionDep
) -> api.DocumentDTO:
    """A text entry (Markdown) in a project or the workspace knowledge base: version 1,
    searchable at once; the `add_document` tool's twin (R-36). A person's is a trusted
    note (in a project with a folder, also `notes/`); any other caller's is untrusted and
    agent-written (FR-15.5), and goes to `agent-outputs/`."""
    with api.using_net(_net(request)):
        made = await agent_surface.rest_twin(
            request, session, tools.ADD_DOCUMENT, body.model_dump()
        )
    assert isinstance(made, api.DocumentDTO)  # noqa: S101  # the op's output model
    return made


@router.post("/knowledge/documents/link", status_code=201)
@route_policy(
    RoutePolicy(
        auth="session_or_key",
        scopes=frozenset({"knowledge:write"}),
        idempotent=True,
        project_param="body:project_id",
    )
)
async def add_link(body: LinkIn, request: Request, session: SessionDep) -> api.DocumentDTO:
    """A link as a knowledge item; its content is never fetched."""
    _scoped_ctx(request, body.project_id)
    return await api.add_link(
        session,
        body.project_id,
        str(body.url),
        body.title,
        origin=_origin(request),
        tainted=await _tainted(request),
    )


# DELETE /knowledge/documents/{document_id} (to the trash) is `delete_document` above: one
# route for P1-17's trash and P3-14's existing-folder rules.


@router.post("/knowledge/documents/{document_id}/restore")
@route_policy(
    RoutePolicy(
        auth="session_or_key",
        scopes=frozenset({"knowledge:write"}),
        idempotent=True,
        project_param="lookup:knowledge",
    )
)
async def restore_document(document_id: UUID, session: SessionDep) -> api.DocumentDTO:
    """Back from the trash; 404 for a document that is not in it."""
    return await api.restore(session, document_id)


@router.post("/knowledge/documents/{document_id}/trust")
@route_policy(RoutePolicy(auth="session", idempotent=True))
async def set_trust(
    document_id: UUID, body: TrustIn, request: Request, _ctx: Session, session: SessionDep
) -> api.DocumentDTO:
    """A person marks the document trusted or untrusted (audited); keys and agents
    cannot (403 `session_required`)."""
    clock: Clock = request.app.state.clock
    return await api.mark_trusted(
        session, document_id, body.trusted, now=clock.now(), expected_version=body.version
    )


@router.get("/knowledge/documents/{document_id}/versions")
@route_policy(
    RoutePolicy(
        auth="session_or_key",
        scopes=frozenset({"context:read"}),
        project_param="lookup:knowledge",
        unpaginated_reason="one document's versions, each an edit a person or a sync made",
    )
)
async def list_versions(document_id: UUID, session: SessionDep) -> list[api.DocumentVersionOut]:
    """Every kept version of a live document, oldest first, each with its body once the
    file is released (a note's always)."""
    return await api.released_versions(session, document_id)


@router.get("/knowledge/search")
@route_policy(
    RoutePolicy(
        auth="session_or_key",
        scopes=frozenset({"context:read"}),
        paginated=True,
        project_param="query:project_id",
    )
)
async def search(
    request: Request,
    session: SessionDep,
    *,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    project_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=api.SEARCH_LIMIT_MAX)] = 10,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    schema_version: int | None = None,
) -> Page[api.KnowledgeHit]:
    """Full-text search of a project's items and the workspace knowledge base (none: every
    project the caller sees), citing document, heading path and page (FR-15.3), best
    first, a page at a time; the `search_knowledge` tool's twin. The parameters are
    `tools.SearchKnowledgeIn`'s, spelled out so the page's `cursor` and `limit` show."""
    raw = {
        "q": q,
        "project_id": project_id,
        "limit": limit,
        "cursor": cursor,
        "schema_version": schema_version,
    }
    found = await agent_surface.rest_twin(request, session, tools.SEARCH_KNOWLEDGE, raw)
    assert isinstance(found, Page)  # noqa: S101  # the op's output model
    return found


@router.get("/knowledge/quota")
@route_policy(
    RoutePolicy(
        auth="session_or_key",
        scopes=frozenset({"context:read"}),
        project_param="query:project_id",
    )
)
async def get_quota(session: SessionDep, project_id: UUID | None = None) -> api.Quota:
    """The workspace's knowledge bytes against its quota, and the scope's item count."""
    return await api.quota(session, project_id)


# --- P1-16: uploads and files --------------------------------------------------------------

MIB = 1024 * 1024
FILE_SCHEMA: Final[dict[str, Any]] = {"type": "string", "format": "binary"}
UPLOAD_POLICY = RoutePolicy(
    auth="session_or_key",
    scopes=frozenset({"knowledge:write"}),
    idempotent=False,
    not_idempotent_reason=(
        "the idempotency layer buffers the body, which an upload streams to disk; "
        "a retry is a new document"
    ),
    # A backstop only: the handler refuses the file itself (413 `too_large`) the moment it
    # passes MAX_UPLOAD_BYTES. The margin is two chunks' worth so that refusal fires first.
    max_body_bytes=MAX_UPLOAD_BYTES + 2 * MIB,
)


def _upload_ctx(request: Request, project_id: UUID | None) -> WorkspaceContext:
    """The caller's workspace context; a project-limited key may only upload to a project
    inside its limit (the project is in the form, so the policy's `project_param` cannot
    name it): anything else is 404, as R-28 has it."""
    principal = principal_of(request)
    authorize(principal, UPLOAD_POLICY, project_id)
    if project_id is None and principal.project_ids is not None:
        raise ProblemError(404, "not_found", "Not found")
    return principal.workspace_context()


# The body is streamed by hand (uploads.spool_upload), so FastAPI cannot infer it: the
# schema is declared through `openapi_extra` (FastAPI, "Custom OpenAPI path operation
# schema"), which gives the generated client a typed multipart body.
UPLOAD_BODY: Final[dict[str, Any]] = {
    "required": True,
    "content": {
        "multipart/form-data": {
            "schema": {
                "type": "object",
                "required": ["file"],
                "properties": {
                    "file": FILE_SCHEMA,
                    "project_id": {"type": "string", "format": "uuid"},
                    "title": {"type": "string"},
                },
            }
        }
    },
}


@router.post("/knowledge/documents", status_code=202, openapi_extra={"requestBody": UPLOAD_BODY})
@route_policy(UPLOAD_POLICY)
async def upload_document(request: Request) -> api.UploadAccepted:
    """Upload a file (multipart: `file`, and optionally `project_id` and `title`). The
    answer is 202 with the document in `pending_scan`: it is scanned, its type read from its
    content and its text extracted by the extract worker. 413 `too_large` past 50 MiB."""
    version_id = uuid7()
    spool = Path(request.app.state.settings.knowledge.spool_dir) / str(version_id)

    async def early(fields: dict[str, str]) -> None:
        project_id = uploads.parse_project_id(fields.get("project_id"))
        await api.check_upload_target(_upload_ctx(request, project_id), project_id)

    body = await uploads.spool_upload(request, spool, on_file=early)
    try:
        project_id = uploads.parse_project_id(body.fields.get("project_id"))
        ctx = _upload_ctx(request, project_id)
        await api.check_upload_target(ctx, project_id)
        accepted = await api.begin_upload(
            ctx,
            project_id=project_id,
            name=body.name or "upload",
            title=body.fields.get("title") or None,
            sha256=body.sha256,
            size=body.size,
            version_id=version_id,
        )
        await api.enqueue_extract(ctx, version_id, "spool")
    except BaseException:
        spool.unlink(missing_ok=True)
        raise
    return accepted


@router.get("/knowledge/documents/{document_id}")
@route_policy(
    RoutePolicy(
        auth="session_or_key",
        scopes=frozenset({"context:read"}),
        project_param="lookup:knowledge_read",
    )
)
async def get_document(
    document_id: UUID,
    request: Request,
    session: SessionDep,
    query: Annotated[agent_surface.SurfaceInput, Query()],
) -> api.DocumentDTO:
    """A document's state (status, reason, kind, path) and text: what the upload flow
    polls; the `get_document` tool's twin. A project-limited caller reads its projects'
    documents and the workspace knowledge base's (R-28)."""
    raw = {**query.model_dump(), "document_id": document_id}
    found = await agent_surface.rest_twin(request, session, tools.GET_DOCUMENT, raw)
    assert isinstance(found, api.DocumentDTO)  # noqa: S101  # the op's output model
    return found


@router.get(
    "/files/{document_id}",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {
                "application/octet-stream": {"schema": FILE_SCHEMA},
                "application/pdf": {"schema": FILE_SCHEMA},
            }
        }
    },
)
@route_policy(
    RoutePolicy(
        auth="session_or_key",
        scopes=frozenset({"context:read"}),
        project_param="lookup:knowledge",
    )
)
async def get_file(
    document_id: UUID, request: Request, version: int | None = None
) -> StreamingResponse:
    """The document's original file as a download (`attachment`, octet-stream, `nosniff`);
    a PDF by its sniffed bytes is served `inline` as `application/pdf`, so a citation opens
    the browser's viewer at `#page=n` (RFC 8118; Scott decision 47). Both keep `nosniff`
    and the security headers. 409 `not_available` until the document is `ready`. `version`
    is a version number."""
    ctx = principal_of(request).workspace_context()
    net = _net(request)
    info = await api.download_info(ctx, document_id, version_no=version, net=net)
    disposition = "inline" if info.pdf else "attachment"
    return StreamingResponse(
        api.stream_file(ctx, info, net=net),
        media_type=api.PDF_MIME if info.pdf else "application/octet-stream",
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(info.name, safe='')}",
            "Content-Length": str(info.size),
            "X-Content-Type-Options": "nosniff",
        },
    )


# --- P3-13: S3 buckets as linked sources -----------------------------------------------------


@router.get("/knowledge/s3-sources")
@route_policy(
    RoutePolicy(
        auth="session",
        unpaginated_reason="a workspace's linked buckets: a handful, set up by hand",
    )
)
async def list_s3_sources(ctx: Session) -> list[api.S3SourceOut]:
    async with tenant_session(ctx) as s:
        return await api.list_s3_sources(s)


@router.post("/knowledge/s3-sources", status_code=201)
@route_policy(
    RoutePolicy(
        auth="session",
        idempotent=False,
        not_idempotent_reason=(
            "the answer carries the webhook token, shown once and never stored, so a replay"
            " cannot answer it again"
        ),
    )
)
async def create_s3_source(
    body: api.S3SourceIn, request: Request, ctx: Session
) -> api.S3SourceCreated:
    async with tenant_session(ctx) as s:
        return await api.create_s3_source(
            ctx, s, body, net=_net(request), base_url=public_base_url(request)
        )


@router.get("/knowledge/s3-sources/{connection_id}")
@route_policy(RoutePolicy(auth="session"))
async def get_s3_source(connection_id: UUID, ctx: Session) -> api.S3SourceOut:
    async with tenant_session(ctx) as s:
        return await api.get_s3_source(s, connection_id)


@router.delete("/knowledge/s3-sources/{connection_id}", status_code=204)
@route_policy(RoutePolicy(auth="session", idempotent=True))
async def delete_s3_source(connection_id: UUID, ctx: Session) -> Response:
    async with tenant_session(ctx) as s:
        await api.delete_s3_source(s, connection_id)
    return Response(status_code=204)


MINIO_WEBHOOK = RoutePolicy(
    auth="none",
    idempotent=False,
    not_idempotent_reason="each notification queues a re-check; a repeat only stats again",
    csrf=False,
    csrf_exempt_reason="MinIO's servers call it, not a browser: the bearer token is the proof",
    max_body_bytes=1_048_576,
)


# The body is read raw (the token is checked before it is parsed), so its schema, MinIO's
# S3-style event record, is declared through `openapi_extra` as for uploads; only
# `Records[].s3.object.key` is read, and any other field MinIO sends is allowed.
MINIO_NOTIFICATION_BODY: Final[dict[str, Any]] = {
    "required": True,
    "content": {
        "application/json": {
            "schema": {
                "type": "object",
                "required": ["Records"],
                "properties": {
                    "EventName": {"type": "string"},
                    "Key": {"type": "string"},
                    "Records": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "eventName": {"type": "string"},
                                "s3": {
                                    "type": "object",
                                    "properties": {
                                        "bucket": {
                                            "type": "object",
                                            "properties": {"name": {"type": "string"}},
                                        },
                                        "object": {
                                            "type": "object",
                                            "properties": {"key": {"type": "string"}},
                                        },
                                    },
                                },
                            },
                        },
                    },
                },
            }
        }
    },
}


@router.post(
    "/webhooks/minio/{connection_id}",
    status_code=202,
    openapi_extra={"requestBody": MINIO_NOTIFICATION_BODY},
)
@route_policy(MINIO_WEBHOOK)
async def minio_notification(connection_id: UUID, request: Request) -> api.NotificationAccepted:
    return await api.accept_minio_notification(
        connection_id, request.headers.get("Authorization"), await request.body()
    )


# --- P3-12: Obsidian vaults ----------------------------------------------------------------
#
# Settings > Obsidian (ObsidianSetup), all `auth="session"`: `GET /knowledge/obsidian/vaults`
# (the vaults, and whether a folder vault is offered: never in hosted mode), `POST
# /knowledge/obsidian/vaults` (201: a pending vault; Git answers its deploy key's public
# half), `POST /knowledge/obsidian/host-key/probe` (the Git host's key to confirm; nothing
# stored), `POST .../vaults/{id}/preview` (202: the worker computes the mapping preview) and
# `GET .../vaults/{id}/preview/{preview_id}` (poll), `POST .../vaults/{id}/connect` (202:
# the settings and pinned host key saved, then the connect and first sync on the worker),
# `GET` and `DELETE .../vaults/{id}`.


@router.get("/knowledge/obsidian/vaults")
@route_policy(RoutePolicy(auth="session"))
async def list_obsidian_vaults(request: Request, ctx: Session) -> vaults.VaultsOut:
    async with tenant_session(ctx) as s:
        return await vaults.list_vaults(s, net=_net(request))


@router.post("/knowledge/obsidian/vaults", status_code=201)
@route_policy(
    RoutePolicy(
        auth="session",
        idempotent=False,
        not_idempotent_reason="each call makes a new vault with a new deploy key",
    )
)
async def create_obsidian_vault(
    body: vaults.VaultCreateIn, request: Request, ctx: Session
) -> vaults.VaultOut:
    async with tenant_session(ctx) as s:
        return await vaults.create_vault(ctx, s, body, net=_net(request))


@router.post("/knowledge/obsidian/host-key/probe")
@route_policy(
    RoutePolicy(
        auth="session",
        idempotent=False,
        not_idempotent_reason="the host key is read from the server again, never replayed",
    )
)
async def probe_obsidian_host_key(
    body: vaults.HostKeyProbeIn, request: Request, _ctx: Session
) -> vaults.HostKeyOut:
    return await vaults.probe_host_key(body, net=_net(request))


@router.get("/knowledge/obsidian/vaults/{connection_id}")
@route_policy(RoutePolicy(auth="session"))
async def get_obsidian_vault(connection_id: UUID, ctx: Session) -> vaults.VaultOut:
    async with tenant_session(ctx) as s:
        return await vaults.get_vault(s, connection_id)


@router.post("/knowledge/obsidian/vaults/{connection_id}/preview", status_code=202)
@route_policy(
    RoutePolicy(
        auth="session",
        idempotent=False,
        not_idempotent_reason="each preview reads the vault as it is now",
    )
)
async def preview_obsidian_vault(
    connection_id: UUID, body: vaults.VaultSettingsIn, request: Request, ctx: Session
) -> vaults.PreviewStarted:
    return await vaults.start_preview(ctx, connection_id, body, net=_net(request))


@router.get("/knowledge/obsidian/vaults/{connection_id}/preview/{preview_id}")
@route_policy(RoutePolicy(auth="session"))
async def get_obsidian_preview(
    connection_id: UUID,
    preview_id: Annotated[str, StringConstraints(max_length=200)],
    ctx: Session,
) -> vaults.VaultPreviewOut:
    return await vaults.preview_result(ctx, connection_id, preview_id)


@router.post("/knowledge/obsidian/vaults/{connection_id}/connect", status_code=202)
@route_policy(
    RoutePolicy(
        auth="session",
        idempotent=False,
        not_idempotent_reason="connecting clones the vault and probes the key again",
    )
)
async def connect_obsidian_vault(
    connection_id: UUID, body: vaults.VaultSettingsIn, request: Request, ctx: Session
) -> vaults.VaultOut:
    return await vaults.connect(ctx, connection_id, body, net=_net(request))


@router.delete("/knowledge/obsidian/vaults/{connection_id}", status_code=204)
@route_policy(RoutePolicy(auth="session", idempotent=True))
async def delete_obsidian_vault(connection_id: UUID, ctx: Session) -> Response:
    async with tenant_session(ctx) as s:
        await vaults.delete_vault(ctx, s, connection_id)
    return Response(status_code=204)


# Linked Google documents (P3-11). Only the signed-in owner can grant and use access.
_GOOGLE = "/knowledge/sources/google"
_GOOGLE_WRITE = RoutePolicy(auth="session", idempotent=True)


@router.get(_GOOGLE)
@route_policy(RoutePolicy(auth="session"))
async def list_google_sources(
    project_id: UUID, request: Request, ctx: Session, session: SessionDep
) -> api.GoogleSourcesOut:
    return await api.list_google_sources(ctx, session, project_id, mode=_net(request).mode)


@router.post(_GOOGLE + "/authorize")
@route_policy(_GOOGLE_WRITE)
async def authorize_google(
    body: api.GoogleAuthorizeIn, request: Request, ctx: Session, session: SessionDep
) -> api.GoogleAuthorizeOut:
    return await api.authorize_google(
        ctx,
        session,
        body,
        mode=_net(request).mode,
        base_url=lambda: public_base_url(request),
        now=request.app.state.clock.now(),
    )


@router.post(_GOOGLE + "/picks", status_code=201)
@route_policy(_GOOGLE_WRITE)
async def pick_google_files(
    body: api.GooglePicksIn, request: Request, ctx: Session, session: SessionDep
) -> api.GoogleSourcesOut:
    return await api.pick_google_files(ctx, session, body, mode=_net(request).mode)


@router.post(_GOOGLE + "/folders", status_code=201)
@route_policy(_GOOGLE_WRITE)
async def link_google_folder(
    body: api.GoogleFolderIn, request: Request, ctx: Session, session: SessionDep
) -> api.GoogleSourcesOut:
    return await api.pick_google_files(ctx, session, body, mode=_net(request).mode)


@router.delete(_GOOGLE + "/picks/{google_drive_link_id}", status_code=204)
@route_policy(_GOOGLE_WRITE)
async def unlink_google_source(
    google_drive_link_id: UUID, request: Request, session: SessionDep
) -> Response:
    await api.unlink_google_source(session, google_drive_link_id, now=request.app.state.clock.now())
    return Response(status_code=204)
