"""Phase 6: social communities, accounts, posts, post->security links, credibility history.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "social_sources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("community", sa.String(100), nullable=False),
        sa.Column("region", sa.String(8), nullable=False),
        sa.Column("weight", sa.Float(), server_default="1", nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("credibility", sa.Float(), nullable=True),
        sa.Column("credibility_weight", sa.Float(), nullable=True),
        sa.Column("calls", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(300), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column("items_total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_social_sources"),
        sa.UniqueConstraint("platform", "community", name="uq_social_sources_platform_community"),
    )
    op.create_table(
        "social_authors",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("handle", sa.String(100), nullable=False),
        sa.Column("account_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("karma", sa.Integer(), nullable=True),
        sa.Column("info_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("posts_total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("flagged_total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("credibility", sa.Float(), nullable=True),
        sa.Column("credibility_weight", sa.Float(), nullable=True),
        sa.Column("calls", sa.Integer(), server_default="0", nullable=False),
        sa.Column("weight_override", sa.Float(), nullable=True),
        sa.Column("muted", sa.Boolean(), server_default="false", nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_social_authors"),
        sa.UniqueConstraint("platform", "handle", name="uq_social_authors_platform_handle"),
    )
    op.create_table(
        "social_posts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("external_id", sa.String(40), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=True),
        sa.Column("url", sa.String(500), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("votes", sa.Integer(), nullable=True),
        sa.Column("comments", sa.Integer(), nullable=True),
        sa.Column("simhash", sa.BigInteger(), nullable=False),
        sa.Column("sentiment", sa.Float(), nullable=True),
        sa.Column("sentiment_confidence", sa.Float(), nullable=True),
        sa.Column("sentiment_model", sa.String(20), nullable=True),
        sa.Column("spam_score", sa.Float(), server_default="0", nullable=False),
        sa.Column("spam_flags", postgresql.JSONB(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_social_posts"),
        sa.ForeignKeyConstraint(["source_id"], ["social_sources.id"],
                                name="fk_social_posts_source_id_social_sources",
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["author_id"], ["social_authors.id"],
                                name="fk_social_posts_author_id_social_authors",
                                ondelete="SET NULL"),
        sa.UniqueConstraint("platform", "external_id",
                            name="uq_social_posts_platform_external_id"),
    )
    op.create_index("ix_social_posts_source_id", "social_posts", ["source_id"])
    op.create_index("ix_social_posts_author_id", "social_posts", ["author_id"])
    op.create_index("ix_social_posts_available_at", "social_posts", ["available_at"])
    op.create_table(
        "social_post_links",
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("relevance", sa.Float(), nullable=False),
        sa.Column("method", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("post_id", "security_id", name="pk_social_post_links"),
        sa.ForeignKeyConstraint(["post_id"], ["social_posts.id"],
                                name="fk_social_post_links_post_id_social_posts",
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["security_id"], ["securities.id"],
                                name="fk_social_post_links_security_id_securities",
                                ondelete="CASCADE"),
    )
    op.create_index("ix_social_post_links_security_id", "social_post_links", ["security_id"])
    op.create_table(
        "social_credibility",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("calls", sa.Integer(), nullable=False),
        sa.Column("right", sa.Integer(), nullable=False),
        sa.Column("hit_rate", sa.Float(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("avg_excess", sa.Float(), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_social_credibility"),
    )
    op.create_index("ix_social_credibility_kind_entity_id", "social_credibility",
                    ["kind", "entity_id", "computed_at"])


def downgrade() -> None:
    op.drop_table("social_credibility")
    op.drop_table("social_post_links")
    op.drop_table("social_posts")
    op.drop_table("social_authors")
    op.drop_table("social_sources")
