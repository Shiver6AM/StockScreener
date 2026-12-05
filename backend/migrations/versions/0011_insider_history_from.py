"""R3: how far back each company's insider trades (Form 4) were requested, so a longer
INSIDER_HISTORY_DAYS fetches the older filings once.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("securities", sa.Column("insider_history_from", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("securities", "insider_history_from")
