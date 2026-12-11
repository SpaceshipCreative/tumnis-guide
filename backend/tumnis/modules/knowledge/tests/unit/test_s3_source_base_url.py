"""S3 source webhook creation uses configured PUBLIC_BASE_URL (#216)."""

from __future__ import annotations

import contextlib
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from tumnis.core.tenancy import WorkspaceContext
from tumnis.core.types import ActorRef
from tumnis.modules.knowledge import api, router


@pytest.mark.req("SEC-1")
@pytest.mark.wp("P3-14")
async def test_issue_216_create_s3_source_uses_public_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-216-05
    `POST /v1/knowledge/s3-sources` passes configured `PUBLIC_BASE_URL` (never the
    request's `Host` header) when building the webhook URL.
    """
    seen_base_urls: list[str] = []

    @contextlib.asynccontextmanager
    async def fake_tenant_session(_ctx: WorkspaceContext) -> Any:
        yield object()

    async def fake_create_s3_source(
        _ctx: WorkspaceContext,
        _s: Any,
        _body: Any,
        *,
        net: Any,
        base_url: str,
    ) -> Any:
        del net
        seen_base_urls.append(base_url)
        return SimpleNamespace(ok=True)

    monkeypatch.setattr(router, "tenant_session", fake_tenant_session)
    monkeypatch.setattr(api, "create_s3_source", fake_create_s3_source)

    req = SimpleNamespace(
        base_url="https://attacker-host.example/",
        app=SimpleNamespace(
            state=SimpleNamespace(
                net=object(),
                settings=SimpleNamespace(
                    public_base_url="https://tumnis.example",
                    deployment_env="prod",
                    deployment_mode="hosted",
                    net_policy=object,
                ),
            )
        ),
    )
    ctx = WorkspaceContext(uuid.uuid4(), ActorRef(f"user:{uuid.uuid4()}"))
    await router.create_s3_source(object(), req, ctx)  # type: ignore[arg-type]
    assert seen_base_urls == ["https://tumnis.example"]
