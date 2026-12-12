"""Offline task capture receipts (P0-25, FR-3.10).

Keep only digests and the resulting task ID. No cascading foreign key: an old
device must not recreate a task after it was removed from the trash.
"""

import sqlalchemy as sa

from tumnis.core.migration_helpers import create_tenant_table, drop_tenant_table

revision = "tasks_0011"
down_revision = "tasks_0010"
branch_labels = None
depends_on = None
phase = "expand"


def upgrade() -> None:
    create_tenant_table(
        "task_captures",
        sa.Column("key_hash", sa.LargeBinary, nullable=False),
        sa.Column("request_hash", sa.LargeBinary, nullable=False),
        sa.Column("task_id", sa.Uuid, nullable=False),
        sa.Index(
            "ux_task_captures_ws_actor_key", "workspace_id", "created_by", "key_hash", unique=True
        ),
    )


def downgrade() -> None:
    drop_tenant_table("task_captures")
