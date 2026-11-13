"""link alerts to incidents

Alerts now point directly at the incident they were grouped into; the alert_groups
indirection is removed. Incidents track the services involved and alert counts.

Operations are ordered by dependency (autogenerate dropped alert_groups before the
foreign key that referenced it).

Revision ID: 66aa4f90fc48
Revises: b477f39bef51
Create Date: 2026-11-13 15:10:08.224567

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '66aa4f90fc48'
down_revision: Union[str, Sequence[str], None] = 'b477f39bef51'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. alerts: drop the old reference to alert_groups
    op.drop_constraint('alerts_group_id_fkey', 'alerts', type_='foreignkey')
    op.drop_index('ix_alerts_group_id', table_name='alerts')
    op.drop_column('alerts', 'group_id')
    # 2. now nothing depends on alert_groups
    op.drop_index('ix_alert_groups_incident_id', table_name='alert_groups')
    op.drop_index('ix_alert_groups_key', table_name='alert_groups')
    op.drop_table('alert_groups')
    # 3. alerts -> incidents
    op.add_column('alerts', sa.Column('incident_id', sa.UUID(), nullable=True))
    op.create_index('ix_alerts_incident_id', 'alerts', ['incident_id'], unique=False)
    op.create_foreign_key(
        'alerts_incident_id_fkey', 'alerts', 'incidents', ['incident_id'], ['id'],
        ondelete='SET NULL',
    )
    # 4. incident bookkeeping
    op.add_column('incidents', sa.Column(
        'services', postgresql.JSONB(astext_type=sa.Text()),
        server_default=sa.text("'[]'::jsonb"), nullable=False,
    ))
    op.add_column('incidents', sa.Column('alert_count', sa.Integer(), server_default='0', nullable=False))
    op.add_column('incidents', sa.Column('last_alert_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('incidents', 'last_alert_at')
    op.drop_column('incidents', 'alert_count')
    op.drop_column('incidents', 'services')

    op.drop_constraint('alerts_incident_id_fkey', 'alerts', type_='foreignkey')
    op.drop_index('ix_alerts_incident_id', table_name='alerts')
    op.drop_column('alerts', 'incident_id')

    op.create_table(
        'alert_groups',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('key', sa.VARCHAR(length=256), nullable=False),
        sa.Column('first_seen', postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('last_seen', postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('count', sa.INTEGER(), nullable=False),
        sa.Column('incident_id', sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(['incident_id'], ['incidents.id'], name='alert_groups_incident_id_fkey', ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name='alert_groups_pkey'),
    )
    op.create_index('ix_alert_groups_key', 'alert_groups', ['key'], unique=False)
    op.create_index('ix_alert_groups_incident_id', 'alert_groups', ['incident_id'], unique=False)
    op.add_column('alerts', sa.Column('group_id', sa.UUID(), nullable=True))
    op.create_index('ix_alerts_group_id', 'alerts', ['group_id'], unique=False)
    op.create_foreign_key(
        'alerts_group_id_fkey', 'alerts', 'alert_groups', ['group_id'], ['id'], ondelete='SET NULL'
    )
