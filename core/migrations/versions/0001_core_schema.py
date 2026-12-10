"""core schema: brands, branches, sources, branch_sources, reviews

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "brands",
        sa.Column("id", sa.Integer, sa.Identity(), primary_key=True),
        sa.Column("name", sa.Text, nullable=False, unique=True),
        sa.Column("is_competitor", sa.Boolean, nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "branches",
        sa.Column("id", sa.Integer, sa.Identity(), primary_key=True),
        sa.Column("brand_id", sa.Integer, sa.ForeignKey("brands.id"), nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("city", sa.Text, nullable=False),
        sa.Column("lat", sa.Float),
        sa.Column("lng", sa.Float),
        sa.UniqueConstraint("brand_id", "name"),
    )
    # kind is free text, not an enum: a new source is a new row, not a migration.
    op.create_table(
        "sources",
        sa.Column("id", sa.Integer, sa.Identity(), primary_key=True),
        sa.Column("kind", sa.Text, nullable=False, unique=True),
    )
    op.create_table(
        "branch_sources",
        sa.Column(
            "branch_id",
            sa.Integer,
            sa.ForeignKey("branches.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("source_id", sa.Integer, sa.ForeignKey("sources.id"), primary_key=True),
        sa.Column("external_ref", sa.Text, nullable=False),
    )
    op.create_table(
        "reviews",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("branch_id", sa.Integer, sa.ForeignKey("branches.id"), nullable=False),
        sa.Column("source_id", sa.Integer, sa.ForeignKey("sources.id"), nullable=False),
        sa.Column("external_id", sa.Text, nullable=False),
        sa.Column("author_hash", sa.Text),
        # Normalized to 1-5; NULL for sources without a rating.
        sa.Column("rating", sa.SmallInteger),
        sa.Column("rating_raw", sa.Text),
        sa.Column("rating_scale", sa.Text),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("lang_detected", sa.Text),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("content_hash", sa.Text, nullable=False, unique=True),
        sa.Column(
            "raw_payload",
            postgresql.JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("is_synthetic", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name="ck_reviews_rating_range"),
        sa.UniqueConstraint("source_id", "external_id"),
    )
    op.create_index("ix_reviews_branch_created", "reviews", ["branch_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_reviews_branch_created", table_name="reviews")
    op.drop_table("reviews")
    op.drop_table("branch_sources")
    op.drop_table("sources")
    op.drop_table("branches")
    op.drop_table("brands")
