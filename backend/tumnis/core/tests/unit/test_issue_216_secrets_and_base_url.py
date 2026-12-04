"""Preview provider-secret guard and public_base_url host-header protection (#216)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tumnis.core import routing
from tumnis.core.errors import ProblemError
from tumnis.settings import PROVIDER_SECRET_KEYS


@pytest.mark.req("SEC-3", "A0.5")
@pytest.mark.wp("P0-08")
def test_issue_216_provider_secret_keys_cover_all_provider_sections() -> None:
    """T-ISSUE-216-03
    Preview boot guard checks all workspace_settings sections that hold provider secrets:
    decisions.jev, calendar.google, github, and coolify.
    """
    assert {"decisions.jev", "calendar.google", "github", "coolify"} <= set(PROVIDER_SECRET_KEYS)


@pytest.mark.req("SEC-1")
@pytest.mark.wp("P0-13")
def test_issue_216_public_base_url_helper_behavior() -> None:
    """T-ISSUE-216-04
    `public_base_url` prefers configured `PUBLIC_BASE_URL`, refuses missing configuration in
    prod/preview/hosted deployments, and falls back to `request.base_url` only in dev.
    """
    configured_req = SimpleNamespace(
        base_url="https://poisoned.example/",
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=SimpleNamespace(
                    public_base_url="https://tumnis.example",
                    deployment_env="prod",
                    deployment_mode="hosted",
                )
            )
        ),
    )
    assert routing.public_base_url(configured_req) == "https://tumnis.example"  # type: ignore[arg-type]

    unconfigured_prod = SimpleNamespace(
        base_url="https://poisoned.example/",
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=SimpleNamespace(
                    public_base_url=None,
                    deployment_env="prod",
                    deployment_mode="self_hosted",
                )
            )
        ),
    )
    with pytest.raises(ProblemError) as exc_info:
        routing.public_base_url(unconfigured_prod)  # type: ignore[arg-type]
    assert exc_info.value.code == "public_base_url_not_configured"

    dev_req = SimpleNamespace(
        base_url="http://localhost:8000/",
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=SimpleNamespace(
                    public_base_url=None,
                    deployment_env="dev",
                    deployment_mode="self_hosted",
                )
            )
        ),
    )
    assert routing.public_base_url(dev_req) == "http://localhost:8000/"  # type: ignore[arg-type]
