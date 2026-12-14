"""communication triage

Revision ID: integrations_0010
Revises: integrations_0009
Create Date: 2026-12-14 00:49:37.714171
"""

import sqlalchemy as sa

from tumnis.core.migration_helpers import create_tenant_table, drop_tenant_table

revision = "integrations_0010"
down_revision = "integrations_0009"
branch_labels = None
depends_on = None
phase = "expand"


def upgrade() -> None:
    create_tenant_table(
        "triage_items",
        sa.Column("item_type", sa.Text, nullable=False),
        sa.Column("item_id", sa.UUID, nullable=False),
        sa.Column("content_version", sa.Text, nullable=False),
        sa.Column("message_key", sa.LargeBinary),
        sa.Column("duplicate_of", sa.UUID),
        sa.Column("project_id", sa.UUID),
        sa.Column("route", sa.Text, nullable=False),
        sa.Column("match_conf", sa.Float),
        sa.Column("actionable_prob", sa.Float),
        sa.Column("actionable_yes", sa.Float),
        sa.Column("actionable_no", sa.Float),
        sa.Column("outgoing", sa.Boolean, nullable=False),
        sa.Column("provider", sa.Text, nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_by", sa.Text),
        sa.Column("action_decision_id", sa.UUID),
        sa.Index(
            "uq_triage_item_version",
            "workspace_id",
            "item_type",
            "item_id",
            "content_version",
            unique=True,
        ),
        sa.Index(
            "uq_triage_message",
            "workspace_id",
            "message_key",
            unique=True,
            postgresql_where=sa.text("duplicate_of IS NULL AND message_key IS NOT NULL"),
        ),
        sa.Index("ix_triage_copies", "workspace_id", "duplicate_of"),
    )


def downgrade() -> None:
    drop_tenant_table("triage_items")
