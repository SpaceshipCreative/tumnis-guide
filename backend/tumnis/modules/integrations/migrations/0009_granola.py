"""granola meeting links

Revision ID: integrations_0009
Revises: integrations_0008
Create Date: 2026-12-13 23:08:03.806221
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "integrations_0009"
down_revision: str | Sequence[str] | None = "integrations_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# expand: additive, safe while the previous release runs (squawk checks it); contract:
# removes what the previous release needed, shipped only after it is gone.
phase = "expand"


def upgrade() -> None:
    op.add_column("connections", sa.Column("consent_version", sa.Integer, nullable=True))
    op.add_column("connections", sa.Column("test_pending", sa.Boolean, nullable=True))
    # Advisory like event_external_id. The calendar owns its lifecycle.
    op.add_column("notes", sa.Column("event_id", sa.UUID, nullable=True))


def downgrade() -> None:
    op.drop_column("connections", "test_pending")
    op.drop_column("connections", "consent_version")
    op.drop_column("notes", "event_id")
