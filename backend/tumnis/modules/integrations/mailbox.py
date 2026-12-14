"""Immutable target of one self-hosted Inbox Zero connection."""

import re
from typing import Any
from urllib.parse import urlsplit

from pydantic import HttpUrl, ValidationError

from tumnis.core.adapters.errors import AdapterRejected
from tumnis.core.errors import ProblemError
from tumnis.modules.integrations.oauth_port import ADAPTER, OAuthServer

MAX_ADDRESS_LENGTH = 254


def selected(extra: dict[str, Any]) -> dict[str, str]:
    """Accept the HTTPS origin or its canonical MCP resource, with no credentials."""
    address = extra.get("mailbox")
    if (
        not isinstance(address, str)
        or len(address) > MAX_ADDRESS_LENGTH
        or not re.fullmatch(r"[^\s@<>;,]+@[^\s@<>;,]+\.[^\s@<>;,]+", address.strip())
    ):
        raise ProblemError(
            422, "invalid_inbox_zero", "Enter the exact email address linked to Inbox Zero."
        )
    raw = extra.get("server_url")
    invalid = ProblemError(
        422,
        "invalid_inbox_zero",
        "Use your Inbox Zero HTTPS address without credentials, a query or a custom path.",
    )
    if not isinstance(raw, str) or not re.fullmatch(
        r"https://[^/\\?#@\s]+(?:/mcp)?/?", raw.strip(), re.I
    ):
        raise invalid
    try:
        url = HttpUrl(raw.strip())
    except ValidationError:
        raise invalid from None
    if not url.host or url.username or url.password or url.path not in {"/", "/mcp", "/mcp/"}:
        raise invalid
    resource = str(url).rstrip("/").removesuffix("/mcp") + "/mcp"
    return {"server_url": resource, "mailbox": address.strip().lower()}


READ_SCOPES = ("mcp:read", "offline_access")


def read_server(server: OAuthServer, resource: str) -> OAuthServer:
    """Do not request every advertised scope or register at a different origin."""
    origin = urlsplit(resource).netloc
    endpoints = (
        server.issuer,
        server.authorization_endpoint,
        server.registration_endpoint,
        server.token_endpoint,
    )
    if server.resource != resource or not all(
        url and urlsplit(url).scheme == "https" and urlsplit(url).netloc == origin
        for url in endpoints
    ):
        raise AdapterRejected(
            ADAPTER, "discover", "Inbox Zero must use its configured HTTPS origin"
        )
    return server.model_copy(update={"scopes": list(READ_SCOPES)})


def permits_monitoring(scope: str | None) -> bool:
    # RFC 6749 §5.1 allows scope to be omitted for an unchanged grant.
    if scope is None:
        return True
    granted = set(scope.split())
    return "mcp:read" in granted and granted.issubset(READ_SCOPES)
