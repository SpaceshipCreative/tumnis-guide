"""integrations SQLAlchemy tables owned by this module (mirrors of revisions
integrations_0001 to integrations_0012)."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, ForeignKey, LargeBinary, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tumnis.core.base import Base, TenantBase
from tumnis.core.canonical import CanonicalColumns


class Connection(TenantBase, Base):
    __tablename__ = "connections"

    kind: Mapped[str]
    provider: Mapped[str]
    owner: Mapped[str | None]
    account: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'pending_auth'"))
    cursor: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    credentials_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    key_version: Mapped[int | None]
    last_sync_at: Mapped[datetime | None]
    last_error: Mapped[str | None]
    # P3-02
    account_label: Mapped[str] = mapped_column(server_default=text("''"))
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    status_detail: Mapped[str | None]
    last_success_at: Mapped[datetime | None]
    next_sync_at: Mapped[datetime | None]
    consent_ack_at: Mapped[datetime | None]
    consent_version: Mapped[int | None]
    test_pending: Mapped[bool | None]
    failures: Mapped[int] = mapped_column(server_default=text("0"))


class RawPayload(TenantBase, Base):
    __tablename__ = "raw_payloads"

    connection_id: Mapped[UUID] = mapped_column(ForeignKey("connections.id"))
    record_type: Mapped[str]
    external_id: Mapped[str]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime]


class SyncState(TenantBase, Base):
    __tablename__ = "sync_state"

    connection_id: Mapped[UUID] = mapped_column(ForeignKey("connections.id"))
    scope: Mapped[str] = mapped_column(server_default=text("'default'"))  # P3-02
    cursor: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    page_no: Mapped[int] = mapped_column(server_default=text("0"))  # P3-02
    last_page_at: Mapped[datetime | None]
    items_seen: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))


class OAuthPending(TenantBase, Base):
    __tablename__ = "oauth_pending"

    provider: Mapped[str]
    state_hash: Mapped[bytes] = mapped_column(LargeBinary)
    verifier_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    code_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    key_version: Mapped[int]
    redirect_uri: Mapped[str]
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    connection_id: Mapped[UUID | None]  # P3-02: the connection a connect_oauth is for
    workflow_id: Mapped[str | None]
    iss: Mapped[str | None]


class Person(CanonicalColumns, TenantBase, Base):
    __tablename__ = "people"

    display_name: Mapped[str | None]
    primary_email: Mapped[str] = mapped_column(CITEXT)
    emails: Mapped[list[str]] = mapped_column(ARRAY(CITEXT), server_default=text("'{}'"))
    domains: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))


class Thread(CanonicalColumns, TenantBase, Base):
    __tablename__ = "threads"

    subject: Mapped[str | None]
    participants: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    last_message_at: Mapped[datetime | None]


class Message(CanonicalColumns, TenantBase, Base):
    __tablename__ = "messages"

    thread_id: Mapped[UUID | None] = mapped_column(ForeignKey("threads.id"))
    sent_at: Mapped[datetime | None]
    from_addr: Mapped[str | None]
    to_addrs: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    subject: Mapped[str | None]
    body_text: Mapped[str | None]
    body_html_sanitized: Mapped[str | None]
    labels: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))


class MessageRead(TenantBase, Base):
    """Membership records a read by created_by, independently of provider labels."""

    __tablename__ = "message_reads"
    message_id: Mapped[UUID] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))


class Note(CanonicalColumns, TenantBase, Base):
    __tablename__ = "notes"

    title: Mapped[str | None]
    start_at: Mapped[datetime | None]
    end_at: Mapped[datetime | None]
    attendees: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    body_text: Mapped[str | None]
    action_items: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    event_external_id: Mapped[str | None]
    event_id: Mapped[UUID | None]


class Artifact(CanonicalColumns, TenantBase, Base):
    __tablename__ = "artifacts"

    kind: Mapped[str]
    url: Mapped[str | None]
    state: Mapped[str | None]
    checks: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    tainted: Mapped[bool] = mapped_column(server_default=text("false"))


class ContextItem(TenantBase, Base):
    __tablename__ = "context_items"

    owner_type: Mapped[str]
    owner_id: Mapped[UUID]
    target_type: Mapped[str]
    target_id: Mapped[UUID | None]
    target_url: Mapped[str | None]
    tainted: Mapped[bool] = mapped_column(server_default=text("true"))
    added_by: Mapped[str]
    target_purged_at: Mapped[datetime | None]  # P3-09: what it points at was purged


class Purge(TenantBase, Base):
    """One purge (P3-09): retention's, or a user's of a project or a connection."""

    __tablename__ = "purges"

    scope: Mapped[str]
    target_id: Mapped[UUID | None]
    reason: Mapped[str]
    cutoff: Mapped[datetime | None]
    targets: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    batches: Mapped[int] = mapped_column(server_default=text("0"))
    status: Mapped[str] = mapped_column(server_default=text("'queued'"))
    finished_at: Mapped[datetime | None]


class TriageItem(TenantBase, Base):
    """The result for one source version. No body or cleartext Message-ID."""

    __tablename__ = "triage_items"

    item_type: Mapped[str]
    item_id: Mapped[UUID]
    content_version: Mapped[str]
    message_key: Mapped[bytes | None]
    duplicate_of: Mapped[UUID | None]
    project_id: Mapped[UUID | None]
    route: Mapped[str]
    match_conf: Mapped[float | None]
    actionable_prob: Mapped[float | None]
    actionable_yes: Mapped[float | None]
    actionable_no: Mapped[float | None]
    outgoing: Mapped[bool]
    provider: Mapped[str]
    decided_at: Mapped[datetime]
    reviewed_by: Mapped[str | None]
    action_decision_id: Mapped[UUID | None]


class Proposal(TenantBase, Base):
    __tablename__ = "proposals"

    project_id: Mapped[UUID]
    run_id: Mapped[UUID]
    context_item_id: Mapped[UUID] = mapped_column(ForeignKey("context_items.id"))
    source_key: Mapped[str]
    run_title: Mapped[str]
    title: Mapped[str]
    label: Mapped[str]
    estimate_minutes: Mapped[int | None]
    first_action: Mapped[str]
    acceptance_criteria: Mapped[str | None]
    parent_ref: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    duplicate_of_task_id: Mapped[UUID | None]
    duplicate_prob: Mapped[float | None]
    checked_at: Mapped[datetime | None]
    tainted: Mapped[bool] = mapped_column(server_default=text("true"))
    accepted_task_id: Mapped[UUID | None]
    accepted_task_version: Mapped[int | None]
    due_on: Mapped[date | None]
    link_undo: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    decided_by: Mapped[str | None]
    decided_at: Mapped[datetime | None]
