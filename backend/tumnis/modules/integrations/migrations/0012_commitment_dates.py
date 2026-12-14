"""commitment dates and link undo

Revision ID: integrations_0012
Revises: integrations_0011
Create Date: 2026-12-14 02:11:46.543300
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "integrations_0012"
down_revision: str | Sequence[str] | None = "integrations_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# expand: additive, safe while the previous release runs (squawk checks it); contract:
# removes what the previous release needed, shipped only after it is gone.
phase = "expand"


def upgrade() -> None:
    op.add_column("proposals", sa.Column("due_on", sa.Date, nullable=True))
    op.add_column("proposals", sa.Column("link_undo", JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("proposals", "link_undo")
    op.drop_column("proposals", "due_on")
