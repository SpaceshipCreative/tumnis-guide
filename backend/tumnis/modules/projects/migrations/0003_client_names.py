"""client names

Revision ID: projects_0003
Revises: projects_0002
Create Date: 2026-12-13 12:47:37.396647
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "projects_0003"
down_revision: str | Sequence[str] | None = "projects_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# expand: additive, safe while the previous release runs (squawk checks it); contract:
# removes what the previous release needed, shipped only after it is gone.
phase = "expand"


def upgrade() -> None:
    op.add_column("project_links", sa.Column("name", sa.Text, nullable=True))


def downgrade() -> None:
    op.drop_column("project_links", "name")
