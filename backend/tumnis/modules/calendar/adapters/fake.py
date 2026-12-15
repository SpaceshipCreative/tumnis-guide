"""`FakeGoogleCalendar`: the Google Calendar API replayed from the recordings (P1-09).

events.list pages come from `tests/recordings/google_calendar/pages/account_*_page*.json`,
keyed by (calendar id, pageToken), whatever window is asked for. Two accounts exist:
code `code-a` or `code-b` exchanges to tokens `fake-access-<x>` / `fake-refresh-<x>` of
avery@example.com or blake@example.org, each with its primary calendar.

Scripting hooks: `script_pages` (the next sync's pages for a calendar), `revoke` (a refresh
token answers the recorded `invalid_grant`), `fail_events` (every events.list of a calendar
raises), `fail_calendar_list` (the next calendarList calls raise), `script_calendar_list`
(the next calendarList answers these calendars), `hold_events` (the next events.list of a
calendar waits until released). `calls` records every
call as (op, kwargs) without secrets; `refreshed` lists the refresh tokens used.

Across processes (R-37, compose.test): `POST /v1/test/fakes/calendar.google/script` with
`{"scenario": "<name>"}` stores the events.list answer of each calendar that
`tests/recordings/google_calendar/scenarios/<name>.json` names (`parse_calendar_script`).
While the fake-script store is enabled (fakes mode), events.list of a calendar the stored
scenario names answers that, after this process's own scripting hooks and before the
recordings.
"""

import asyncio
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from pydantic import AwareDatetime

from tumnis.core import fake_scripts
from tumnis.core.adapters.errors import AdapterError, AdapterRejected
from tumnis.core.adapters.registry import Health
from tumnis.core.clock import Clock, SystemClock
from tumnis.modules.calendar.adapters.port import (
    INVALID_GRANT,
    CalendarInfo,
    GrantRevoked,
    OAuthClient,
    TokenSet,
)

NAME = "calendar.google"
RECORDINGS = Path(__file__).resolve().parents[1] / "tests" / "recordings" / "google_calendar"
ACCOUNTS = {"a": "avery@example.com", "b": "blake@example.org"}
TIME_ZONE = "America/New_York"
TOKEN_LIFETIME = timedelta(hours=1)
SCENARIOS = RECORDINGS / "scenarios"
_SCENARIO_NAME = re.compile(r"[a-z0-9_]{1,64}")


def parse_calendar_script(body: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """`{"scenario": "<name>"}`: the scenario's events.list answer per calendar, stored
    under the one key `""`. ValueError for any other body or an unknown scenario."""
    name = body.get("scenario")
    if set(body) != {"scenario"} or not isinstance(name, str):
        raise ValueError('calendar.google takes {"scenario": "<name>"} only')
    path = SCENARIOS / f"{name}.json"
    if not _SCENARIO_NAME.fullmatch(name) or not path.is_file():
        raise ValueError(f"unknown calendar scenario {name!r}")
    calendars: dict[str, Any] = json.loads(path.read_text())["calendars"]
    return "", {"scenario": name, "calendars": calendars}


def _recorded_pages() -> dict[tuple[str, str | None], dict[str, Any]]:
    pages: dict[tuple[str, str | None], dict[str, Any]] = {}
    for path in sorted((RECORDINGS / "pages").glob("account_*_page*.json")):
        data = json.loads(path.read_text())
        pages[data["calendar_id"], data["request"]["pageToken"]] = data["response"]
    return pages


def _invalid_grant_message() -> str:
    path = RECORDINGS / "oauth" / "token_invalid_grant.json"
    body: dict[str, Any] = json.loads(path.read_text())["response"] if path.exists() else {}
    return str(body.get("error", INVALID_GRANT))


@dataclass
class Hold:
    """An events.list call held open: `entered` is set once it waits, `release` lets it go."""

    entered: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)


class FakeGoogleCalendar:
    def __init__(self, *, clock: Clock | None = None) -> None:
        self._clock = clock or SystemClock()
        self._pages = _recorded_pages()
        self._scripted: dict[str, list[dict[str, Any]]] = {}
        self._failing: dict[str, AdapterError] = {}
        self._calendar_list_failures: list[AdapterError] = []
        self._calendar_lists: list[list[CalendarInfo]] = []
        self._exchanges: list[TokenSet] = []
        self._refreshes: list[TokenSet] = []
        self._holds: dict[str, Hold] = {}
        self._revoked: set[str] = set()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.refreshed: list[str] = []

    # --- Scripting --------------------------------------------------------------------------

    def script_pages(self, calendar_id: str, responses: list[dict[str, Any]]) -> None:
        """The calendar's next events.list answers, in order, instead of the recordings."""
        self._scripted[calendar_id] = list(responses)

    def revoke(self, refresh_token: str) -> None:
        """Refreshing with this token answers `invalid_grant` from now on."""
        self._revoked.add(refresh_token)

    def fail_events(self, calendar_id: str, error: AdapterError | None) -> None:
        """Every events.list of this calendar raises `error` (None: answers again)."""
        if error is None:
            self._failing.pop(calendar_id, None)
        else:
            self._failing[calendar_id] = error

    def fail_calendar_list(self, error: AdapterError, *, times: int = 1) -> None:
        """The next `times` calendarList calls raise `error`."""
        self._calendar_list_failures = [error] * times

    def hold_events(self, calendar_id: str) -> Hold:
        """The next events.list of this calendar waits until `release` is set."""
        hold = self._holds[calendar_id] = Hold()
        return hold

    def script_calendar_list(self, calendars: list[CalendarInfo]) -> None:
        """The next calendarList call answers `calendars` instead of the primary one."""
        self._calendar_lists.append(list(calendars))

    def script_exchange(self, tokens: TokenSet) -> None:
        """The next successful exchange grants exactly these scopes and credentials."""
        self._exchanges.append(tokens)

    def script_refresh(self, tokens: TokenSet) -> None:
        """The next successful refresh returns this response, including any rotation."""
        self._refreshes.append(tokens)

    def health_state(self) -> Health:
        return "ok"

    # --- Port -------------------------------------------------------------------------------

    async def exchange_code(
        self, client: OAuthClient, *, code: str, code_verifier: str, redirect_uri: str
    ) -> TokenSet:
        self.calls.append(("exchange_code", {"redirect_uri": redirect_uri}))
        account = code.removeprefix("code-")
        if account not in ACCOUNTS or not code_verifier:
            raise AdapterRejected(NAME, "exchange_code", "400 invalid_grant")
        if self._exchanges:
            return self._exchanges.pop(0)
        return self._tokens(account, refresh=True)

    async def refresh(self, client: OAuthClient, *, refresh_token: str) -> TokenSet:
        self.calls.append(("refresh", {}))
        self.refreshed.append(refresh_token)
        if refresh_token in self._revoked:
            raise GrantRevoked(NAME, "refresh", _invalid_grant_message())
        account = refresh_token.removeprefix("fake-refresh-")
        if account not in ACCOUNTS:
            raise GrantRevoked(NAME, "refresh", INVALID_GRANT)
        if self._refreshes:
            return self._refreshes.pop(0)
        return self._tokens(account, refresh=False)

    async def list_calendars(self, access_token: str) -> list[CalendarInfo]:
        self.calls.append(("list_calendars", {}))
        if self._calendar_list_failures:
            raise self._calendar_list_failures.pop(0)
        if self._calendar_lists:
            return self._calendar_lists.pop(0)
        email = ACCOUNTS.get(access_token.removeprefix("fake-access-"))
        if email is None:
            raise AdapterRejected(NAME, "list_calendars", "401 UNAUTHENTICATED")
        return [CalendarInfo(id=email, summary=email, primary=True, time_zone=TIME_ZONE)]

    async def list_events(
        self,
        access_token: str,
        calendar_id: str,
        *,
        time_min: AwareDatetime,
        time_max: AwareDatetime,
        page_token: str | None,
    ) -> dict[str, Any]:
        self.calls.append(("list_events", {"calendar_id": calendar_id, "page_token": page_token}))
        hold = self._holds.pop(calendar_id, None)
        if hold is not None:
            hold.entered.set()
            await hold.release.wait()
        if calendar_id in self._failing:
            raise self._failing[calendar_id]
        scripted = self._scripted.get(calendar_id)
        if scripted:
            response = scripted.pop(0)
            if not scripted:
                del self._scripted[calendar_id]
            return _copy(response)
        stored = await fake_scripts.lookup(NAME)
        if stored is not None and calendar_id in stored.get("calendars", {}):
            return _copy(stored["calendars"][calendar_id])
        recorded = self._pages.get((calendar_id, page_token))
        if recorded is None:
            raise AdapterRejected(NAME, "list_events", "404 NOT_FOUND")
        return _copy(recorded)

    def _tokens(self, account: str, *, refresh: bool) -> TokenSet:
        return TokenSet(
            access_token=f"fake-access-{account}",
            refresh_token=f"fake-refresh-{account}" if refresh else None,
            expires_at=self._clock.now() + TOKEN_LIFETIME,
            scope="https://www.googleapis.com/auth/calendar.events.readonly",
        )


def _copy(response: dict[str, Any]) -> dict[str, Any]:
    """A deep copy: callers may change what they get."""
    copied: dict[str, Any] = json.loads(json.dumps(response))
    return copied
