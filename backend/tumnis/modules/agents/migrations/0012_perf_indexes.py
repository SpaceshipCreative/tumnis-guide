"""Add missing query indexes for agent_profiles, runs, questions, and approvals (#232)."""

from alembic import op

revision = "agents_0012"
down_revision = "agents_0011"
branch_labels = None
depends_on = ("core_0010_audit_project_index",)
phase = "expand"

_INDEXES = (
    (
        "ix_agent_profiles_ws_api_key",
        "CREATE INDEX ix_agent_profiles_ws_api_key "
        "ON agent_profiles (workspace_id, api_key_id) "
        "WHERE api_key_id IS NOT NULL AND deleted_at IS NULL",
    ),
    (
        "ix_runs_ws_status",
        "CREATE INDEX ix_runs_ws_status ON runs (workspace_id, status)",
    ),
    (
        "ix_runs_ws_runner_status",
        "CREATE INDEX ix_runs_ws_runner_status ON runs (workspace_id, runner_id, status)",
    ),
    (
        "ix_runs_ws_created_id",
        "CREATE INDEX ix_runs_ws_created_id ON runs (workspace_id, created_at DESC, id DESC)",
    ),
    (
        "ix_questions_ws_review_item",
        "CREATE INDEX ix_questions_ws_review_item "
        "ON questions (workspace_id, review_item_id) WHERE review_item_id IS NOT NULL",
    ),
    (
        "ix_questions_ws_status",
        "CREATE INDEX ix_questions_ws_status ON questions (workspace_id, status)",
    ),
    (
        "ix_approvals_ws_review_item",
        "CREATE INDEX ix_approvals_ws_review_item "
        "ON approvals (workspace_id, review_item_id) WHERE review_item_id IS NOT NULL",
    ),
    (
        "ix_approvals_ws_status",
        "CREATE INDEX ix_approvals_ws_status ON approvals (workspace_id, status)",
    ),
)


def upgrade() -> None:
    for _name, ddl in _INDEXES:
        op.execute(ddl)


def downgrade() -> None:
    for name, _ddl in reversed(_INDEXES):
        op.execute(f"DROP INDEX {name}")
