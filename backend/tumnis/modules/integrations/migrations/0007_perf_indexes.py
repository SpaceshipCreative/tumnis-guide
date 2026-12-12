"""Add query indexes for canonical raw_payload_id FKs, context_items, and messages (#232)."""

from alembic import op

revision = "integrations_0007"
down_revision = "integrations_0006"
branch_labels = None
depends_on = None
phase = "expand"

_INDEXES = (
    (
        "ix_people_ws_raw_payload",
        "people",
        "CREATE INDEX ix_people_ws_raw_payload "
        "ON people (workspace_id, raw_payload_id) WHERE raw_payload_id IS NOT NULL",
    ),
    (
        "ix_threads_ws_raw_payload",
        "threads",
        "CREATE INDEX ix_threads_ws_raw_payload "
        "ON threads (workspace_id, raw_payload_id) WHERE raw_payload_id IS NOT NULL",
    ),
    (
        "ix_messages_ws_raw_payload",
        "messages",
        "CREATE INDEX ix_messages_ws_raw_payload "
        "ON messages (workspace_id, raw_payload_id) WHERE raw_payload_id IS NOT NULL",
    ),
    (
        "ix_notes_ws_raw_payload",
        "notes",
        "CREATE INDEX ix_notes_ws_raw_payload "
        "ON notes (workspace_id, raw_payload_id) WHERE raw_payload_id IS NOT NULL",
    ),
    (
        "ix_artifacts_ws_raw_payload",
        "artifacts",
        "CREATE INDEX ix_artifacts_ws_raw_payload "
        "ON artifacts (workspace_id, raw_payload_id) WHERE raw_payload_id IS NOT NULL",
    ),
    (
        "ix_context_items_ws_target",
        "context_items",
        "CREATE INDEX ix_context_items_ws_target "
        "ON context_items (workspace_id, target_type, target_id) WHERE deleted_at IS NULL",
    ),
    (
        "ix_messages_ws_thread_sent",
        "messages",
        "CREATE INDEX ix_messages_ws_thread_sent ON messages (workspace_id, thread_id, sent_at)",
    ),
)


def upgrade() -> None:
    for _name, _table, ddl in _INDEXES:
        op.execute(ddl)


def downgrade() -> None:
    for name, table, _ddl in reversed(_INDEXES):
        op.drop_index(name, table_name=table)
