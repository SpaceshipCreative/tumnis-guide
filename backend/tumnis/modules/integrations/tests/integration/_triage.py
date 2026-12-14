"""Synthetic inboxes go through the real provider mappers and page persistence."""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

from tests.fixtures import make_envelope
from tumnis.core.tenancy import tenant_session
from tumnis.modules.decisions import api as decisions
from tumnis.modules.integrations import api
from tumnis.modules.integrations.adapters.fake_granola import GranolaFake
from tumnis.modules.integrations.adapters.fake_inbox_zero import InboxZeroFake
from tumnis.modules.integrations.tests.integration._connections import rows
from tumnis.modules.integrations.tests.integration._integrations import new_connection
from tumnis.modules.projects import api as projects

if TYPE_CHECKING:
    from tests._pg import DbUrls
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock
    from tumnis.core.events import EventEnvelope

RECORDINGS = Path(__file__).parents[1] / "recordings"


def email(n: int = 0, sender: str = "jo@example.org") -> api.RawItem:
    raw = api.RawItem.model_validate(
        json.loads((RECORDINGS / "inbox_zero/client_thread.json").read_text())["raw"]
    )
    msg = raw.payload["messages"][0]
    msg.update(
        {
            "from": sender,
            "subject": f"Proof {n}",
            "messageId": f"m{n}",
            "threadId": f"t{n}",
            "internetMessageId": f"<request-{n}@example.org>",
            "messageKey": f"<request-{n}@example.org>",
        }
    )
    raw.external_id = f"box:t{n}"
    raw.payload["threadId"] = f"t{n}"
    return raw


def script(provider: Any, choice: str = "p01", actionable: float = 0.98) -> None:
    provider.script(
        "project_match",
        {
            "project": {
                "type": "choice",
                "choice": choice,
                "confidence": 0.99,
                "probabilities": {k: 0.99 if k == choice else 0.01 for k in ("p01", "unknown")},
            }
        },
    )
    provider.script("actionability", {"actionable": {"type": "noul", "noul": actionable}})


class Inbox:
    def __init__(
        self, db: DbUrls, workspace: WorkspaceHandle, clock: FixedClock, jev: Any, local: Any
    ):
        self.db, self.workspace, self.clock = db, workspace, clock
        self.ctx = workspace.ctx
        self.jev, self.local = jev, local
        script(jev)
        script(local)
        decisions.use_providers(decisions.Providers(jev=jev, vllm=local))

    async def project(self, *, private: bool = False) -> UUID:
        async with tenant_session(self.ctx) as s:
            p = await projects.create_project(
                s,
                self.ctx.actor,
                projects.ProjectCreate(
                    name="Clinic" if private else "Acme",
                    links=[projects.ProjectLinkIn(kind="domain", value="example.org")],
                ),
                now=self.clock.now(),
            )
            if private:
                await projects.update_project(
                    s,
                    self.ctx.actor,
                    p.id,
                    projects.ProjectPatch(version=p.version, local_decisions_only=True),
                    p.version,
                    now=self.clock.now(),
                )
            return p.id

    async def ingest(self, *items: api.RawItem, cid: UUID | None = None) -> EventEnvelope:
        notes = items[0].record_type == "note"
        connector = GranolaFake(clock=self.clock) if notes else InboxZeroFake(clock=self.clock)
        if cid is None:
            if notes:
                made = await api.create_connection(
                    self.ctx,
                    "granola",
                    api.ConnectionSettings(),
                    account_label="Meetings",
                    consent_acknowledged=True,
                    now=self.clock.now(),
                )
                cid = made.id
                await api.set_connection_status(self.ctx, cid, "ok")
            else:
                cid = new_connection(self.db, self.workspace.id, provider="inbox_zero")
        async with tenant_session(self.ctx) as s:
            result = await api.persist_page(
                self.ctx,
                cid,
                connector,
                api.SyncPage(items=list(items), next_cursor=None, has_more=False),
                scope="default",
                page_no=1,
                at=self.clock.now(),
                session=s,
            )
        return make_envelope(
            "items.ingested",
            {"connection_id": str(cid), "item_ids": [str(i) for i in result.item_ids]},
            self.workspace,
        )

    async def targets(self, event: EventEnvelope) -> list[Any]:
        targets: list[Any] = await import_module(api.__name__).triage_targets(
            self.ctx, [UUID(i) for i in event.payload["item_ids"]]
        )
        return targets

    async def run(self, event: EventEnvelope) -> str:
        (target,) = await self.targets(event)
        wf = import_module("tumnis.modules.integrations.workflows")
        return str(
            await wf.triage_item(
                str(self.workspace.id),
                target.item_type,
                str(target.item_id),
                target.content_version,
            )
        )

    def proposals(self) -> list[Any]:
        return [
            r["payload"]
            for r in rows(self.db, "SELECT payload FROM outbox WHERE name='proposal.requested'")
        ]

    def reviews(self) -> list[dict[str, Any]]:
        return rows(
            self.db, "SELECT * FROM review_items WHERE decided_at IS NULL ORDER BY created_at"
        )
