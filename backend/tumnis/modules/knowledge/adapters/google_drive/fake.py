"""Scripted Drive v3 reads. The preview and a restarted test worker share one sample Doc."""

from collections import defaultdict, deque
from typing import Any, cast

from tumnis.modules.knowledge.adapters.google_drive.mapper import validate_listing
from tumnis.modules.knowledge.adapters.port import DriveMissing


class GoogleDriveFake:
    def __init__(self, **_deps: Any) -> None:
        self.calls: list[tuple[str | None, ...]] = []
        self._answers: dict[str, deque[Any]] = defaultdict(deque)

    def script(self, method: str, result: str | bytes | dict[str, Any] | Exception) -> None:
        self._answers[method].append(result)

    def _read[T](self, method: str, *args: str | None, default: T | Exception) -> T:
        self.calls.append((method, *args))
        responses = self._answers[method]
        result = responses.popleft() if responses else default
        if isinstance(result, Exception):
            raise result
        return cast(T, result)

    async def start_page_token(self) -> str:
        return self._read("start_page_token", default="begin")

    async def changes(self, token: str) -> dict[str, Any]:
        return self._read("changes", token, default={"changes": [], "newStartPageToken": token})

    async def children(self, folder_id: str, page_token: str | None = None) -> dict[str, Any]:
        data: dict[str, Any] = self._read("children", folder_id, page_token, default={"files": []})
        return validate_listing(data, folder_id, page_token)

    async def metadata(self, file_id: str) -> dict[str, Any]:
        sample = {
            "id": "doc-a",
            "mimeType": "application/vnd.google-apps.document",
            "name": "Project brief",
            "owners": [{"emailAddress": "owner@example.com"}],
            "version": "3",
            "webViewLink": "https://example.com/doc-a",
            "trashed": False,
        }
        return self._read(
            "metadata", file_id, default=sample if file_id == "doc-a" else DriveMissing()
        )

    async def export(self, file_id: str, mime: str) -> bytes:
        sample = file_id == "doc-a" and mime == "text/markdown"
        return self._read(
            "export", file_id, mime, default=b"# Brief\n" if sample else DriveMissing()
        )

    async def download(self, file_id: str) -> bytes:
        return self._read("download", file_id, default=DriveMissing())
