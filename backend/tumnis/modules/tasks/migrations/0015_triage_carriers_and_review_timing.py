"""triage carriers and review timing

Revision ID: tasks_0015
Revises: tasks_0014
Create Date: 2026-12-14 01:20:44.224802
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from tumnis.core.migration_helpers import TOUCH_SQL

revision: str = "tasks_0015"
down_revision: str | Sequence[str] | None = "tasks_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# expand: additive, safe while the previous release runs (squawk checks it); contract:
# removes what the previous release needed, shipped only after it is gone.
phase = "expand"


def upgrade() -> None:
    op.add_column("tasks", sa.Column("system_role", sa.Text))
    op.add_column("tasks", sa.Column("triage_id", sa.UUID))
    op.create_index(
        "ux_tasks_ws_triage",
        "tasks",
        ["workspace_id", "triage_id"],
        unique=True,
        postgresql_where=sa.text("triage_id IS NOT NULL"),
    )
    op.add_column("review_items", sa.Column("shown_at", sa.DateTime(timezone=True)))
    op.add_column("review_items", sa.Column("capture_seconds", sa.Double))
    # Recording visibility must not invalidate the version the person is about
    # to decide. As in tasks_0007, unrelated and no-op writes still touch the row.
    op.execute(
        "CREATE OR REPLACE TRIGGER review_items_touch BEFORE UPDATE ON review_items"
        " FOR EACH ROW WHEN (NOT ("
        " (OLD.shown_at IS DISTINCT FROM NEW.shown_at"
        " OR OLD.capture_seconds IS DISTINCT FROM NEW.capture_seconds)"
        " AND to_jsonb(OLD) - 'shown_at' - 'capture_seconds'"
        " = to_jsonb(NEW) - 'shown_at' - 'capture_seconds'))"
        " EXECUTE FUNCTION app.touch_row()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER review_items_touch ON review_items")
    op.execute(TOUCH_SQL.format(table="review_items"))
    op.drop_column("review_items", "capture_seconds")
    op.drop_column("review_items", "shown_at")
    op.drop_index("ux_tasks_ws_triage", table_name="tasks")
    op.drop_column("tasks", "triage_id")
    op.drop_column("tasks", "system_role")
