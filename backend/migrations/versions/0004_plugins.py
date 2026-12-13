"""Plugin installs, encrypted credentials, scoped state, leased jobs and readings."""
from alembic import op
import sqlalchemy as sa

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'plugin_installs',
        sa.Column('household_id', sa.Integer(), primary_key=True),
        sa.Column('plugin_id', sa.String(120), primary_key=True),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('config', sa.Text(), nullable=False),
        sa.Column('plugin_version', sa.String(40), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'plugin_credentials',
        sa.Column('household_id', sa.Integer(), primary_key=True),
        sa.Column('plugin_id', sa.String(120), primary_key=True),
        sa.Column('field', sa.String(80), primary_key=True),
        sa.Column('ciphertext', sa.Text(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'plugin_state',
        sa.Column('household_id', sa.Integer(), primary_key=True),
        sa.Column('plugin_id', sa.String(120), primary_key=True),
        sa.Column('key', sa.String(200), primary_key=True),
        sa.Column('value', sa.Text(), nullable=False),
    )
    op.create_table(
        'plugin_jobs',
        sa.Column('household_id', sa.Integer(), primary_key=True),
        sa.Column('plugin_id', sa.String(120), primary_key=True),
        sa.Column('job', sa.String(64), primary_key=True),
        sa.Column('due', sa.Integer(), nullable=False),
        sa.Column('lease_until', sa.Integer(), nullable=False),
        sa.Column('owner', sa.String(64), nullable=False),
        sa.Column('failures', sa.Integer(), nullable=False),
        sa.Column('last_success', sa.Integer(), nullable=False),
        sa.Column('last_error', sa.Text()),
    )
    op.create_table(
        'readings',
        sa.Column('household_id', sa.Integer(), primary_key=True),
        sa.Column('plugin_id', sa.String(120), primary_key=True),
        sa.Column('device_id', sa.String(200), primary_key=True),
        sa.Column('metric', sa.String(120), primary_key=True),
        sa.Column('observed_at', sa.DateTime(timezone=True), primary_key=True),
        sa.Column('value', sa.Float()),
        sa.Column('text_value', sa.Text()),
        sa.Column('quality', sa.String(16), nullable=False),
    )
    op.create_index('ix_readings_household_metric_time', 'readings', ['household_id', 'metric', 'observed_at'])


def downgrade():
    op.drop_index('ix_readings_household_metric_time', table_name='readings')
    op.drop_table('readings')
    op.drop_table('plugin_jobs')
    op.drop_table('plugin_state')
    op.drop_table('plugin_credentials')
    op.drop_table('plugin_installs')
