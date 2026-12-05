"""
CampusConnect — migrations/versions/c2d3e4f5a6b7_team_deadline_banner_announcement_expiry.py

Adds:
  - teams.recruitment_deadline  (DATETIME, nullable)
  - teams.banner_url            (VARCHAR(500), nullable)
  - announcements.expires_at    (DATETIME, nullable)

Revision ID: c2d3e4f5a6b7
Revises:     b1c2d3e4f5a6
Create Date: 2026-11-25
"""

from alembic import op
import sqlalchemy as sa

revision = 'c2d3e4f5a6b7'
down_revision = 'b1c2d3e4f5a6'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('teams') as batch_op:
        batch_op.add_column(
            sa.Column('recruitment_deadline', sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.add_column(
            sa.Column('banner_url', sa.String(500), nullable=True)
        )

    with op.batch_alter_table('announcements') as batch_op:
        batch_op.add_column(
            sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True)
        )


def downgrade():
    with op.batch_alter_table('announcements') as batch_op:
        batch_op.drop_column('expires_at')

    with op.batch_alter_table('teams') as batch_op:
        batch_op.drop_column('banner_url')
        batch_op.drop_column('recruitment_deadline')
