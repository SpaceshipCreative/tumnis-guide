"""The read-only Google Drive port over pinned HTTP and synthetic responses."""

from importlib import import_module
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.fixtures import Fakes
from tumnis.core.adapters.contract import AdapterContract
from tumnis.core.adapters.errors import AdapterRejected, AdapterUnavailable
from tumnis.core.adapters.registry import resolve
from tumnis.core.clock import FixedClock
from tumnis.modules.integrations.api import Connector, ReauthRequired
from tumnis.modules.integrations.connector_contract import ConnectorContract, load_recordings
from tumnis.modules.knowledge.adapters.google_drive import (
    DriveReader,
    GoogleDriveFake,
)

MODULE = "tumnis.modules.knowledge.adapters.google_drive"
CASES = Path(__file__).resolve().parents[1] / "recordings" / "google_drive"
pytestmark = [pytest.mark.contract, pytest.mark.wp("P3-11"), pytest.mark.req("FR-15.9")]


async def public(host: str, port: int) -> list[str]:
    assert (host, port) == ("www.googleapis.com", 443)
    return ["203.0.113.10"]


def _client(responses: list[httpx.Response], seen: list[httpx.Request]) -> Any:
    def serve(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "203.0.113.10"
        assert request.headers["Host"] == "www.googleapis.com"
        assert request.method == "GET"
        assert request.headers["Authorization"] == "Bearer synthetic"
        seen.append(request)
        return responses.pop(0)

    return import_module(MODULE).GoogleDriveClient(
        token="synthetic", resolver=public, transport=httpx.MockTransport(serve)
    )


def _metadata() -> dict[str, Any]:
    return next(c.raw.payload for c in load_recordings(CASES) if c.name == "document")


def _recorded(seen: list[httpx.Request]) -> Any:
    return _client(
        [
            httpx.Response(200, json={"startPageToken": "begin"}),
            httpx.Response(200, json={"changes": [], "newStartPageToken": "last"}),
            httpx.Response(200, json={"files": [_metadata()]}),
            httpx.Response(200, json=_metadata()),
            httpx.Response(200, content=b"# Brief"),
            httpx.Response(200, content=b"asset"),
        ],
        seen,
    )


async def _read_files(reader: Any) -> None:
    assert await reader.start_page_token() == "begin"
    assert (await reader.changes("begin"))["newStartPageToken"] == "last"
    assert (await reader.children("root-a", "more"))["files"] == [_metadata()]
    assert await reader.metadata("doc-a") == _metadata()
    assert await reader.export("doc-a", "text/markdown") == b"# Brief"
    assert await reader.download("asset-a") == b"asset"


async def test_drive_reads_use_fixed_get_endpoints_and_minimal_fields() -> None:
    """T-P3-11-21"""
    seen: list[httpx.Request] = []
    await _read_files(_recorded(seen))
    assert [req.url.path for req in seen] == [
        "/drive/v3/changes/startPageToken",
        "/drive/v3/changes",
        "/drive/v3/files",
        "/drive/v3/files/doc-a",
        "/drive/v3/files/doc-a/export",
        "/drive/v3/files/asset-a",
    ]
    assert seen[1].url.params["pageToken"] == "begin"
    assert seen[2].url.params["pageToken"] == "more"
    assert seen[2].url.params["q"] == "'root-a' in parents and trashed = false"
    for request in seen[1:4]:
        fields = request.url.params["fields"]
        assert all(name in fields for name in ("webViewLink", "version", "owners(emailAddress)"))
        assert "*" not in fields
        assert "permissions" not in fields
    assert seen[4].url.params["mimeType"] == "text/markdown"
    assert seen[5].url.params["alt"] == "media"


async def test_errors_distinguish_revocation_missing_oversize_and_quota() -> None:
    """T-P3-11-22"""
    drive = import_module(MODULE)
    responses = [
        httpx.Response(
            status, json={"error": {"message": "private", "errors": [{"reason": reason}]}}
        )
        for status, reason in [
            (401, "authError"),
            (404, "notFound"),
            (403, "exportSizeLimitExceeded"),
            (403, "forbidden"),
            (403, "userRateLimitExceeded"),
            (500, "backendError"),
        ]
    ]
    responses.append(httpx.Response(429, headers={"Retry-After": "6"}))
    reader = _client(responses, [])
    for expected in (
        ReauthRequired,
        drive.DriveMissing,
        drive.DriveTooLarge,
        AdapterRejected,
        AdapterUnavailable,
        AdapterUnavailable,
    ):
        with pytest.raises(expected) as caught:
            await reader.export("doc-a", "text/markdown")
        assert "private" not in str(caught.value)
        assert "synthetic" not in str(caught.value)
    with pytest.raises(AdapterUnavailable) as quota:
        await reader.metadata("doc-a")
    assert quota.value.retry_after_s == 6
    assert not responses


async def test_drive_ids_cannot_retarget_reads_or_expand_a_folder_query() -> None:
    """T-P3-11-23"""
    seen: list[httpx.Request] = []
    reader = _client([httpx.Response(302, headers={"Location": "https://example.com/"})], seen)
    for bad_id in ("../../changes", "' or trashed = true or '", "%2F", "doc?alt=media", ""):
        with pytest.raises(AdapterRejected):
            await reader.metadata(bad_id)
        with pytest.raises(AdapterRejected):
            await reader.children(bad_id)
    assert not seen
    with pytest.raises(AdapterRejected):
        await reader.download("doc-a")
    assert len(seen) == 1


async def test_export_limit_is_checked_even_without_content_length() -> None:
    """T-P3-11-26"""
    drive = import_module(MODULE)

    class Oversize(httpx.AsyncByteStream):
        async def __aiter__(self) -> Any:
            for _ in range(11):
                yield b"x" * (1024 * 1024)
            pytest.fail("reader did not stop at the export limit")

    reader = _client([httpx.Response(200, stream=Oversize())], [])
    with pytest.raises(drive.DriveTooLarge):
        await reader.export("doc-a", "text/markdown")


class DriveContract(AdapterContract[DriveReader]):
    port, adapter_name = DriveReader, "knowledge.google_drive"

    async def test_the_contract_only_exposes_reads(self, subject: DriveReader) -> None:
        """T-P3-11-27"""
        assert isinstance(subject, self.port)
        assert not any(hasattr(subject, name) for name in ("write", "delete", "update", "upload"))
        await _read_files(subject)


@pytest.mark.contract
class TestDriveFake(DriveContract):
    impl = "fake"

    @pytest.fixture
    def subject(self, fakes: Fakes) -> DriveReader:
        reader: GoogleDriveFake = fakes[self.adapter_name]
        reader.script("changes", {"changes": [], "newStartPageToken": "last"})
        reader.script("children", {"files": [_metadata()]})
        reader.script("export", b"# Brief")
        reader.script("download", b"asset")
        return reader


@pytest.mark.contract
class TestDriveRecorded(DriveContract):
    impl = "recorded"

    @pytest.fixture
    def subject(self) -> DriveReader:
        reader: DriveReader = _recorded([])
        return reader


def _changes() -> list[dict[str, Any]]:
    return next(
        row.raw.payload["pages"]
        for row in load_recordings(CASES)
        if row.name == "changes_list_two_pages"
    )


class DriveChangesContract(ConnectorContract):
    provider = "google_drive"
    recordings_dir = CASES


@pytest.mark.contract
@pytest.mark.req("FR-14.5")
class TestDriveChangesFake(DriveChangesContract):
    """T-P3-11-28"""

    impl = "fake"

    @pytest.fixture
    def subject(self, fakes: Fakes, clock: FixedClock) -> Connector:
        reader: GoogleDriveFake = fakes["knowledge.google_drive"]
        for page in _changes():
            reader.script("changes", page)
        connector: Connector = resolve(
            self.adapter_name, "fake", reader=reader, linked_ids={"doc-a", "slides-b"}, clock=clock
        )
        return connector


@pytest.mark.contract
@pytest.mark.req("FR-14.5")
class TestDriveChangesRecorded(DriveChangesContract):
    """T-P3-11-28"""

    impl = "recorded"

    @pytest.fixture
    def subject(self, clock: FixedClock) -> Connector:
        reader = _client(
            [
                httpx.Response(200, json={"startPageToken": "begin"}),
                *(httpx.Response(200, json=data) for data in _changes()),
            ],
            [],
        )
        connector: Connector = resolve(
            self.adapter_name, "real", reader=reader, linked_ids={"doc-a", "slides-b"}, clock=clock
        )
        return connector


@pytest.mark.req("FR-15.8")
async def test_partial_folder_listing_never_looks_like_every_file_was_removed() -> None:
    """T-P3-11-29"""
    fake = GoogleDriveFake()
    pages: list[dict[str, Any]] = [
        {"files": [], "incompleteSearch": True},
        {"files": [], "nextPageToken": ""},
        {"files": [], "nextPageToken": 0},
        {"files": [], "nextPageToken": "start"},
        {"files": [_metadata() | {"parents": ["somewhere-else"]}]},
    ]
    reader = _client([httpx.Response(200, json=data) for data in pages], [])
    for data in pages:
        fake.script("children", data)
        for source in (reader, fake):
            with pytest.raises(AdapterRejected):
                await source.children("root-a", "start")
