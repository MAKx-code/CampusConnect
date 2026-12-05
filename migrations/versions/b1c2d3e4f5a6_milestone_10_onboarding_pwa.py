"""
CampusConnect — migrations/versions/b1c2d3e4f5a6_milestone_10_onboarding_pwa.py

Milestone 10: Onboarding & PWA

Adds the tutorial_progress table which tracks per-user, per-role wizard state.

PostgreSQL note: the WizardRole enum type is created by this migration.
If adding new values to WizardRole in a future migration, run:
    ALTER TYPE wizardrole ADD VALUE 'NEW_VALUE';
before altering the column.

Revision ID: b1c2d3e4f5a6
Revises:     a9b2c3d4e5f6
Create Date: 2026-11-16
"""

from alembic import op
import sqlalchemy as sa

revision = 'b1c2d3e4f5a6'
down_revision = 'a9b2c3d4e5f6'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'tutorial_progress',
        sa.Column('id',              sa.String(36), nullable=False),
        sa.Column('user_id',         sa.String(36), nullable=False),
        sa.Column('role_name',
                  sa.Enum(
                      'STUDENT', 'FACULTY', 'HOD', 'PRINCIPAL', 'PLATFORM_ADMIN',
                      name='wizardrole',
                  ),
                  nullable=False),
        sa.Column('wizard_complete', sa.Boolean(),  nullable=False, server_default=sa.false()),
        sa.Column('steps_seen',      sa.Text(),     nullable=False, server_default=''),
        sa.Column('completed_at',    sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at',      sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at',      sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'role_name', name='uq_tutorial_progress_user_role'),
    )
    op.create_index(
        'ix_tutorial_progress_user_id',
        'tutorial_progress',
        ['user_id'],
    )


def downgrade():
    op.drop_index('ix_tutorial_progress_user_id', table_name='tutorial_progress')
    op.drop_table('tutorial_progress')
    # Drop the PostgreSQL enum type (no-op on SQLite)
    bind = op.get_bind()
    if bind.dialect.name == 'postgresql':
        op.execute('DROP TYPE IF EXISTS wizardrole')
