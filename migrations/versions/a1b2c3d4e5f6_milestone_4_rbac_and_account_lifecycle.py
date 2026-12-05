"""milestone_4_rbac_and_account_lifecycle

Revision ID: a1b2c3d4e5f6
Revises: 5d63a1e080e8
Create Date: 2026-11-08 20:30:00.000000

Adds:
  - account_deletion_requests table
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a1b2c3d4e5f6'
down_revision = '5d63a1e080e8'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'account_deletion_requests',
        sa.Column('id',           sa.String(36),  nullable=False),
        sa.Column('user_id',      sa.String(36),  nullable=False),
        sa.Column('status',       sa.Enum(
            'PENDING', 'CANCELLED', 'EXECUTED',
            name='deletionrequeststatus',
        ), nullable=False),
        sa.Column('requested_at',  sa.DateTime(timezone=True), nullable=False),
        sa.Column('cancel_before', sa.DateTime(timezone=True), nullable=False),
        sa.Column('cancelled_at',  sa.DateTime(timezone=True), nullable=True),
        sa.Column('executed_at',   sa.DateTime(timezone=True), nullable=True),
        sa.Column('initiated_by',  sa.String(20),  nullable=False),
        sa.Column('reason',        sa.Text,         nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_account_deletion_requests_user_id'),
        'account_deletion_requests', ['user_id'], unique=False,
    )

    # Add role and department_id columns to principal_invitations
    with op.batch_alter_table('principal_invitations') as batch_op:
        batch_op.add_column(sa.Column('role', sa.String(30), nullable=False, server_default='PRINCIPAL'))
        batch_op.add_column(sa.Column('department_id', sa.String(36), nullable=True))
        batch_op.create_foreign_key(
            'fk_pinvite_department', 'departments', ['department_id'], ['id']
        )


def downgrade():
    with op.batch_alter_table('principal_invitations') as batch_op:
        batch_op.drop_constraint('fk_pinvite_department', type_='foreignkey')
        batch_op.drop_column('department_id')
        batch_op.drop_column('role')

    op.drop_index(
        op.f('ix_account_deletion_requests_user_id'),
        table_name='account_deletion_requests',
    )
    op.drop_table('account_deletion_requests')
