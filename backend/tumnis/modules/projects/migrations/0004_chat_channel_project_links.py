"""Allow project links to Discord channels (P3-05, FR-2.7).

The previous check already covers every existing row. Add the wider check
NOT VALID to avoid a blocking table scan. Downgrade refuses to abandon links.
"""

from alembic import op

revision = "projects_0004"
down_revision = "projects_0003"
branch_labels = None
depends_on = None
phase = "expand"

OLD_KINDS = "'person', 'domain', 'repo', 'coolify_app'"


def _check(kinds: str) -> None:
    op.drop_constraint("ck_project_links_kind", "project_links", type_="check")
    op.execute(
        "ALTER TABLE project_links ADD CONSTRAINT ck_project_links_kind"
        f" CHECK (kind IN ({kinds})) NOT VALID"
    )


def upgrade() -> None:
    _check(f"{OLD_KINDS}, 'chat_channel'")


def downgrade() -> None:
    _check(OLD_KINDS)
    op.execute("ALTER TABLE project_links VALIDATE CONSTRAINT ck_project_links_kind")
