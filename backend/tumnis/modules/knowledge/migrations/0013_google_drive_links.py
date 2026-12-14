"""Selected Google Drive files, linked folders and their membership (P3-11)."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from tumnis.core.migration_helpers import create_tenant_table, drop_tenant_table

revision = "knowledge_0013"
down_revision = "knowledge_0012"
branch_labels = None
depends_on = None
phase = "expand"


def upgrade() -> None:
    create_tenant_table(
        "google_drive_links",
        sa.Column("connection_id", UUID, sa.ForeignKey("connections.id"), nullable=False),
        sa.Column("project_id", UUID, sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("file_id", sa.Text, nullable=False),
        sa.Column("folder", sa.Boolean, nullable=False),
        sa.Column("parent_id", UUID, sa.ForeignKey("google_drive_links.id")),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id")),
        sa.Column("pending_version_id", UUID, sa.ForeignKey("document_versions.id")),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("status_detail", sa.Text),
        sa.Column("last_sync_at", sa.TIMESTAMP(timezone=True)),
        sa.Index(
            "ux_google_links_ws_account_file",
            "workspace_id",
            "connection_id",
            "file_id",
            unique=True,
            postgresql_where=sa.text("deleted_at IS NULL"),
        ),
        sa.Index("ix_google_links_ws_project", "workspace_id", "project_id"),
        sa.Index("ix_google_links_ws_parent", "workspace_id", "parent_id"),
    )


def downgrade() -> None:
    drop_tenant_table("google_drive_links")
