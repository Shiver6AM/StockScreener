"""R5 optimizer: saved optimizer runs (weights + trading-rules search, overfitting checks).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "optimizer_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("profile_id", sa.Integer(), nullable=True),
        sa.Column("model_version_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("spec", postgresql.JSONB(), nullable=False),
        sa.Column("model_config_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(12), server_default="queued", nullable=False),
        sa.Column("progress", sa.Float(), server_default="0", nullable=False),
        sa.Column("stage", sa.String(200), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("summary", postgresql.JSONB(), nullable=True),
        sa.Column("report", sa.Text(), nullable=True),
        sa.Column("suggested_config", postgresql.JSONB(), nullable=True),
        sa.Column("strategy", postgresql.JSONB(), nullable=True),
        sa.Column("trials", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_optimizer_runs"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_optimizer_runs_user_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["model_profiles.id"],
            name="fk_optimizer_runs_profile_id_model_profiles",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["model_version_id"],
            ["model_versions.id"],
            name="fk_optimizer_runs_model_version_id_model_versions",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_optimizer_runs_user_id", "optimizer_runs", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_optimizer_runs_user_id", table_name="optimizer_runs")
    op.drop_table("optimizer_runs")
