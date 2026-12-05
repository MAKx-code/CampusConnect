"""
CampusConnect — migrations/versions/d3e4f5a6b7c8_post_sharing_message_edit.py

Adds:
  - posts.share_of_id     (VARCHAR(36) FK → posts.id, nullable)
  - messages.is_edited    (BOOLEAN NOT NULL DEFAULT FALSE)

Revision ID: d3e4f5a6b7c8
Revises:     c2d3e4f5a6b7
Create Date: 2026-11-25
"""

from alembic import op
import sqlalchemy as sa

revision = 'd3e4f5a6b7c8'
down_revision = 'c2d3e4f5a6b7'
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    post_columns = {column['name'] for column in inspector.get_columns('posts')}
    has_share_fk = any(
        fk['constrained_columns'] == ['share_of_id']
        and fk['referred_table'] == 'posts'
        and fk['referred_columns'] == ['id']
        for fk in inspector.get_foreign_keys('posts')
    )
    # An interrupted SQLite upgrade may have added the column without its FK.
    with op.batch_alter_table('posts') as batch:
        if 'share_of_id' not in post_columns:
            batch.add_column(sa.Column('share_of_id', sa.String(36), nullable=True))
        if not has_share_fk:
            batch.create_foreign_key(
                'fk_posts_share_of_id_posts', 'posts', ['share_of_id'], ['id'],
                ondelete='SET NULL',
            )

    if 'is_edited' not in {col['name'] for col in inspector.get_columns('messages')}:
        op.add_column(
            'messages',
            sa.Column('is_edited', sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade():
    op.drop_column('messages', 'is_edited')
    naming = {'fk': 'fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s'}
    share_fks = [
        fk for fk in sa.inspect(op.get_bind()).get_foreign_keys('posts')
        if fk['constrained_columns'] == ['share_of_id']
    ]
    with op.batch_alter_table('posts', naming_convention=naming) as batch:
        for fk in share_fks:
            batch.drop_constraint(fk['name'] or 'fk_posts_share_of_id_posts', type_='foreignkey')
        batch.drop_column('share_of_id')
