"""review reranking keeps version

Revision ID: tasks_0016
Revises: tasks_0015
Create Date: 2026-12-14 02:16:30.961922
"""

from collections.abc import Sequence

from alembic import op

revision: str = "tasks_0016"
down_revision: str | Sequence[str] | None = "tasks_0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# expand: additive, safe while the previous release runs (squawk checks it); contract:
# removes what the previous release needed, shipped only after it is gone.
phase = "expand"


def upgrade() -> None:
    # A score refresh moves a review in the queue without changing the decision
    # shown to the user. Keep touching mixed edits and no-ops as in tasks_0015.
    op.execute(
        "CREATE OR REPLACE TRIGGER review_items_touch BEFORE UPDATE ON review_items"
        " FOR EACH ROW WHEN (NOT ("
        " (OLD.shown_at IS DISTINCT FROM NEW.shown_at"
        " OR OLD.capture_seconds IS DISTINCT FROM NEW.capture_seconds"
        " OR OLD.blocking_impact IS DISTINCT FROM NEW.blocking_impact"
        " OR OLD.jev_factor IS DISTINCT FROM NEW.jev_factor"
        " OR OLD.decision_id IS DISTINCT FROM NEW.decision_id)"
        " AND to_jsonb(OLD) - ARRAY['shown_at','capture_seconds',"
        "'blocking_impact','jev_factor','decision_id']"
        " = to_jsonb(NEW) - ARRAY['shown_at','capture_seconds',"
        "'blocking_impact','jev_factor','decision_id']))"
        " EXECUTE FUNCTION app.touch_row()"
    )


def downgrade() -> None:
    op.execute(
        "CREATE OR REPLACE TRIGGER review_items_touch BEFORE UPDATE ON review_items"
        " FOR EACH ROW WHEN (NOT ("
        " (OLD.shown_at IS DISTINCT FROM NEW.shown_at"
        " OR OLD.capture_seconds IS DISTINCT FROM NEW.capture_seconds)"
        " AND to_jsonb(OLD) - 'shown_at' - 'capture_seconds'"
        " = to_jsonb(NEW) - 'shown_at' - 'capture_seconds'))"
        " EXECUTE FUNCTION app.touch_row()"
    )
