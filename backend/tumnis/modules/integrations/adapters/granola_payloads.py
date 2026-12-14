"""Decode only the account and meeting fields consumed by the read-only connector."""

import json
import re
from typing import Any, LiteralString

from tumnis.core.adapters.errors import AdapterUnavailable


class GranolaResponseError(AdapterUnavailable):
    """A fixed explanation safe to show in Settings. Never include provider data."""


def unavailable(detail: LiteralString) -> GranolaResponseError:
    return GranolaResponseError("integrations.connector.granola", "sync", detail)


def _account_info(text: str) -> dict[str, Any]:
    email = re.search(r"[\w.+-]+@[\w.-]+\.[\w-]+", text)
    workspace = re.search(r"(?im)^\s*[-* ]*active workspace\s*[:=]\s*(.+)", text.replace("**", ""))
    if not email or not workspace:
        raise unavailable("Cannot verify the active account and workspace")
    return {"email": email[0], "active_workspace": workspace[1].strip()}


def continuation(data: dict[str, Any]) -> Any:
    cursor = data.get("next_cursor") or data.get("nextCursor")
    if (data.get("has_more") or data.get("hasMore")) and not cursor:
        raise unavailable("Missing continuation")
    return cursor


def unpack(result: dict[str, Any], *, account: bool = False) -> dict[str, Any]:
    """The SDK exposes structuredContent directly or a list of text blocks."""
    if "content" not in result:
        return result
    rows: list[dict[str, Any]] = []
    following = None
    blocks = [b for b in result["content"] if b.get("type") == "text"]
    for block in blocks:
        text = block["text"].strip()
        try:
            decoded = json.loads(text)
        except ValueError:
            if account:
                return _account_info(text)
            if text.casefold().rstrip(".") in {"no meetings found", "no meetings"}:
                return {"meetings": []}
            raise unavailable("Unrecognized meeting format") from None
        if isinstance(decoded, dict) and account:
            return decoded
        if isinstance(decoded, list):
            rows.extend(decoded)
        elif isinstance(decoded, dict) and "meetings" in decoded:
            following = continuation(decoded)
            if not isinstance(decoded["meetings"], list):
                raise unavailable("Invalid meeting list")
            rows.extend(decoded["meetings"])
        elif isinstance(decoded, dict) and "id" in decoded:
            rows.append(decoded)
        else:
            raise unavailable("Invalid MCP content")
    if not blocks:
        raise unavailable("Missing MCP content")
    return {"meetings": rows, "next_cursor": following}
