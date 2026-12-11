"""Add versioned sentiment analysis results.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "review_analysis",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "review_id",
            sa.BigInteger,
            sa.ForeignKey("reviews.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("analyzer", sa.Text, nullable=False),
        sa.Column("model", sa.Text, nullable=False),
        sa.Column("version", sa.Text, nullable=False),
        sa.Column("review_hash", sa.Text, nullable=False),
        sa.Column("overall_sentiment", sa.Text),
        sa.Column("dialect", sa.Text),
        sa.Column("is_sarcastic", sa.Boolean),
        sa.Column("summary_ar", sa.Text),
        sa.Column("aspects_supported", sa.Boolean, nullable=False),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "review_id", "analyzer", "model", "version", name="uq_review_analysis_version"
        ),
    )
    op.create_table(
        "review_aspects",
        sa.Column(
            "analysis_id",
            sa.BigInteger,
            sa.ForeignKey("review_analysis.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("aspect", sa.Text, primary_key=True),
        sa.Column("polarity", sa.Text, nullable=False),
        sa.Column("intensity", sa.SmallInteger),
        sa.Column("evidence_span", sa.Text, nullable=False),
        sa.CheckConstraint("intensity BETWEEN 1 AND 3", name="ck_review_aspect_intensity"),
    )


def downgrade() -> None:
    op.drop_table("review_aspects")
    op.drop_table("review_analysis")
