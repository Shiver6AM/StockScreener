"""R1: daily analyst/estimate/short-interest snapshots; remember how far back prices go.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("securities", sa.Column("history_from", sa.Date(), nullable=True))
    # Securities that already have prices: their history starts at the first stored bar.
    op.execute(
        "UPDATE securities s SET history_from = p.first "
        "FROM (SELECT security_id, min(date) AS first FROM price_bars GROUP BY security_id) p "
        "WHERE p.security_id = s.id"
    )
    op.create_table(
        "analyst_snapshots",
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("strong_buy", sa.Integer(), nullable=True),
        sa.Column("buy", sa.Integer(), nullable=True),
        sa.Column("hold", sa.Integer(), nullable=True),
        sa.Column("sell", sa.Integer(), nullable=True),
        sa.Column("strong_sell", sa.Integer(), nullable=True),
        sa.Column("recommendation_mean", sa.Float(), nullable=True),
        sa.Column("analysts", sa.Integer(), nullable=True),
        sa.Column("target_mean", sa.Float(), nullable=True),
        sa.Column("target_median", sa.Float(), nullable=True),
        sa.Column("target_high", sa.Float(), nullable=True),
        sa.Column("target_low", sa.Float(), nullable=True),
        sa.Column("quote_currency", sa.String(3), nullable=True),
        sa.Column("shares_short", sa.Float(), nullable=True),
        sa.Column("shares_short_prior", sa.Float(), nullable=True),
        sa.Column("short_date", sa.Date(), nullable=True),
        sa.Column("short_ratio", sa.Float(), nullable=True),
        sa.Column("short_pct_float", sa.Float(), nullable=True),
        sa.Column("short_pct_outstanding", sa.Float(), nullable=True),
        sa.Column("float_shares", sa.Float(), nullable=True),
        sa.Column("most_recent_quarter", sa.Date(), nullable=True),
        sa.Column("next_fiscal_year_end", sa.Date(), nullable=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("security_id", "snapshot_date", name="pk_analyst_snapshots"),
        sa.ForeignKeyConstraint(
            ["security_id"],
            ["securities.id"],
            name="fk_analyst_snapshots_security_id_securities",
            ondelete="CASCADE",
        ),
    )
    op.create_table(
        "estimate_snapshots",
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("period", sa.String(4), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("eps_avg", sa.Float(), nullable=True),
        sa.Column("eps_low", sa.Float(), nullable=True),
        sa.Column("eps_high", sa.Float(), nullable=True),
        sa.Column("eps_year_ago", sa.Float(), nullable=True),
        sa.Column("eps_analysts", sa.Integer(), nullable=True),
        sa.Column("eps_growth", sa.Float(), nullable=True),
        sa.Column("revenue_avg", sa.Float(), nullable=True),
        sa.Column("revenue_low", sa.Float(), nullable=True),
        sa.Column("revenue_high", sa.Float(), nullable=True),
        sa.Column("revenue_analysts", sa.Integer(), nullable=True),
        sa.Column("revenue_growth", sa.Float(), nullable=True),
        sa.Column("eps_current", sa.Float(), nullable=True),
        sa.Column("eps_7d_ago", sa.Float(), nullable=True),
        sa.Column("eps_30d_ago", sa.Float(), nullable=True),
        sa.Column("eps_60d_ago", sa.Float(), nullable=True),
        sa.Column("eps_90d_ago", sa.Float(), nullable=True),
        sa.Column("up_7d", sa.Integer(), nullable=True),
        sa.Column("up_30d", sa.Integer(), nullable=True),
        sa.Column("down_7d", sa.Integer(), nullable=True),
        sa.Column("down_30d", sa.Integer(), nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.PrimaryKeyConstraint(
            "security_id", "snapshot_date", "period", name="pk_estimate_snapshots"
        ),
        sa.ForeignKeyConstraint(
            ["security_id"],
            ["securities.id"],
            name="fk_estimate_snapshots_security_id_securities",
            ondelete="CASCADE",
        ),
    )


def downgrade() -> None:
    op.drop_table("estimate_snapshots")
    op.drop_table("analyst_snapshots")
    op.drop_column("securities", "history_from")
