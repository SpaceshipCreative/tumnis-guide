"""Sign-in failure counters in `auth_throttle` (P0-13, SEC-1, SEC-5).

One attempt locks the counters it touches (`app.auth_throttle_lock`, rows created at zero
when missing) for the length of its own transaction, so concurrent attempts on one email,
address or user queue up instead of undercounting. The arithmetic is the pure
`auth.rules` (`lockout_state`, `after_failure`); `app.auth_throttle_put` writes the result,
and a count of zero with no lock deletes the row.

Keys are sha256 of `login:<email>`, `ip:<address>` or `totp:<user_id>`: the table holds
no address or email in clear.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Final, Self

from sqlalchemy import text

from tumnis.core import db
from tumnis.modules.auth import rules
from tumnis.modules.auth.rules import ThrottlePolicy

_LOCK: Final = text(
    "SELECT key_hash, failures, window_started_at, locked_until"
    " FROM app.auth_throttle_lock(CAST(:keys AS bytea[]), :now)"
)
_PUT: Final = text("SELECT app.auth_throttle_put(:key, :failures, :window, :locked)")


class LockedOut(Exception):  # noqa: N818  # the plan's name
    """A counter of this attempt is locked; retry after `retry_after_s`."""

    def __init__(self, retry_after_s: int) -> None:
        super().__init__(f"locked for {retry_after_s} s")
        self.retry_after_s = retry_after_s


@dataclass(frozen=True)
class Key:
    name: str  # "login", "ip" or "totp": what is counted
    hash: bytes
    policy: ThrottlePolicy


def key(kind: str, value: str, policy: ThrottlePolicy) -> Key:
    return Key(kind, hashlib.sha256(f"{kind}:{value}".encode()).digest(), policy)


def email_key(email: str) -> Key:
    return key("login", email.strip().lower(), rules.PASSWORD_EMAIL)


def address_key(address: str | None) -> Key:
    return key("ip", address or "unknown", rules.ADDRESS)


def totp_key(user_id: object) -> Key:
    return key("totp", str(user_id), rules.TOTP_USER)


class Attempt:
    """`async with Attempt(keys, now) as attempt:` raises LockedOut on entry when any key
    is locked; inside, call `failed()` or `succeeded(*keys_to_reset)`; the counters are
    written when the block ends without an unexpected error. `enabled=False` counts
    nothing (an app whose `state.auth_lockouts` is False: the schema fuzzer's test app)."""

    def __init__(self, keys: list[Key], now: datetime, *, enabled: bool = True) -> None:
        self.keys = keys if enabled else []
        self.now = now
        self.locked_now: list[Key] = []  # keys this failure locked
        self._outcome: tuple[str, tuple[Key, ...]] | None = None
        self._initial_rows: dict[bytes, rules.Throttle] = {}

    async def __aenter__(self) -> Self:
        if not self.keys:
            return self
        # Short transaction to check lockout state, released before Argon2id runs so
        # password hashing never holds a DB connection or row lock (#231).
        rows: dict[bytes, rules.Throttle] = {}
        async with db.app_sessionmaker()() as session, session.begin():
            params = {"keys": [k.hash for k in self.keys], "now": self.now}
            for row in (await session.execute(_LOCK, params)).all():
                rows[bytes(row.key_hash)] = rules.Throttle(
                    row.failures, row.window_started_at, row.locked_until
                )
        waits = [
            rules.lockout_state(
                state.failures,
                state.window_started_at,
                self.now,
                locked_until=state.locked_until,
                policy=k.policy,
            ).retry_after_s
            for k in self.keys
            if (state := rows.get(k.hash)) is not None
        ]
        if any(waits):
            raise LockedOut(max(waits))
        self._initial_rows = rows
        return self

    def failed(self) -> None:
        self._outcome = ("failed", tuple(self.keys))
        # Compute provisional lockout immediately so callers inspecting `locked_now` inside
        # the block see it; `__aexit__` reconciles authoritatively under the row lock.
        self.locked_now = [
            k
            for k in self.keys
            if rules.after_failure(
                (state.failures if (state := self._initial_rows.get(k.hash)) else 0),
                (state.window_started_at if state else None),
                self.now,
                policy=k.policy,
            ).locked_until
            is not None
        ]

    def succeeded(self, *reset: Key) -> None:
        self._outcome = ("succeeded", reset)

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if (exc is not None and self._outcome is None) or self._outcome is None or not self.keys:
            return
        kind, touched = self._outcome
        if not touched:
            return
        # Acquire row locks only for the fast atomic counter update after auth completes.
        async with db.app_sessionmaker()() as session, session.begin():
            params = {"keys": [k.hash for k in touched], "now": self.now}
            current: dict[bytes, rules.Throttle] = {
                bytes(row.key_hash): rules.Throttle(
                    row.failures, row.window_started_at, row.locked_until
                )
                for row in (await session.execute(_LOCK, params)).all()
            }
            self.locked_now = []
            for k in touched:
                if kind == "failed":
                    state = current.get(k.hash)
                    before = state.failures if state else 0
                    window = state.window_started_at if state else None
                    after = rules.after_failure(before, window, self.now, policy=k.policy)
                    if after.locked_until is not None:
                        self.locked_now.append(k)
                    failures, window_started, locked_until = (
                        after.failures,
                        after.window_started_at,
                        after.locked_until,
                    )
                else:
                    failures, window_started, locked_until = 0, self.now, None
                await session.execute(
                    _PUT,
                    {
                        "key": k.hash,
                        "failures": failures,
                        "window": window_started,
                        "locked": locked_until,
                    },
                )
