"""Read-only Drive v3 requests through the pinned worker transport."""

import json
import math
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from typing import Any, Never

import httpx

from tumnis.core.adapters.base import Adapter, AdapterRejected, AdapterUnavailable, CallPolicy
from tumnis.core.adapters.retry import RetryPolicy
from tumnis.core.clock import Clock, SystemClock
from tumnis.core.net import NetPolicy, Resolver, guarded_client, system_resolver
from tumnis.modules.integrations.api import ReauthRequired
from tumnis.modules.knowledge.adapters.google_drive.mapper import file_id as checked_id
from tumnis.modules.knowledge.adapters.google_drive.mapper import validate_file, validate_listing
from tumnis.modules.knowledge.adapters.port import DriveMissing, DriveTooLarge
from tumnis.modules.knowledge.rules import MAX_UPLOAD_BYTES

BASE = "https://www.googleapis.com/drive/v3"
FIELDS = "id,name,mimeType,version,webViewLink,owners(emailAddress),trashed,parents,size"
LIST = {"spaces": "drive", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
NAME = "knowledge.google_drive"
MAX_EXPORT_BYTES = 10 * 1024 * 1024  # files.export limit, applied to decompressed bytes
MAX_METADATA_BYTES = 4 * 1024 * 1024


async def _bounded(response: httpx.Response, op: str) -> bytes:
    limit = {"download": MAX_UPLOAD_BYTES, "export": MAX_EXPORT_BYTES}.get(op, MAX_METADATA_BYTES)
    data = bytearray()
    async for chunk in response.aiter_bytes():
        if len(data) + len(chunk) > limit:
            if op in {"export", "download"}:
                raise DriveTooLarge()
            raise AdapterRejected(NAME, op, "Drive metadata exceeds the page limit")
        data.extend(chunk)
    return bytes(data)


async def _forbidden_reasons(response: httpx.Response) -> set[str]:
    # Ignore raw provider messages. Only reason codes classify a 403.
    raw = bytearray()
    async for chunk in response.aiter_bytes():
        if len(raw) + len(chunk) > 64 * 1024:
            return set()
        raw.extend(chunk)
    try:
        return {entry["reason"] for entry in json.loads(raw)["error"]["errors"]}
    except (KeyError, TypeError, ValueError):
        return set()


def _retry_after(response: httpx.Response) -> float | None:
    try:
        value = float(response.headers["Retry-After"])
    except (KeyError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


async def _refused(response: httpx.Response, op: str) -> Never:
    status = response.status_code
    if status == HTTPStatus.UNAUTHORIZED:
        raise ReauthRequired("google_drive", "Reconnect the Google account")
    if status == HTTPStatus.NOT_FOUND and op in {"metadata", "export", "download"}:
        raise DriveMissing()
    reasons = await _forbidden_reasons(response) if status == HTTPStatus.FORBIDDEN else set()
    if status == HTTPStatus.REQUEST_ENTITY_TOO_LARGE or "exportSizeLimitExceeded" in reasons:
        raise DriveTooLarge()
    rate_limit = reasons & {"userRateLimitExceeded", "rateLimitExceeded"}
    if rate_limit or status == HTTPStatus.TOO_MANY_REQUESTS or response.is_server_error:
        raise AdapterUnavailable(NAME, op, f"HTTP {status}", retry_after_s=_retry_after(response))
    raise AdapterRejected(NAME, op, f"Google Drive returned HTTP {status}")


class GoogleDriveClient(Adapter):
    name = NAME

    def __init__(
        self,
        *,
        token: str,
        net_policy: NetPolicy | None = None,
        clock: Clock | None = None,
        wait: Callable[[], Awaitable[None]] | None = None,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # DBOS retries the step. Never replay a quota response inside the same step.
        super().__init__(
            policy=CallPolicy(timeout_s=35, retry=RetryPolicy(max_attempts=1)),
            clock=clock or SystemClock(),
        )
        self._token = token
        self._net = net_policy or NetPolicy(mode="hosted")
        self._wait = wait
        self._resolver = resolver
        self._transport = transport

    async def _read(self, op: str, path: str, params: dict[str, str]) -> bytes:
        if self._wait is not None:
            await self._wait()

        async def fetch() -> bytes:
            async with guarded_client(
                self._net, timeout=30, resolver=self._resolver, inner=self._transport
            ) as http:
                try:
                    async with http.stream(
                        "GET",
                        BASE + path,
                        params=params,
                        headers={"Authorization": f"Bearer {self._token}"},
                    ) as response:
                        if response.status_code != HTTPStatus.OK:
                            await _refused(response, op)
                        return await _bounded(response, op)
                except httpx.HTTPError:
                    raise AdapterUnavailable(NAME, op, "Google Drive is unreachable") from None

        return await self.call(op, fetch, idempotent=True)

    async def _json(self, op: str, path: str, **params: str) -> dict[str, Any]:
        raw = await self._read(op, path, params)
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise AdapterRejected(NAME, op, "Invalid Google Drive response")
        return data

    async def metadata(self, file_id: str) -> dict[str, Any]:
        meta = await self._json(
            "metadata", f"/files/{checked_id(file_id)}", fields=FIELDS, supportsAllDrives="true"
        )
        validate_file(meta, file_id)
        return meta

    async def start_page_token(self) -> str:
        data = await self._json(
            "start", "/changes/startPageToken", fields="startPageToken", supportsAllDrives="true"
        )
        token = data.get("startPageToken")
        if not isinstance(token, str) or not token:
            raise AdapterRejected(NAME, "start", "Missing Drive start token")
        return token

    async def changes(self, token: str) -> dict[str, Any]:
        return await self._json(
            "changes",
            "/changes",
            **LIST,
            pageToken=token,
            includeRemoved="true",
            fields=f"nextPageToken,newStartPageToken,changes(fileId,changeType,removed,file({FIELDS}))",
        )

    async def children(self, folder_id: str, page_token: str | None = None) -> dict[str, Any]:
        params = {"pageToken": page_token} if page_token else {}
        data = await self._json(
            "children",
            "/files",
            **LIST,
            **params,
            q=f"'{checked_id(folder_id)}' in parents and trashed = false",
            fields=f"nextPageToken,incompleteSearch,files({FIELDS})",
        )
        return validate_listing(data, folder_id, page_token)

    async def export(self, file_id: str, mime: str) -> bytes:
        return await self._read(
            "export", f"/files/{checked_id(file_id)}/export", {"mimeType": mime}
        )

    async def download(self, file_id: str) -> bytes:
        return await self._read(
            "download",
            f"/files/{checked_id(file_id)}",
            {"alt": "media", "supportsAllDrives": "true"},
        )
