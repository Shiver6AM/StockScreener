"""Autopilot: settings, candidates (challengers) and the decision log (ADR 0016).

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _fk(table: str, col: str, ref: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [col], [f"{ref}.id"], ondelete=ondelete, name=f"fk_{table}_{col}_{ref}"
    )


def _now(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    t = "autopilot_settings"
    op.create_table(
        t,
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("universe", sa.String(16), server_default="sp500", nullable=False),
        sa.Column("base_currency", sa.String(3), server_default="CAD", nullable=False),
        sa.Column("starting_cash", sa.Float(), server_default="50000", nullable=False),
        sa.Column("commission", sa.Float(), server_default="0", nullable=False),
        sa.Column("slippage_bps", sa.Float(), server_default="10", nullable=False),
        sa.Column("fx_fee_pct", sa.Float(), server_default="1.5", nullable=False),
        sa.Column("max_paper", sa.Integer(), server_default="3", nullable=False),
        sa.Column("start_profile_id", sa.Integer(), nullable=True),
        sa.Column("champion_profile_id", sa.Integer(), nullable=True),
        sa.Column("champion_account_id", sa.Integer(), nullable=True),
        sa.Column("champion_candidate_id", sa.Integer(), nullable=True),
        sa.Column("enabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_tick_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(300), nullable=True),
        _fk(t, "user_id", "users", "CASCADE"),
        _fk(t, "start_profile_id", "model_profiles", "SET NULL"),
        _fk(t, "champion_profile_id", "model_profiles", "SET NULL"),
        _fk(t, "champion_account_id", "paper_accounts", "SET NULL"),
        sa.PrimaryKeyConstraint("user_id", name=f"pk_{t}"),
    )
    t = "autopilot_candidates"
    op.create_table(
        t,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("research_run_id", sa.Integer(), nullable=True),
        sa.Column("optimizer_run_id", sa.Integer(), nullable=True),
        sa.Column("config", postgresql.JSONB(), nullable=True),
        sa.Column("strategy", postgresql.JSONB(), nullable=True),
        sa.Column("gates", postgresql.JSONB(), nullable=True),
        sa.Column("validation", postgresql.JSONB(), nullable=True),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("paper", postgresql.JSONB(), nullable=True),
        sa.Column("profile_id", sa.Integer(), nullable=True),
        sa.Column("paper_account_id", sa.Integer(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        _now("created_at"),
        _now("updated_at"),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        _fk(t, "user_id", "users", "CASCADE"),
        _fk(t, "research_run_id", "research_runs", "SET NULL"),
        _fk(t, "optimizer_run_id", "optimizer_runs", "SET NULL"),
        _fk(t, "profile_id", "model_profiles", "SET NULL"),
        _fk(t, "paper_account_id", "paper_accounts", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=f"pk_{t}"),
    )
    op.create_index("ix_autopilot_candidates_user_id_status", t, ["user_id", "status"])
    t = "autopilot_log"
    op.create_table(
        t,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        _now("at"),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        _fk(t, "user_id", "users", "CASCADE"),
        _fk(t, "candidate_id", "autopilot_candidates", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=f"pk_{t}"),
    )
    op.create_index("ix_autopilot_log_user_id_at", t, ["user_id", "at"])


def downgrade() -> None:
    op.drop_table("autopilot_log")
    op.drop_table("autopilot_candidates")
    op.drop_table("autopilot_settings")
