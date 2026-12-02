"""Phase 4: model profiles, versioned model configs and stored scores.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("horizon", sa.String(16), nullable=False),
        sa.Column("is_default", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("archived", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_model_profiles"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"],
                                name="fk_model_profiles_user_id_users", ondelete="CASCADE"),
        sa.UniqueConstraint("user_id", "name", name="uq_model_profiles_user_id_name"),
    )
    op.create_index("ix_model_profiles_user_id", "model_profiles", ["user_id"])

    op.create_table(
        "model_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("profile_id", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("config", postgresql.JSONB(), nullable=False),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_model_versions"),
        sa.ForeignKeyConstraint(["profile_id"], ["model_profiles.id"],
                                name="fk_model_versions_profile_id_model_profiles",
                                ondelete="CASCADE"),
        sa.UniqueConstraint("profile_id", "version", name="uq_model_versions_profile_id_version"),
    )
    op.create_index("ix_model_versions_profile_id", "model_versions", ["profile_id"])

    op.create_table(
        "scores",
        sa.Column("model_version_id", sa.Integer(), nullable=False),
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("composite", sa.Float(), nullable=False),
        sa.Column("rating", sa.String(12), nullable=False),
        sa.Column("confidence", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("summary", postgresql.JSONB(), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.PrimaryKeyConstraint("model_version_id", "security_id", "date", name="pk_scores"),
        sa.ForeignKeyConstraint(["model_version_id"], ["model_versions.id"],
                                name="fk_scores_model_version_id_model_versions",
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["security_id"], ["securities.id"],
                                name="fk_scores_security_id_securities", ondelete="CASCADE"),
    )
    op.execute(
        "SELECT create_hypertable('scores', 'date', "
        "chunk_time_interval => INTERVAL '1 year', create_default_indexes => false)"
    )
    op.create_index("ix_scores_model_version_id_date", "scores", ["model_version_id", "date"])


def downgrade() -> None:
    op.drop_table("scores")
    op.drop_index("ix_model_versions_profile_id", table_name="model_versions")
    op.drop_table("model_versions")
    op.drop_index("ix_model_profiles_user_id", table_name="model_profiles")
    op.drop_table("model_profiles")
