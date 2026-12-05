"""
CampusConnect — migrations/versions/a7b8c9d0e1f2_team_soft_delete.py

Adds:
  - teams.is_deleted  (BOOLEAN NOT NULL DEFAULT FALSE)
    Soft-deletion flag for Team Rooms.  When True the team is hidden from
    all discovery and listing queries but its row and child rows are retained
    for notification display and audit history.

Revision ID: a7b8c9d0e1f2
Revises:     f5a6b7c8d9e0
Create Date: 2026-12-02
"""

from alembic import op
import sqlalchemy as sa

revision = 'a7b8c9d0e1f2'
down_revision = 'f5a6b7c8d9e0'
branch_labels = None
depends_on = None


def upgrade():
    # Step 1 — add column as nullable so existing rows don't violate the constraint
    with op.batch_alter_table('teams') as batch_op:
        batch_op.add_column(
            sa.Column('is_deleted', sa.Boolean(), nullable=True)
        )

    # Step 2 — backfill: every existing team is not deleted
    op.execute("UPDATE teams SET is_deleted = 0 WHERE is_deleted IS NULL")

    # Step 3 — tighten to NOT NULL
    with op.batch_alter_table('teams') as batch_op:
        batch_op.alter_column(
            'is_deleted',
            existing_type=sa.Boolean(),
            nullable=False,
        )


def downgrade():
    with op.batch_alter_table('teams') as batch_op:
        batch_op.drop_column('is_deleted')
