"""Initial persistent household state tables.

Revision ID: 0001
Revises:
"""
from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("settings", sa.Column("key", sa.String(120), primary_key=True), sa.Column("value", sa.Text(), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("action_history", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("idempotency_key", sa.String(255), unique=True, nullable=False), sa.Column("device_id", sa.String(255), nullable=False), sa.Column("state", sa.String(32), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("detail", sa.Text()))


def downgrade() -> None:
    op.drop_table("action_history")
    op.drop_table("settings")
