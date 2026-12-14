"""integrations event payload models (P2-13); `events.py` re-exports them. They live apart so
`api.py` can emit them without importing `events.py`.

- `artifact.updated`: an Artifact's state or checks changed (a pull request went red, a
  deployment finished). The module that reads the outside system (github, coolify) writes
  the status through `api.set_artifact_status`, which emits this only when the state or
  the checks differ from what was stored; `tasks` flags review items on it.
- `items.ingested` (P3-02): a sync page stored records of a connection; ids only, the
  subscribers (triage, P3-06) read the records through `integrations.api`.
- `connection.auth_required` (P3-02): a connection's grant stopped working; `tasks` queues
  one `connection_auth` review item for it (dedupe key `conn_auth:<id>`).
- `purge.requested` (P3-09): a purge was accepted (a user's, or the retention setting's);
  integrations' own subscriber starts its `purge_scope` workflow (`purge:<id>`).
- `items.purged` (P3-09): one batch of a purge deleted these records; ids only, so an
  index of them (search, embeddings) can drop its rows. Nothing indexes messages, threads
  or notes yet.
"""

from typing import Any, ClassVar, Literal
from uuid import UUID

from tumnis.core.events import EventPayload, event_type


@event_type("artifact.updated", 1)
class ArtifactUpdatedV1(EventPayload):
    event_name: ClassVar[str] = "artifact.updated"
    schema_version: Literal[1] = 1
    artifact_id: UUID
    kind: str
    url: str | None
    state: str | None
    checks: dict[str, Any]


@event_type("items.ingested", 1)
class ItemsIngestedV1(EventPayload):
    event_name: ClassVar[str] = "items.ingested"
    schema_version: Literal[1] = 1
    connection_id: UUID
    item_ids: list[UUID]


@event_type("message.read_changed", 1)
class MessageReadChangedV1(EventPayload):
    """A reader changed a personal marker. No body, address or read status is broadcast."""

    event_name: ClassVar[str] = "message.read_changed"
    schema_version: Literal[1] = 1
    message_id: UUID


@event_type("connection.auth_required", 1)
class ConnectionAuthRequiredV1(EventPayload):
    event_name: ClassVar[str] = "connection.auth_required"
    schema_version: Literal[1] = 1
    connection_id: UUID
    provider: str
    account_label: str


@event_type("purge.requested", 1)
class PurgeRequestedV1(EventPayload):
    event_name: ClassVar[str] = "purge.requested"
    schema_version: Literal[1] = 1
    purge_id: UUID
    scope: Literal["retention", "project", "connection"]


@event_type("items.purged", 1)
class ItemsPurgedV1(EventPayload):
    event_name: ClassVar[str] = "items.purged"
    schema_version: Literal[1] = 1
    purge_id: UUID
    record_type: Literal["message", "thread", "note"]
    ids: list[UUID]


@event_type("proposal.requested", 1)
class ProposalRequestedV1(EventPayload):
    """Durable handoff to the project proposal runner (P3-07)."""

    event_name: ClassVar[str] = "proposal.requested"
    schema_version: Literal[1] = 1
    triage_id: UUID
    project_id: UUID
    context_item_id: UUID


@event_type("proposal.posted", 1)
class ProposalPostedV1(EventPayload):
    event_name: ClassVar[str] = "proposal.posted"
    schema_version: Literal[1] = 1
    proposal_id: UUID
    project_id: UUID
