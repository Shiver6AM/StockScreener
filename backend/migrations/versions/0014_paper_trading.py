"""Phase 7: paper trading accounts, positions, orders, equity and the trade journal.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _fk(table: str, col: str, ref: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [col], [f"{ref}.id"], ondelete=ondelete, name=f"fk_{table}_{col}_{ref}"
    )


def _now(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "paper_accounts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("base_currency", sa.String(3), nullable=False),
        sa.Column("starting_cash", sa.Float(), nullable=False),
        sa.Column("cash", sa.Float(), nullable=False),
        sa.Column("mode", sa.String(8), server_default="manual", nullable=False),
        sa.Column("profile_id", sa.Integer(), nullable=True),
        sa.Column("strategy", postgresql.JSONB(), nullable=True),
        sa.Column("universe", sa.String(16), nullable=True),
        sa.Column("watchlist_id", sa.Integer(), nullable=True),
        sa.Column("commission", sa.Float(), server_default="0", nullable=False),
        sa.Column("slippage_bps", sa.Float(), server_default="10", nullable=False),
        sa.Column("fx_fee_pct", sa.Float(), server_default="0", nullable=False),
        sa.Column("fractional", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("paused", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("sessions_done", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_exit", postgresql.JSONB(), nullable=True),
        sa.Column("started_on", sa.Date(), nullable=False),
        sa.Column("processed_through", sa.Date(), nullable=True),
        sa.Column("last_error", sa.String(300), nullable=True),
        _now("created_at"),
        _fk("paper_accounts", "user_id", "users", "CASCADE"),
        _fk("paper_accounts", "profile_id", "model_profiles", "SET NULL"),
        _fk("paper_accounts", "watchlist_id", "watchlists", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_paper_accounts"),
        sa.UniqueConstraint("user_id", "name", name="uq_paper_accounts_user_id_name"),
    )
    op.create_index("ix_paper_accounts_user_id", "paper_accounts", ["user_id"])
    op.create_table(
        "paper_positions",
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("shares", sa.Float(), nullable=False),
        sa.Column("cost_base", sa.Float(), nullable=False),
        sa.Column("entry_price", sa.Float(), nullable=False),
        sa.Column("opened_on", sa.Date(), nullable=False),
        sa.Column("peak", sa.Float(), nullable=False),
        sa.Column("held_sessions", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_close", sa.Float(), nullable=True),
        _fk("paper_positions", "account_id", "paper_accounts", "CASCADE"),
        _fk("paper_positions", "security_id", "securities", "CASCADE"),
        sa.PrimaryKeyConstraint("account_id", "security_id", name="pk_paper_positions"),
    )
    op.create_table(
        "paper_orders",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("side", sa.String(8), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=True),
        sa.Column("status", sa.String(10), server_default="pending", nullable=False),
        sa.Column("source", sa.String(8), server_default="manual", nullable=False),
        sa.Column("reason", sa.String(32), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("filled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fill_price", sa.Float(), nullable=True),
        sa.Column("fill_shares", sa.Float(), nullable=True),
        sa.Column("cash_change", sa.Float(), nullable=True),
        sa.Column("commission", sa.Float(), nullable=True),
        sa.Column("fx_rate", sa.Float(), nullable=True),
        sa.Column("realized", sa.Float(), nullable=True),
        sa.Column("message", sa.String(300), nullable=True),
        _fk("paper_orders", "account_id", "paper_accounts", "CASCADE"),
        _fk("paper_orders", "security_id", "securities", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_paper_orders"),
    )
    op.create_index("ix_paper_orders_account_id_status", "paper_orders", ["account_id", "status"])
    op.create_table(
        "paper_equity",
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("equity", sa.Float(), nullable=False),
        sa.Column("cash", sa.Float(), nullable=False),
        sa.Column("invested", sa.Float(), nullable=False),
        _fk("paper_equity", "account_id", "paper_accounts", "CASCADE"),
        sa.PrimaryKeyConstraint("account_id", "date", name="pk_paper_equity"),
    )
    op.create_table(
        "journal_entries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=True),
        sa.Column("security_id", sa.Integer(), nullable=True),
        sa.Column("order_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(8), server_default="note", nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("tags", postgresql.JSONB(), nullable=True),
        _now("created_at"),
        _now("updated_at"),
        _fk("journal_entries", "user_id", "users", "CASCADE"),
        _fk("journal_entries", "account_id", "paper_accounts", "CASCADE"),
        _fk("journal_entries", "security_id", "securities", "SET NULL"),
        _fk("journal_entries", "order_id", "paper_orders", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_journal_entries"),
    )
    op.create_index("ix_journal_entries_user_id", "journal_entries", ["user_id"])


def downgrade() -> None:
    op.drop_table("journal_entries")
    op.drop_table("paper_equity")
    op.drop_table("paper_orders")
    op.drop_table("paper_positions")
    op.drop_table("paper_accounts")
