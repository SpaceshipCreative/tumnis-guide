"""Remember which incoming messages each workspace user has read."""

import sqlalchemy as sa

from tumnis.core.migration_helpers import create_tenant_table, drop_tenant_table

revision = "integrations_0008"
down_revision = "integrations_0007"
branch_labels = None
depends_on = None
phase = "expand"


def upgrade() -> None:
    create_tenant_table(
        "message_reads",
        sa.Column(
            "message_id", sa.UUID, sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Index(
            "uq_message_reads_ws_message_reader",
            "workspace_id",
            "message_id",
            "created_by",
            unique=True,
        ),
        sa.Index("ix_message_reads_message", "message_id"),
    )


def downgrade() -> None:
    drop_tenant_table("message_reads")
