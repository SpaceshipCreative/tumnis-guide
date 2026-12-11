"""Add missing query indexes for knowledge documents (#232)."""

from alembic import op

revision = "knowledge_0012"
down_revision = "knowledge_0011"
branch_labels = None
depends_on = None
phase = "expand"

_INDEXES = (
    (
        "ix_documents_ws_project",
        "CREATE INDEX ix_documents_ws_project "
        "ON documents (workspace_id, project_id) WHERE deleted_at IS NULL",
    ),
    (
        "ix_documents_ws_deleted_at",
        "CREATE INDEX ix_documents_ws_deleted_at "
        "ON documents (workspace_id, deleted_at) WHERE deleted_at IS NOT NULL",
    ),
    (
        "ix_documents_ws_raw_payload",
        "CREATE INDEX ix_documents_ws_raw_payload "
        "ON documents (workspace_id, raw_payload_id) WHERE raw_payload_id IS NOT NULL",
    ),
)


def upgrade() -> None:
    for _name, ddl in _INDEXES:
        op.execute(ddl)


def downgrade() -> None:
    for name, _ddl in reversed(_INDEXES):
        op.drop_index(name, table_name="documents")
