"""Add missing query indexes for calendar events (#232)."""

from alembic import op

revision = "calendar_0003"
down_revision = "calendar_0002"
branch_labels = None
depends_on = None
phase = "expand"

_INDEXES = (
    (
        "ix_events_ws_start_at",
        "CREATE INDEX ix_events_ws_start_at "
        "ON events (workspace_id, start_at) WHERE deleted_at IS NULL",
    ),
    (
        "ix_events_ws_calendar_id",
        "CREATE INDEX ix_events_ws_calendar_id "
        "ON events (workspace_id, calendar_id) WHERE deleted_at IS NULL",
    ),
    (
        "ix_events_ws_raw_payload",
        "CREATE INDEX ix_events_ws_raw_payload "
        "ON events (workspace_id, raw_payload_id) WHERE raw_payload_id IS NOT NULL",
    ),
)


def upgrade() -> None:
    for _name, ddl in _INDEXES:
        op.execute(ddl)


def downgrade() -> None:
    for name, _ddl in reversed(_INDEXES):
        op.drop_index(name, table_name="events")
