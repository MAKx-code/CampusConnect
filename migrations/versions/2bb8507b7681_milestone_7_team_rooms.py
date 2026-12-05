"""milestone_7_team_rooms

Revision ID: 2bb8507b7681
Revises: 0a093fb62737
Create Date: 2026-11-14 12:07:02.572845

PostgreSQL enum note
─────────────────────
The `notifications.notif_type` column is backed by a native PostgreSQL ENUM type
(`notiftype`).  PostgreSQL does not allow ALTER TYPE ... to remove values, and
Alembic's alter_column() cannot add enum values to an existing PG type.

For a PostgreSQL deployment the upgrade step for `notif_type` must be replaced
with a manual `ALTER TYPE notiftype ADD VALUE '...'` for each of the eight new
values before running the alter_column statement.  This is documented here as a
known limitation; the application uses SQLite for all current development and
testing, where the column is stored as VARCHAR and this migration works without
modification.

SQLite compatibility: Alembic uses batch mode (render_as_batch=True in env.py).
SQLite does not natively enforce ENUM constraints; the VARCHAR→Enum alter_column
is a no-op at the storage level and succeeds without data loss.

Downgrade safety: downgrade reverts the alter_column back to VARCHAR(length=19).
On PostgreSQL this will also fail silently because enum values cannot be removed.
Document this clearly: a PostgreSQL downgrade of the notif_type column requires
manual intervention and is NOT automatically safe.  The five new tables are
dropped cleanly in both databases.
"""
from alembic import op
import sqlalchemy as sa
import os


# revision identifiers, used by Alembic.
revision = '2bb8507b7681'
down_revision = '0a093fb62737'
branch_labels = None
depends_on = None


def _is_postgresql():
    """Return True if the target database is PostgreSQL."""
    return op.get_bind().dialect.name == "postgresql"


def upgrade():
    # ── New Team Room tables (all databases) ────────────────────────────────
    op.create_table('teams',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('unit_id', sa.String(length=36), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('category', sa.Enum('HACKATHON', 'ACADEMIC', 'COMPETITION', 'SPORTS', 'CULTURAL', 'CREATIVE', 'OTHER', name='teamcategory'), nullable=False),
    sa.Column('skills_required', sa.String(length=500), nullable=True),
    sa.Column('max_members', sa.Integer(), nullable=False),
    sa.Column('recruitment_status', sa.Enum('OPEN', 'CLOSED', name='recruitmentstatus'), nullable=False),
    sa.Column('created_by', sa.String(length=36), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['unit_id'], ['institutional_units.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('teams', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_teams_unit_id'), ['unit_id'], unique=False)

    op.create_table('team_invitations',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('team_id', sa.String(length=36), nullable=False),
    sa.Column('inviter_id', sa.String(length=36), nullable=True),
    sa.Column('invitee_id', sa.String(length=36), nullable=False),
    sa.Column('status', sa.Enum('PENDING', 'ACCEPTED', 'REJECTED', 'EXPIRED', name='invitationstatus'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('responded_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['invitee_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['inviter_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('team_id', 'invitee_id', name='uq_team_invitation')
    )
    with op.batch_alter_table('team_invitations', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_team_invitations_invitee_id'), ['invitee_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_team_invitations_team_id'), ['team_id'], unique=False)

    op.create_table('team_join_requests',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('team_id', sa.String(length=36), nullable=False),
    sa.Column('requester_id', sa.String(length=36), nullable=False),
    sa.Column('message', sa.String(length=500), nullable=True),
    sa.Column('status', sa.Enum('PENDING', 'APPROVED', 'REJECTED', name='joinrequeststatus'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('responded_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['requester_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('team_id', 'requester_id', name='uq_team_join_request')
    )
    with op.batch_alter_table('team_join_requests', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_team_join_requests_requester_id'), ['requester_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_team_join_requests_team_id'), ['team_id'], unique=False)

    op.create_table('team_members',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('team_id', sa.String(length=36), nullable=False),
    sa.Column('user_id', sa.String(length=36), nullable=False),
    sa.Column('role', sa.Enum('LEADER', 'MEMBER', name='teammemberrole'), nullable=False),
    sa.Column('joined_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('team_id', 'user_id', name='uq_team_member')
    )
    with op.batch_alter_table('team_members', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_team_members_team_id'), ['team_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_team_members_user_id'), ['user_id'], unique=False)

    op.create_table('team_mentor_relationships',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('team_id', sa.String(length=36), nullable=False),
    sa.Column('faculty_id', sa.String(length=36), nullable=False),
    sa.Column('mentor_role', sa.Enum('MENTOR', 'SUPERVISOR', name='mentorrole'), nullable=False),
    sa.Column('assigned_by', sa.String(length=36), nullable=True),
    sa.Column('assigned_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['assigned_by'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['faculty_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('team_id', 'faculty_id', name='uq_team_mentor')
    )
    with op.batch_alter_table('team_mentor_relationships', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_team_mentor_relationships_faculty_id'), ['faculty_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_team_mentor_relationships_team_id'), ['team_id'], unique=False)

    # ── notif_type enum expansion ────────────────────────────────────────────
    # SQLite: batch alter_column is a no-op at storage level (VARCHAR) — safe.
    # PostgreSQL: ALTER TYPE ... ADD VALUE is required BEFORE this statement.
    #   Run manually for each new value:
    #     ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'TEAM_INVITATION';
    #     ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'TEAM_INVITATION_ACCEPTED';
    #     ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'TEAM_INVITATION_REJECTED';
    #     ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'TEAM_JOIN_REQUEST';
    #     ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'TEAM_JOIN_APPROVED';
    #     ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'TEAM_JOIN_REJECTED';
    #     ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'TEAM_MEMBER_REMOVED';
    #     ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'TEAM_MENTOR_ASSIGNED';
    if not _is_postgresql():
        with op.batch_alter_table('notifications', schema=None) as batch_op:
            batch_op.alter_column(
                'notif_type',
                existing_type=sa.VARCHAR(length=19),
                type_=sa.Enum(
                    'CONNECTION_REQUEST', 'CONNECTION_ACCEPTED', 'CONNECTION_REJECTED',
                    'NEW_MESSAGE',
                    'TEAM_INVITATION', 'TEAM_INVITATION_ACCEPTED', 'TEAM_INVITATION_REJECTED',
                    'TEAM_JOIN_REQUEST', 'TEAM_JOIN_APPROVED', 'TEAM_JOIN_REJECTED',
                    'TEAM_MEMBER_REMOVED', 'TEAM_MENTOR_ASSIGNED',
                    name='notiftype',
                ),
                existing_nullable=False,
            )
    # On PostgreSQL: skip alter_column; enum values must be added manually (see docstring).


def downgrade():
    # ── notif_type: revert to VARCHAR (SQLite only; PostgreSQL requires manual steps) ──
    # WARNING: PostgreSQL does not support removing enum values.  On PostgreSQL,
    # downgrading this migration requires manual intervention and is NOT automatically
    # safe.  The enum values added in upgrade() cannot be removed via ALTER TYPE.
    # For SQLite this is a safe no-op at the storage level.
    if not _is_postgresql():
        with op.batch_alter_table('notifications', schema=None) as batch_op:
            batch_op.alter_column(
                'notif_type',
                existing_type=sa.Enum(
                    'CONNECTION_REQUEST', 'CONNECTION_ACCEPTED', 'CONNECTION_REJECTED',
                    'NEW_MESSAGE',
                    'TEAM_INVITATION', 'TEAM_INVITATION_ACCEPTED', 'TEAM_INVITATION_REJECTED',
                    'TEAM_JOIN_REQUEST', 'TEAM_JOIN_APPROVED', 'TEAM_JOIN_REJECTED',
                    'TEAM_MEMBER_REMOVED', 'TEAM_MENTOR_ASSIGNED',
                    name='notiftype',
                ),
                type_=sa.VARCHAR(length=19),
                existing_nullable=False,
            )

    with op.batch_alter_table('team_mentor_relationships', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_team_mentor_relationships_team_id'))
        batch_op.drop_index(batch_op.f('ix_team_mentor_relationships_faculty_id'))

    op.drop_table('team_mentor_relationships')
    with op.batch_alter_table('team_members', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_team_members_user_id'))
        batch_op.drop_index(batch_op.f('ix_team_members_team_id'))

    op.drop_table('team_members')
    with op.batch_alter_table('team_join_requests', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_team_join_requests_team_id'))
        batch_op.drop_index(batch_op.f('ix_team_join_requests_requester_id'))

    op.drop_table('team_join_requests')
    with op.batch_alter_table('team_invitations', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_team_invitations_team_id'))
        batch_op.drop_index(batch_op.f('ix_team_invitations_invitee_id'))

    op.drop_table('team_invitations')
    with op.batch_alter_table('teams', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_teams_unit_id'))

    op.drop_table('teams')
    # ### end Alembic commands ###
