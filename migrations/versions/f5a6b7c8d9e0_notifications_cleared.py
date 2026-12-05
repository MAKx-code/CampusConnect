"""
CampusConnect — Stage 4 migration

Adds:
  - notifications.is_cleared  (BOOLEAN NOT NULL DEFAULT FALSE)
    Clearing hides a notification from the user's inbox without deleting the record.

Revision ID: f5a6b7c8d9e0
Revises:     e4f5a6b7c8d9
Create Date: 2026-11-28
"""

from alembic import op
import sqlalchemy as sa

revision = 'f5a6b7c8d9e0'
down_revision = 'e4f5a6b7c8d9'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("notifications") as batch_op:
        batch_op.add_column(
            sa.Column("is_cleared", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade():
    with op.batch_alter_table("notifications") as batch_op:
        batch_op.drop_column("is_cleared")
