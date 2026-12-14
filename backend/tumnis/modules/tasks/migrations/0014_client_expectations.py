"""client expectations

Revision ID: tasks_0014
Revises: tasks_0013
Create Date: 2026-12-13 21:01:22.598169
"""

from collections.abc import Sequence

import sqlalchemy as sa

from tumnis.core.migration_helpers import create_tenant_table, drop_tenant_table

revision: str = "tasks_0014"
down_revision: str | Sequence[str] | None = "tasks_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# expand: additive, safe while the previous release runs (squawk checks it); contract:
# removes what the previous release needed, shipped only after it is gone.
phase = "expand"


def upgrade() -> None:
    create_tenant_table(
        "client_expectations",
        sa.Column("project_id", sa.UUID, sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("contact", sa.Text, nullable=False),
        sa.Column("expected_response", sa.Text, nullable=False),
        sa.Column("requested_on", sa.Date, nullable=False),
        sa.Column("check_in_on", sa.Date, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="waiting"),
        sa.Column("task_id", sa.UUID, sa.ForeignKey("tasks.id", ondelete="SET NULL")),
        sa.Column(
            "context_item_id", sa.UUID, sa.ForeignKey("context_items.id", ondelete="SET NULL")
        ),
        sa.CheckConstraint("check_in_on >= requested_on", name="ck_client_expectations_dates"),
        sa.CheckConstraint(
            "status IN ('waiting', 'received', 'cancelled')", name="ck_client_expectations_status"
        ),
        sa.Index(
            "ix_client_expectations_ws_project_check_in",
            "workspace_id",
            "project_id",
            "check_in_on",
            "requested_on",
            "id",
            postgresql_where=sa.text("deleted_at IS NULL AND status = 'waiting'"),
        ),
    )


def downgrade() -> None:
    drop_tenant_table("client_expectations")
