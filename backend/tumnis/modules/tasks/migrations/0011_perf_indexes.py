"""Add missing query indexes for tasks status, unattended queue, and completion (#232)."""

from alembic import op

revision = "tasks_0011"
down_revision = "tasks_0010"
branch_labels = None
depends_on = None
phase = "expand"

_INDEXES = (
    (
        "ix_tasks_ws_status",
        "CREATE INDEX ix_tasks_ws_status ON tasks (workspace_id, status) WHERE deleted_at IS NULL",
    ),
    (
        "ix_tasks_ws_unattended_queued",
        "CREATE INDEX ix_tasks_ws_unattended_queued "
        "ON tasks (workspace_id, unattended_queued_at) "
        "WHERE unattended_queued_at IS NOT NULL AND deleted_at IS NULL",
    ),
    (
        "ix_tasks_ws_completed_at",
        "CREATE INDEX ix_tasks_ws_completed_at "
        "ON tasks (workspace_id, completed_at) "
        "WHERE completed_at IS NOT NULL AND deleted_at IS NULL",
    ),
)


def upgrade() -> None:
    for _name, ddl in _INDEXES:
        op.execute(ddl)


def downgrade() -> None:
    for name, _ddl in reversed(_INDEXES):
        op.drop_index(name, table_name="tasks")
