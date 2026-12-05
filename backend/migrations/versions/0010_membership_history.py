"""R7 survivorship: where each membership row came from, and the price backfill for former
index members.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "universe_members",
        sa.Column("source", sa.String(16), server_default="sync", nullable=False),
    )
    op.add_column(
        "securities", sa.Column("backfill_checked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("securities", sa.Column("backfill_tried", sa.String(32), nullable=True))


def downgrade() -> None:
    op.drop_column("securities", "backfill_tried")
    op.drop_column("securities", "backfill_checked_at")
    op.drop_column("universe_members", "source")
