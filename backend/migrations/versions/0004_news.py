"""Phase 3: news sources, authors, items and item->security links.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "news_sources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("url", sa.String(500), nullable=True),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column("region", sa.String(8), nullable=False),
        sa.Column("weight", sa.Float(), server_default="1", nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("last_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(300), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column("items_total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_news_sources"),
        sa.UniqueConstraint("name", name="uq_news_sources_name"),
    )
    op.create_table(
        "news_authors",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("weight", sa.Float(), server_default="1", nullable=False),
        sa.Column("muted", sa.Boolean(), server_default="false", nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_news_authors"),
        sa.ForeignKeyConstraint(["source_id"], ["news_sources.id"],
                                name="fk_news_authors_source_id_news_sources", ondelete="CASCADE"),
        sa.UniqueConstraint("source_id", "name", name="uq_news_authors_source_id_name"),
    )
    op.create_table(
        "news_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=True),
        sa.Column("url", sa.String(1000), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("simhash", sa.BigInteger(), nullable=False),
        sa.Column("dup_of", sa.Integer(), nullable=True),
        sa.Column("sentiment", sa.Float(), nullable=True),
        sa.Column("sentiment_confidence", sa.Float(), nullable=True),
        sa.Column("sentiment_model", sa.String(20), nullable=True),
        sa.Column("event_types", postgresql.JSONB(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_news_items"),
        sa.ForeignKeyConstraint(["source_id"], ["news_sources.id"],
                                name="fk_news_items_source_id_news_sources", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["author_id"], ["news_authors.id"],
                                name="fk_news_items_author_id_news_authors", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["dup_of"], ["news_items.id"],
                                name="fk_news_items_dup_of_news_items", ondelete="SET NULL"),
        sa.UniqueConstraint("url", name="uq_news_items_url"),
    )
    op.create_index("ix_news_items_source_id", "news_items", ["source_id"])
    op.create_index("ix_news_items_available_at", "news_items", ["available_at"])
    op.create_table(
        "news_item_links",
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("relevance", sa.Float(), nullable=False),
        sa.Column("method", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("item_id", "security_id", name="pk_news_item_links"),
        sa.ForeignKeyConstraint(["item_id"], ["news_items.id"],
                                name="fk_news_item_links_item_id_news_items", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["security_id"], ["securities.id"],
                                name="fk_news_item_links_security_id_securities",
                                ondelete="CASCADE"),
    )
    op.create_index("ix_news_item_links_security_id", "news_item_links", ["security_id"])


def downgrade() -> None:
    op.drop_table("news_item_links")
    op.drop_table("news_items")
    op.drop_table("news_authors")
    op.drop_table("news_sources")
