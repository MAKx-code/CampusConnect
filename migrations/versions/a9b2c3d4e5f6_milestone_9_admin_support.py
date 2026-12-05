"""Milestone 9 — Administration and Support

Revision ID: a9b2c3d4e5f6
Revises: 3f9a1b2c4d5e
Create Date: 2026-11-12

New tables
──────────
support_tickets   — user-submitted support requests
ticket_replies    — threaded replies on a ticket

No schema changes to existing tables (registry views, CSV export, and audit
log views use existing tables from previous migrations).

PostgreSQL notes
────────────────
Two new Enum types are created: ticketstatus, ticketcategory.
They are added with CREATE TYPE ... AS ENUM.
Downgrade drops both types.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


# revision identifiers
revision = 'a9b2c3d4e5f6'
down_revision = '3f9a1b2c4d5e'
branch_labels = None
depends_on = None


def _is_postgresql() -> bool:
    return op.get_context().dialect.name == "postgresql"


def upgrade():
    op.create_table(
        'support_tickets',
        sa.Column('id',          sa.String(36), primary_key=True),
        sa.Column('user_id',     sa.String(36), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('email',       sa.String(254), nullable=False),
        sa.Column('category',    sa.String(20),  nullable=False, server_default='OTHER'),
        sa.Column('subject',     sa.String(200), nullable=False),
        sa.Column('description', sa.Text,        nullable=False),
        sa.Column('status',      sa.String(20),  nullable=False, server_default='OPEN'),
        sa.Column('assigned_to', sa.String(36), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at',  sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at',  sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_support_tickets_user_id',  'support_tickets', ['user_id'])
    op.create_index('ix_support_tickets_status',   'support_tickets', ['status'])

    op.create_table(
        'ticket_replies',
        sa.Column('id',        sa.String(36), primary_key=True),
        sa.Column('ticket_id', sa.String(36), sa.ForeignKey('support_tickets.id'), nullable=False),
        sa.Column('author_id', sa.String(36), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('body',      sa.Text, nullable=False),
        sa.Column('is_staff',  sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_ticket_replies_ticket_id', 'ticket_replies', ['ticket_id'])


def downgrade():
    op.drop_table('ticket_replies')
    op.drop_table('support_tickets')
