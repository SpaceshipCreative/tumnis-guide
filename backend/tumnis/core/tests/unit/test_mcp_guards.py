"""/mcp and agent_surface guards: module kill-switches and NUL-byte rejection (#213)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel, Field
from starlette.routing import Route

from tumnis.core import agent_surface, mcp_server, modules
from tumnis.core.clock import FixedClock
from tumnis.core.errors import ProblemError
from tumnis.core.principal import Principal

pytestmark = [pytest.mark.req("FR-14.10", "SAAS-1"), pytest.mark.wp("P2-01")]

WS_ID = UUID("01926f00-0000-7000-8000-000000000213")
KEY_ID = UUID("01926f00-0000-7000-8000-000000000214")
NUL = "\x00"


class _QueryIn(agent_surface.SurfaceInput):
    q: str
    meta: dict[str, Any] = Field(default_factory=dict)


class _QueryOut(BaseModel):
    q: str


class _DummySession:
    pass


def _caller() -> agent_surface.Caller:
    principal = Principal(
        kind="api_key",
        workspace_id=WS_ID,
        subject_id=KEY_ID,
        scopes=frozenset({"tasks:read"}),
        project_ids=None,
    )
    return agent_surface.Caller(principal=principal)


@pytest.fixture
def search_op() -> Iterator[tuple[agent_surface.SurfaceOp, list[str]]]:
    seen: list[str] = []

    async def _handler(call: agent_surface.SurfaceCall, inp: _QueryIn) -> _QueryOut:
        seen.append(inp.q)
        return _QueryOut(q=inp.q)

    _handler.__module__ = "tumnis.modules.search.mcp"
    op = agent_surface.SurfaceOp(
        name="_test_search_issue_213",
        description="Test search op for issue 213",
        scope="tasks:read",
        input_model=_QueryIn,
        output_model=_QueryOut,
        rest_method="GET",
        rest_path="/v1/search/_test_issue_213",
        write=False,
        updates_existing=False,
        project_arg=None,
        project_resolver=None,
        handler=_handler,
    )
    agent_surface.register_op(op)
    try:
        yield op, seen
    finally:
        agent_surface.unregister_op(op.name)
        modules.set_deployment_disabled(frozenset())


async def test_issue_213_disabled_module_refused_on_authorize_and_invoke(
    search_op: tuple[agent_surface.SurfaceOp, list[str]],
    clock: FixedClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An op owned by a module disabled via deployment kill-switch or workspace module_flags
    is refused with 404 `not_found`, matching `/v1` routes."""
    op, seen = search_op
    caller = _caller()

    # Deployment kill-switch
    modules.set_deployment_disabled(frozenset({"search"}))
    with pytest.raises(ProblemError) as exc_info:
        await agent_surface.authorize_call(op, caller, {"q": "hello"})
    assert (exc_info.value.status, exc_info.value.code) == (404, "not_found")
    assert seen == []

    # Workspace-level flag
    modules.set_deployment_disabled(frozenset())

    async def _disabled_in_ws(module: str, workspace_id: UUID) -> bool:
        return not (module == "search" and workspace_id == WS_ID)

    monkeypatch.setattr(modules, "enabled", _disabled_in_ws)
    with pytest.raises(ProblemError) as ws_exc:
        await agent_surface.invoke(
            op,
            caller,
            {"q": "hello"},
            door="mcp",
            now=clock.now(),
            session=_DummySession(),  # type: ignore[arg-type]
        )
    assert (ws_exc.value.status, ws_exc.value.code) == (404, "not_found")
    assert seen == []

    # Production ops (not prefixed with `_`) must resolve to a registered module at registration.
    async def _orphan(call: agent_surface.SurfaceCall, inp: _QueryIn) -> _QueryOut:
        return _QueryOut(q=inp.q)

    orphan_op = agent_surface.SurfaceOp(
        name="orphan_issue_213",
        description="Orphan op without a registered module",
        scope="tasks:read",
        input_model=_QueryIn,
        output_model=_QueryOut,
        rest_method="GET",
        rest_path="/v1/orphan/_test_issue_213",
        write=False,
        updates_existing=False,
        project_arg=None,
        project_resolver=None,
        handler=_orphan,
    )
    with pytest.raises(agent_surface.InvalidOpError, match="registered module"):
        agent_surface.register_op(orphan_op)


async def test_issue_213_mcp_list_tools_hides_disabled_module(
    search_op: tuple[agent_surface.SurfaceOp, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`tools/list` over `/mcp` omits tools belonging to disabled modules."""
    op, _ = search_op
    caller = _caller()

    async def _enabled(module: str, workspace_id: UUID) -> bool:
        return module != "search"

    async def _resolve(_principal: Principal) -> agent_surface.Caller:
        return caller

    monkeypatch.setattr(modules, "enabled", _enabled)
    monkeypatch.setattr(agent_surface, "resolve_caller", _resolve)

    app = FastAPI()
    manager = mcp_server.session_manager()
    app.state.mcp_session_manager = manager

    @app.middleware("http")
    async def _attach_principal(request: Any, call_next: Any) -> Any:
        request.state.principal = caller.principal
        return await call_next(request)

    app.router.routes.append(Route(mcp_server.MCP_PATH, mcp_server.MCPEndpoint(), methods=["POST"]))

    async with manager.run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.post(
                mcp_server.MCP_PATH,
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                headers={"Accept": "application/json, text/event-stream"},
            )
    assert resp.status_code == 200, resp.text
    tools = resp.json()["result"]["tools"]
    names = {tool["name"] for tool in tools}
    assert op.name not in names


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param({"q": f"a{NUL}b"}, id="field-value"),
        pytest.param({"q": "ok", "meta": {"nested": [f"x{NUL}"]}}, id="nested-list"),
        pytest.param({"q": "ok", "meta": {f"bad{NUL}key": 1}}, id="object-key"),
    ],
)
async def test_issue_213_mcp_rejects_nul_arguments(
    search_op: tuple[agent_surface.SurfaceOp, list[str]],
    clock: FixedClock,
    monkeypatch: pytest.MonkeyPatch,
    raw: dict[str, Any],
) -> None:
    """NUL (U+0000) anywhere in MCP arguments is refused with 422 `validation_error`
    before the handler runs."""
    op, seen = search_op
    caller = _caller()

    async def _all_enabled(module: str, workspace_id: UUID) -> bool:
        return True

    monkeypatch.setattr(modules, "enabled", _all_enabled)
    with pytest.raises(ProblemError) as exc_info:
        await agent_surface.invoke(
            op,
            caller,
            raw,
            door="mcp",
            now=clock.now(),
            session=_DummySession(),  # type: ignore[arg-type]
        )
    assert (exc_info.value.status, exc_info.value.code) == (422, "validation_error")
    assert seen == []
