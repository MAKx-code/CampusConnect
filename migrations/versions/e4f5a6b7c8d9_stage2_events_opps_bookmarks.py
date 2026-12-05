"""
CampusConnect — Stage 2 migration

Adds:
  - posts.category           (VARCHAR/Enum PostCategory, default GENERAL)
  - posts.visibility         adds CONNECTIONS value (enum evolution)
  - events.is_online         (BOOLEAN NOT NULL DEFAULT FALSE)
  - events.online_link       (VARCHAR(500) nullable)
  - events.registration_mode (VARCHAR/Enum RegistrationMode, default DIRECT)
  - events.capacity          (INTEGER nullable)
  - event_registrations      (new table)
  - opportunity_applications (new table)
  - post_bookmarks           (new table)

Revision ID: e4f5a6b7c8d9
Revises:     d3e4f5a6b7c8
Create Date: 2026-11-28
"""

from alembic import op
import sqlalchemy as sa

revision = 'e4f5a6b7c8d9'
down_revision = 'd3e4f5a6b7c8'
branch_labels = None
depends_on = None


def upgrade():
    # ── posts: add category column ────────────────────────────────────────────
    with op.batch_alter_table("posts") as batch_op:
        batch_op.add_column(
            sa.Column("category", sa.String(50), nullable=False,
                      server_default="GENERAL")
        )

    # ── events: new columns ───────────────────────────────────────────────────
    with op.batch_alter_table("events") as batch_op:
        batch_op.add_column(
            sa.Column("is_online", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(
            sa.Column("online_link", sa.String(500), nullable=True)
        )
        batch_op.add_column(
            sa.Column("registration_mode", sa.String(50), nullable=False,
                      server_default="DIRECT")
        )
        batch_op.add_column(
            sa.Column("capacity", sa.Integer(), nullable=True)
        )

    # ── event_registrations ───────────────────────────────────────────────────
    op.create_table(
        "event_registrations",
        sa.Column("id",            sa.String(36), primary_key=True),
        sa.Column("event_id",      sa.String(36),
                  sa.ForeignKey("events.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("registrant_id", sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("status",        sa.String(50), nullable=False,
                  server_default="REGISTERED"),
        sa.Column("created_at",    sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at",    sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("event_id", "registrant_id", name="uq_event_registrant"),
    )

    # ── opportunity_applications ──────────────────────────────────────────────
    op.create_table(
        "opportunity_applications",
        sa.Column("id",             sa.String(36), primary_key=True),
        sa.Column("opportunity_id", sa.String(36),
                  sa.ForeignKey("opportunities.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("applicant_id",   sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("cover_note",     sa.String(2000), nullable=True),
        sa.Column("status",         sa.String(50), nullable=False,
                  server_default="SUBMITTED"),
        sa.Column("created_at",     sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at",     sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("opportunity_id", "applicant_id", name="uq_opp_applicant"),
    )

    # ── post_bookmarks ────────────────────────────────────────────────────────
    op.create_table(
        "post_bookmarks",
        sa.Column("id",         sa.String(36), primary_key=True),
        sa.Column("post_id",    sa.String(36),
                  sa.ForeignKey("posts.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("user_id",    sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("post_id", "user_id", name="uq_bookmark_post_user"),
    )


def downgrade():
    op.drop_table("post_bookmarks")
    op.drop_table("opportunity_applications")
    op.drop_table("event_registrations")

    with op.batch_alter_table("events") as batch_op:
        batch_op.drop_column("capacity")
        batch_op.drop_column("registration_mode")
        batch_op.drop_column("online_link")
        batch_op.drop_column("is_online")

    with op.batch_alter_table("posts") as batch_op:
        batch_op.drop_column("category")
