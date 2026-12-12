"""Add missing query indexes for decision_log (#232)."""

from alembic import op

revision = "decisions_0005"
down_revision = "decisions_0004"
branch_labels = None
depends_on = None
phase = "expand"

_INDEXES = (
    (
        "ix_decision_log_ws_created",
        "CREATE INDEX ix_decision_log_ws_created ON decision_log (workspace_id, created_at)",
    ),
    (
        "ix_decision_log_ws_point_outcome",
        "CREATE INDEX ix_decision_log_ws_point_outcome "
        "ON decision_log (workspace_id, decision_point, outcome_at) "
        "WHERE outcome_at IS NOT NULL",
    ),
)


def upgrade() -> None:
    for _name, ddl in _INDEXES:
        op.execute(ddl)


def downgrade() -> None:
    for name, _ddl in reversed(_INDEXES):
        op.drop_index(name, table_name="decision_log")
