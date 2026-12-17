"""Add branch metrics, anomalies, and investigations.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "branch_metrics",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "branch_id",
            sa.Integer,
            sa.ForeignKey("branches.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("period_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("metric", sa.Text, nullable=False),
        sa.Column("aspect", sa.Text),
        sa.Column("value", sa.Float, nullable=False),
        sa.Column("volume", sa.Integer, nullable=False),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "branch_id",
            "period_start",
            "metric",
            "aspect",
            name="uq_branch_metrics_period_metric_aspect",
        ),
    )
    op.create_index(
        "ix_branch_metrics_branch_period",
        "branch_metrics",
        ["branch_id", "period_start"],
    )

    op.create_table(
        "anomalies",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "branch_id",
            sa.Integer,
            sa.ForeignKey("branches.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("metric", sa.Text, nullable=False),
        sa.Column("aspect", sa.Text),
        sa.Column("period_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("window_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("current_value", sa.Float, nullable=False),
        sa.Column("baseline_value", sa.Float, nullable=False),
        sa.Column("z_score", sa.Float, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="open"),
        sa.Column(
            "detected_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "status IN ('open', 'investigating', 'resolved', 'dismissed')", name="ck_anomaly_status"
        ),
    )

    op.create_table(
        "investigations",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "branch_id",
            sa.Integer,
            sa.ForeignKey("branches.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "anomaly_id",
            sa.BigInteger,
            sa.ForeignKey("anomalies.id", ondelete="SET NULL"),
        ),
        sa.Column("query", sa.Text, nullable=False),
        sa.Column(
            "steps_json", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("report_md", sa.Text, nullable=False),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def downgrade() -> None:
    op.drop_table("investigations")
    op.drop_table("anomalies")
    op.drop_index("ix_branch_metrics_branch_period", table_name="branch_metrics")
    op.drop_table("branch_metrics")
