"""Index audit_log project activity queries (#232)."""

from alembic import op

revision = "core_0010_audit_project_index"
down_revision = "core_0009_archived_blobs"
branch_labels = None
depends_on = None
phase = "expand"


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_audit_ws_project_occurred "
        "ON audit_log (workspace_id, (details->>'project_id'), occurred_at DESC, id DESC) "
        "WHERE details ? 'project_id'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_audit_ws_project_occurred")
