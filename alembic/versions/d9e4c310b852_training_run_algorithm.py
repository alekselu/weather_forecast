"""Persist algorithm and tuning options for reproducible task retries.

Revision ID: d9e4c310b852
Revises: c8c2f0b1a941
"""

from alembic import op
import sqlalchemy as sa

revision = "d9e4c310b852"
down_revision = "c8c2f0b1a941"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "training_runs",
        sa.Column(
            "model_type", sa.String(16), nullable=False, server_default="sarimax"
        ),
    )
    op.add_column(
        "training_runs",
        sa.Column("tuning_trials", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("training_runs", "tuning_trials")
    op.drop_column("training_runs", "model_type")
