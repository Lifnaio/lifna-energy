"""Durable household-scoped integration records and leased jobs."""
from alembic import op
import sqlalchemy as sa

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('provider_records', sa.Column('household_id', sa.Integer(), primary_key=True), sa.Column('kind', sa.String(32), primary_key=True), sa.Column('key', sa.String(500), primary_key=True), sa.Column('value', sa.Text(), nullable=False))
    op.create_table('provider_jobs', sa.Column('household_id', sa.Integer(), primary_key=True), sa.Column('kind', sa.String(32), primary_key=True), sa.Column('due', sa.Integer(), nullable=False), sa.Column('lease_until', sa.Integer(), nullable=False), sa.Column('owner', sa.String(64), nullable=False), sa.Column('failures', sa.Integer(), nullable=False))

def downgrade():
    op.drop_table('provider_jobs')
    op.drop_table('provider_records')
