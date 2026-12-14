"""reviewable communication proposals

Revision ID: integrations_0011
Revises: integrations_0010
Create Date: 2026-12-14 01:20:29.075711
"""

import sqlalchemy as sa

from tumnis.core.migration_helpers import create_tenant_table, drop_tenant_table

revision = "integrations_0011"
down_revision = "integrations_0010"
branch_labels = None
depends_on = None
phase = "expand"


def upgrade() -> None:
    create_tenant_table(
        "proposals",
        sa.Column("project_id", sa.UUID, nullable=False),
        sa.Column("run_id", sa.UUID, nullable=False),
        sa.Column("context_item_id", sa.UUID, sa.ForeignKey("context_items.id"), nullable=False),
        sa.Column("source_key", sa.Text, nullable=False),
        # Stable replay key, even after a person edits the displayed title.
        sa.Column("run_title", sa.Text, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("label", sa.Text, nullable=False),
        sa.Column("estimate_minutes", sa.Integer),
        sa.Column("first_action", sa.Text, nullable=False),
        sa.Column("acceptance_criteria", sa.Text),
        sa.Column("parent_ref", sa.Text),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("duplicate_of_task_id", sa.UUID),
        sa.Column("duplicate_prob", sa.Float),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.Column("tainted", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("accepted_task_id", sa.UUID),
        sa.Column("accepted_task_version", sa.Integer),
        sa.Column("decided_by", sa.Text),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('pending','accepted','rejected','rejected_duplicate','snoozed')",
            name="ck_proposals_status",
        ),
        sa.CheckConstraint("tainted", name="ck_proposals_tainted"),
        sa.Index("uq_proposals_run_title", "workspace_id", "run_id", "run_title", unique=True),
        sa.Index("ix_proposals_source", "workspace_id", "source_key"),
        sa.Index("ix_proposals_decisions", "workspace_id", "project_id", "decided_at"),
    )


def downgrade() -> None:
    drop_tenant_table("proposals")
