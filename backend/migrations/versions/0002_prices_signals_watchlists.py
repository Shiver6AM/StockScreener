"""Phase 1: markets, price bars, FX, signals, watchlists, job runs, provider usage.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # securities.exchange (MIC) -> securities.market (US / TSX); no rows exist yet.
    op.drop_constraint("uq_securities_symbol_exchange", "securities", type_="unique")
    op.alter_column(
        "securities", "exchange", new_column_name="market", type_=sa.String(8),
        existing_nullable=False,
    )
    op.create_unique_constraint("uq_securities_symbol_market", "securities", ["symbol", "market"])

    op.create_table(
        "price_bars",
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("open", sa.Float(), nullable=False),
        sa.Column("high", sa.Float(), nullable=False),
        sa.Column("low", sa.Float(), nullable=False),
        sa.Column("close", sa.Float(), nullable=False),
        sa.Column("volume", sa.BigInteger(), nullable=False),
        sa.Column("dividend", sa.Float(), server_default="0", nullable=False),
        sa.Column("split_ratio", sa.Float(), server_default="1", nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column(
            "ingested_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("security_id", "date", name="pk_price_bars"),
        sa.ForeignKeyConstraint(
            ["security_id"], ["securities.id"], name="fk_price_bars_security_id_securities",
            ondelete="CASCADE",
        ),
    )
    op.execute(
        "SELECT create_hypertable('price_bars', 'date', "
        "chunk_time_interval => INTERVAL '1 year', create_default_indexes => false)"
    )

    op.create_table(
        "fx_rates",
        sa.Column("pair", sa.String(6), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("rate", sa.Float(), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column(
            "ingested_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("pair", "date", name="pk_fx_rates"),
    )

    op.create_table(
        "signals",
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("signal_type", sa.String(64), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=True),
        sa.Column(
            "computed_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("security_id", "signal_type", "date", name="pk_signals"),
        sa.ForeignKeyConstraint(
            ["security_id"], ["securities.id"], name="fk_signals_security_id_securities",
            ondelete="CASCADE",
        ),
    )
    op.execute(
        "SELECT create_hypertable('signals', 'date', "
        "chunk_time_interval => INTERVAL '1 year', create_default_indexes => false)"
    )
    op.create_index("ix_signals_security_id_date", "signals", ["security_id", "date"])

    op.create_table(
        "watchlists",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_watchlists"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_watchlists_user_id_users", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("user_id", "name", name="uq_watchlists_user_id_name"),
    )
    op.create_index("ix_watchlists_user_id", "watchlists", ["user_id"])

    op.create_table(
        "watchlist_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("watchlist_id", sa.Integer(), nullable=False),
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column(
            "added_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("note", sa.String(500), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_watchlist_items"),
        sa.ForeignKeyConstraint(
            ["watchlist_id"], ["watchlists.id"],
            name="fk_watchlist_items_watchlist_id_watchlists", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["security_id"], ["securities.id"],
            name="fk_watchlist_items_security_id_securities", ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "watchlist_id", "security_id", name="uq_watchlist_items_watchlist_id_security_id"
        ),
    )
    op.create_index("ix_watchlist_items_watchlist_id", "watchlist_items", ["watchlist_id"])
    op.create_index("ix_watchlist_items_security_id", "watchlist_items", ["security_id"])

    op.create_table(
        "job_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_name", sa.String(64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_job_runs"),
    )
    op.create_index("ix_job_runs_job_name_started_at", "job_runs", ["job_name", "started_at"])

    op.create_table(
        "provider_usage",
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("requests", sa.Integer(), server_default="0", nullable=False),
        sa.Column("errors", sa.Integer(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("provider", "day", name="pk_provider_usage"),
    )


def downgrade() -> None:
    op.drop_table("provider_usage")
    op.drop_table("job_runs")
    op.drop_table("watchlist_items")
    op.drop_table("watchlists")
    op.drop_table("signals")
    op.drop_table("fx_rates")
    op.drop_table("price_bars")
    op.drop_constraint("uq_securities_symbol_market", "securities", type_="unique")
    op.alter_column(
        "securities", "market", new_column_name="exchange", type_=sa.String(16),
        existing_nullable=False,
    )
    op.create_unique_constraint(
        "uq_securities_symbol_exchange", "securities", ["symbol", "exchange"]
    )
