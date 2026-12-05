"""milestone_8_campus_activity

Revision ID: 3f9a1b2c4d5e
Revises: 2bb8507b7681
Create Date: 2026-11-16 16:30:00.000000

Adds M8 tables:
  posts, comments, reactions
  announcements
  events
  opportunities
  mentorship_requests
  reports, moderation_actions

Also expands the NotifType enum for M8 notification types.

PostgreSQL enum note
─────────────────────
The `notifications.notif_type` column uses a native PostgreSQL ENUM type
(`notiftype`).  For a PostgreSQL deployment, run the following ALTER statements
BEFORE applying this migration:

    ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'MENTORSHIP_REQUEST';
    ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'MENTORSHIP_ACCEPTED';
    ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'MENTORSHIP_REJECTED';
    ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'NEW_ANNOUNCEMENT';
    ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'NEW_EVENT';
    ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'NEW_OPPORTUNITY';
    ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'POST_COMMENT';
    ALTER TYPE notiftype ADD VALUE IF NOT EXISTS 'POST_REACTION';

SQLite: alter_column is a no-op at the storage level (VARCHAR) — safe.
Downgrade: drops all M8 tables cleanly.  NotifType enum revert requires
manual intervention on PostgreSQL (enum values cannot be removed).
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '3f9a1b2c4d5e'
down_revision = '2bb8507b7681'
branch_labels = None
depends_on = None


def _is_postgresql():
    return op.get_bind().dialect.name == "postgresql"


def upgrade():
    # ── posts ────────────────────────────────────────────────────────────────
    op.create_table('posts',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('unit_id', sa.String(length=36), nullable=False),
        sa.Column('author_id', sa.String(length=36), nullable=True),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('image_url', sa.String(length=500), nullable=True),
        sa.Column('link_url', sa.String(length=500), nullable=True),
        sa.Column('visibility', sa.Enum('PUBLIC_CAMPUS', 'DEPARTMENT', 'TEAM',
                                        name='postvisibility'), nullable=False),
        sa.Column('moderation_status', sa.Enum('VISIBLE', 'HIDDEN', 'REMOVED',
                                               name='moderationstatus'), nullable=False),
        sa.Column('is_edited', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['author_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['unit_id'], ['institutional_units.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('posts', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_posts_unit_id'), ['unit_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_posts_author_id'), ['author_id'], unique=False)

    # ── comments ─────────────────────────────────────────────────────────────
    op.create_table('comments',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('post_id', sa.String(length=36), nullable=False),
        sa.Column('author_id', sa.String(length=36), nullable=True),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('moderation_status', sa.Enum('VISIBLE', 'HIDDEN', 'REMOVED',
                                               name='moderationstatus'), nullable=False),
        sa.Column('is_edited', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['author_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['post_id'], ['posts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('comments', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_comments_post_id'), ['post_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_comments_author_id'), ['author_id'], unique=False)

    # ── reactions ─────────────────────────────────────────────────────────────
    op.create_table('reactions',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('post_id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('emoji', sa.String(length=32), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['post_id'], ['posts.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('post_id', 'user_id', name='uq_post_reaction'),
    )
    with op.batch_alter_table('reactions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_reactions_post_id'), ['post_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_reactions_user_id'), ['user_id'], unique=False)

    # ── announcements ─────────────────────────────────────────────────────────
    op.create_table('announcements',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('unit_id', sa.String(length=36), nullable=False),
        sa.Column('author_id', sa.String(length=36), nullable=True),
        sa.Column('department_id', sa.String(length=36), nullable=True),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('visibility', sa.Enum('UNIT_WIDE', 'DEPARTMENT',
                                        name='announcementvisibility'), nullable=False),
        sa.Column('is_pinned', sa.Boolean(), nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['author_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['department_id'], ['departments.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['unit_id'], ['institutional_units.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('announcements', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_announcements_unit_id'), ['unit_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_announcements_author_id'), ['author_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_announcements_department_id'), ['department_id'], unique=False)

    # ── events ────────────────────────────────────────────────────────────────
    op.create_table('events',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('unit_id', sa.String(length=36), nullable=False),
        sa.Column('organiser_id', sa.String(length=36), nullable=True),
        sa.Column('department_id', sa.String(length=36), nullable=True),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('venue', sa.String(length=300), nullable=True),
        sa.Column('event_date', sa.DateTime(timezone=True), nullable=False),
        sa.Column('registration_deadline', sa.DateTime(timezone=True), nullable=True),
        sa.Column('eligibility', sa.String(length=500), nullable=True),
        sa.Column('registration_link', sa.String(length=500), nullable=True),
        sa.Column('status', sa.Enum('DRAFT', 'PUBLISHED', 'CANCELLED', 'COMPLETED',
                                    name='eventstatus'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['department_id'], ['departments.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['organiser_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['unit_id'], ['institutional_units.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('events', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_events_unit_id'), ['unit_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_events_organiser_id'), ['organiser_id'], unique=False)

    # ── opportunities ─────────────────────────────────────────────────────────
    op.create_table('opportunities',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('unit_id', sa.String(length=36), nullable=False),
        sa.Column('author_id', sa.String(length=36), nullable=True),
        sa.Column('opp_type', sa.Enum('INTERNSHIP', 'PROJECT', 'COMPETITION',
                                      'SCHOLARSHIP', 'JOB', 'OTHER',
                                      name='opportunitytype'), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('eligibility', sa.String(length=500), nullable=True),
        sa.Column('deadline', sa.DateTime(timezone=True), nullable=True),
        sa.Column('link', sa.String(length=500), nullable=True),
        sa.Column('status', sa.Enum('OPEN', 'CLOSED', name='opportunitystatus'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['author_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['unit_id'], ['institutional_units.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('opportunities', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_opportunities_unit_id'), ['unit_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_opportunities_author_id'), ['author_id'], unique=False)

    # ── mentorship_requests ───────────────────────────────────────────────────
    op.create_table('mentorship_requests',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('unit_id', sa.String(length=36), nullable=False),
        sa.Column('student_id', sa.String(length=36), nullable=False),
        sa.Column('faculty_id', sa.String(length=36), nullable=False),
        sa.Column('message', sa.String(length=1000), nullable=True),
        sa.Column('status', sa.Enum('PENDING', 'ACCEPTED', 'REJECTED', 'WITHDRAWN',
                                    name='mentorshipstatus'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['faculty_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['student_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['unit_id'], ['institutional_units.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('mentorship_requests', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_mentorship_requests_unit_id'), ['unit_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_mentorship_requests_student_id'), ['student_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_mentorship_requests_faculty_id'), ['faculty_id'], unique=False)

    # ── reports ───────────────────────────────────────────────────────────────
    op.create_table('reports',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('unit_id', sa.String(length=36), nullable=False),
        sa.Column('reporter_id', sa.String(length=36), nullable=True),
        sa.Column('target_type', sa.Enum('POST', 'COMMENT', 'ANNOUNCEMENT', 'USER',
                                         name='reporttargettype'), nullable=False),
        sa.Column('target_id', sa.String(length=36), nullable=False),
        sa.Column('reason', sa.String(length=100), nullable=False),
        sa.Column('details', sa.String(length=1000), nullable=True),
        sa.Column('status', sa.Enum('PENDING', 'REVIEWED', 'DISMISSED', 'ACTIONED',
                                    name='reportstatus'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['reporter_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['unit_id'], ['institutional_units.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('reports', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_reports_unit_id'), ['unit_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_reports_reporter_id'), ['reporter_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_reports_target_id'), ['target_id'], unique=False)

    # ── moderation_actions ────────────────────────────────────────────────────
    op.create_table('moderation_actions',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('report_id', sa.String(length=36), nullable=False),
        sa.Column('moderator_id', sa.String(length=36), nullable=True),
        sa.Column('action_type', sa.Enum('HIDE_CONTENT', 'REMOVE_CONTENT', 'WARN_USER',
                                         'DISMISS_REPORT', name='moderationactiontype'),
                  nullable=False),
        sa.Column('notes', sa.String(length=1000), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['moderator_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['report_id'], ['reports.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('moderation_actions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_moderation_actions_report_id'), ['report_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_moderation_actions_moderator_id'), ['moderator_id'], unique=False)

    # ── NotifType enum expansion (SQLite only) ────────────────────────────────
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
                type_=sa.Enum(
                    'CONNECTION_REQUEST', 'CONNECTION_ACCEPTED', 'CONNECTION_REJECTED',
                    'NEW_MESSAGE',
                    'TEAM_INVITATION', 'TEAM_INVITATION_ACCEPTED', 'TEAM_INVITATION_REJECTED',
                    'TEAM_JOIN_REQUEST', 'TEAM_JOIN_APPROVED', 'TEAM_JOIN_REJECTED',
                    'TEAM_MEMBER_REMOVED', 'TEAM_MENTOR_ASSIGNED',
                    # M8 additions
                    'MENTORSHIP_REQUEST', 'MENTORSHIP_ACCEPTED', 'MENTORSHIP_REJECTED',
                    'NEW_ANNOUNCEMENT', 'NEW_EVENT', 'NEW_OPPORTUNITY',
                    'POST_COMMENT', 'POST_REACTION',
                    name='notiftype',
                ),
                existing_nullable=False,
            )


def downgrade():
    # ── NotifType: revert (SQLite only; PostgreSQL requires manual steps) ─────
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
                    'MENTORSHIP_REQUEST', 'MENTORSHIP_ACCEPTED', 'MENTORSHIP_REJECTED',
                    'NEW_ANNOUNCEMENT', 'NEW_EVENT', 'NEW_OPPORTUNITY',
                    'POST_COMMENT', 'POST_REACTION',
                    name='notiftype',
                ),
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

    # ── Drop M8 tables ────────────────────────────────────────────────────────
    with op.batch_alter_table('moderation_actions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_moderation_actions_moderator_id'))
        batch_op.drop_index(batch_op.f('ix_moderation_actions_report_id'))
    op.drop_table('moderation_actions')

    with op.batch_alter_table('reports', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_reports_target_id'))
        batch_op.drop_index(batch_op.f('ix_reports_reporter_id'))
        batch_op.drop_index(batch_op.f('ix_reports_unit_id'))
    op.drop_table('reports')

    with op.batch_alter_table('mentorship_requests', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_mentorship_requests_faculty_id'))
        batch_op.drop_index(batch_op.f('ix_mentorship_requests_student_id'))
        batch_op.drop_index(batch_op.f('ix_mentorship_requests_unit_id'))
    op.drop_table('mentorship_requests')

    with op.batch_alter_table('opportunities', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_opportunities_author_id'))
        batch_op.drop_index(batch_op.f('ix_opportunities_unit_id'))
    op.drop_table('opportunities')

    with op.batch_alter_table('events', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_events_organiser_id'))
        batch_op.drop_index(batch_op.f('ix_events_unit_id'))
    op.drop_table('events')

    with op.batch_alter_table('announcements', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_announcements_department_id'))
        batch_op.drop_index(batch_op.f('ix_announcements_author_id'))
        batch_op.drop_index(batch_op.f('ix_announcements_unit_id'))
    op.drop_table('announcements')

    with op.batch_alter_table('reactions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_reactions_user_id'))
        batch_op.drop_index(batch_op.f('ix_reactions_post_id'))
    op.drop_table('reactions')

    with op.batch_alter_table('comments', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_comments_author_id'))
        batch_op.drop_index(batch_op.f('ix_comments_post_id'))
    op.drop_table('comments')

    with op.batch_alter_table('posts', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_posts_author_id'))
        batch_op.drop_index(batch_op.f('ix_posts_unit_id'))
    op.drop_table('posts')
