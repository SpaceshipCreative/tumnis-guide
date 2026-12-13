"""client follow ups

Revision ID: tasks_0012
Revises: tasks_0011
Create Date: 2026-12-13 12:47:37.816544
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "tasks_0012"
down_revision: str | Sequence[str] | None = "tasks_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# expand: additive, safe while the previous release runs (squawk checks it); contract:
# removes what the previous release needed, shipped only after it is gone.
phase = "expand"


def upgrade() -> None:
    op.add_column("tasks", sa.Column("client_contact", sa.Text, nullable=True))


def downgrade() -> None:
    op.drop_column("tasks", "client_contact")
