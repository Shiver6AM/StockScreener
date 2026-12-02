"""Phase 2: fundamentals (point-in-time facts), earnings events, insider trades, filings.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["security_id"], ["securities.id"], name=f"fk_{table}_security_id_securities",
        ondelete="CASCADE",
    )


def upgrade() -> None:
    op.add_column("securities", sa.Column("fundamentals_source", sa.String(16), nullable=True))
    op.add_column(
        "securities",
        sa.Column("fundamentals_checked_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "fundamental_facts",
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("metric", sa.String(40), nullable=False),
        sa.Column("period_type", sa.String(2), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(16), nullable=False),
        sa.Column("form", sa.String(16), nullable=True),
        sa.Column("accession", sa.String(25), nullable=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("date_estimated", sa.Boolean(), server_default="false", nullable=False),
        sa.PrimaryKeyConstraint(
            "security_id", "metric", "period_type", "period_end", "available_at",
            name="pk_fundamental_facts",
        ),
        _fk("fundamental_facts"),
    )
    op.create_index(
        "ix_fundamental_facts_security_id_available_at", "fundamental_facts",
        ["security_id", "available_at"],
    )

    op.create_table(
        "earnings_events",
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("announced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("eps_estimate", sa.Float(), nullable=True),
        sa.Column("eps_actual", sa.Float(), nullable=True),
        sa.Column("surprise_pct", sa.Float(), nullable=True),
        sa.Column("revenue_estimate", sa.Float(), nullable=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("security_id", "event_date", name="pk_earnings_events"),
        _fk("earnings_events"),
    )

    op.create_table(
        "insider_transactions",
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("accession", sa.String(25), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("insider_name", sa.String(200), nullable=False),
        sa.Column("insider_cik", sa.String(10), nullable=True),
        sa.Column("role", sa.String(200), nullable=False),
        sa.Column("is_director", sa.Boolean(), nullable=False),
        sa.Column("is_officer", sa.Boolean(), nullable=False),
        sa.Column("is_ten_pct_owner", sa.Boolean(), nullable=False),
        sa.Column("transaction_date", sa.Date(), nullable=False),
        sa.Column("code", sa.String(2), nullable=False),
        sa.Column("acquired", sa.Boolean(), nullable=False),
        sa.Column("shares", sa.Float(), nullable=False),
        sa.Column("price", sa.Float(), nullable=True),
        sa.Column("shares_after", sa.Float(), nullable=True),
        sa.Column("direct", sa.Boolean(), nullable=False),
        sa.Column("planned_10b5_1", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint(
            "security_id", "accession", "line_no", name="pk_insider_transactions"
        ),
        _fk("insider_transactions"),
    )
    op.create_index(
        "ix_insider_transactions_security_id_transaction_date", "insider_transactions",
        ["security_id", "transaction_date"],
    )

    op.create_table(
        "sec_filings",
        sa.Column("accession", sa.String(25), nullable=False),
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("form", sa.String(16), nullable=False),
        sa.Column("filing_date", sa.Date(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("report_date", sa.Date(), nullable=True),
        sa.Column("items", sa.String(100), nullable=True),
        sa.Column("primary_document", sa.String(200), nullable=True),
        sa.Column("processed", sa.Boolean(), server_default="false", nullable=False),
        sa.PrimaryKeyConstraint("accession", "security_id", name="pk_sec_filings"),
        _fk("sec_filings"),
    )
    op.create_index("ix_sec_filings_security_id_form", "sec_filings", ["security_id", "form"])


def downgrade() -> None:
    op.drop_table("sec_filings")
    op.drop_table("insider_transactions")
    op.drop_table("earnings_events")
    op.drop_table("fundamental_facts")
    op.drop_column("securities", "fundamentals_checked_at")
    op.drop_column("securities", "fundamentals_source")
