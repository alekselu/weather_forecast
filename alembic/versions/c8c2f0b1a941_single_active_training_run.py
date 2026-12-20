"""Enforce a single active training run across scopes.

Revision ID: c8c2f0b1a941
Revises: b7c1e4a90f21
"""

from alembic import op
import sqlalchemy as sa

revision = "c8c2f0b1a941"
down_revision = "b7c1e4a90f21"
branch_labels = None
depends_on = None


def upgrade() -> None:
    active = sa.text("status IN ('pending','running','aggregating')")
    op.create_index(
        "uq_training_runs_single_active",
        "training_runs",
        [sa.text("(1)")],
        unique=True,
        postgresql_where=active,
        sqlite_where=active,
    )


def downgrade() -> None:
    op.drop_index("uq_training_runs_single_active", table_name="training_runs")
