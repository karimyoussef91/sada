"""Track current anomaly qualification independently of workflow status.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "anomalies",
        sa.Column(
            "qualification_state",
            sa.Text,
            nullable=False,
            server_default="active",
        ),
    )
    op.add_column(
        "anomalies",
        sa.Column(
            "evaluated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_check_constraint(
        "ck_anomaly_qualification_state",
        "anomalies",
        "qualification_state IN ('active', 'cleared', 'insufficient_data')",
    )
    op.create_index(
        "uq_anomaly_branch_metric_aspect_period",
        "anomalies",
        ["branch_id", "metric", sa.text("COALESCE(aspect, '')"), "period_start"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_anomaly_branch_metric_aspect_period", table_name="anomalies")
    op.drop_constraint("ck_anomaly_qualification_state", "anomalies", type_="check")
    op.drop_column("anomalies", "evaluated_at")
    op.drop_column("anomalies", "qualification_state")
