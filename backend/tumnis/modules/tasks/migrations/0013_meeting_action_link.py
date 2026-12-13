"""meeting action link

Revision ID: tasks_0013
Revises: tasks_0012
Create Date: 2026-12-13 16:14:36.564553
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "tasks_0013"
down_revision: str | Sequence[str] | None = "tasks_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# expand: additive, safe while the previous release runs (squawk checks it); contract:
# removes what the previous release needed, shipped only after it is gone.
phase = "expand"


def upgrade() -> None:
    op.add_column("task_context_items", sa.Column("meeting_action_id", sa.UUID, nullable=True))
    op.create_index(
        "ix_task_context_items_ws_action",
        "task_context_items",
        ["workspace_id", "meeting_action_id"],
        postgresql_where=sa.text("meeting_action_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_task_context_items_ws_action", table_name="task_context_items")
    op.drop_column("task_context_items", "meeting_action_id")
