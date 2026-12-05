"""
CampusConnect — app/models/social.py

Milestone 6: Connections, Blocks, Conversations, Messages, Notifications.

Connection canonical ordering:
  user_a_id < user_b_id  (lexicographic on UUID strings)
  This invariant is enforced in ConnectionService.canonical_pair().
  UniqueConstraint('user_a_id','user_b_id') prevents duplicates.

Block:
  blocker_id blocks blocked_id.  Asymmetric.
  A block in either direction prevents messaging and connection requests.

Conversation:
  unit_id-scoped.  Every participant must have an active appointment in that unit.
  student↔student: requires an ACCEPTED connection.
  faculty↔faculty: both hold an active role in the same unit.
  student↔faculty: DEFERRED to Milestone 8 (mentorship_requests).

Message:
  Soft-deleted: body is replaced with '' and is_deleted=True.
  Original sender_id is retained for audit.

Notification:
  Generic in-app notification.  No push-delivery in M6.
  Grouped by notif_type for UI display.
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone
from uuid import uuid4

from ..extensions import db


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid4())


# ── Enums ─────────────────────────────────────────────────────────────────────

class ConnectionStatus(str, enum.Enum):
    PENDING  = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    REMOVED  = "REMOVED"   # connection was removed after being accepted


class NotifType(str, enum.Enum):
    CONNECTION_REQUEST     = "CONNECTION_REQUEST"
    CONNECTION_ACCEPTED    = "CONNECTION_ACCEPTED"
    CONNECTION_REJECTED    = "CONNECTION_REJECTED"
    NEW_MESSAGE            = "NEW_MESSAGE"
    # Milestone 7 — Team Room notifications
    TEAM_INVITATION        = "TEAM_INVITATION"
    TEAM_INVITATION_ACCEPTED = "TEAM_INVITATION_ACCEPTED"
    TEAM_INVITATION_REJECTED = "TEAM_INVITATION_REJECTED"
    TEAM_JOIN_REQUEST      = "TEAM_JOIN_REQUEST"
    TEAM_JOIN_APPROVED     = "TEAM_JOIN_APPROVED"
    TEAM_JOIN_REJECTED     = "TEAM_JOIN_REJECTED"
    TEAM_MEMBER_REMOVED    = "TEAM_MEMBER_REMOVED"
    TEAM_MENTOR_ASSIGNED   = "TEAM_MENTOR_ASSIGNED"
    # Milestone 8 — Campus Activity notifications
    MENTORSHIP_REQUEST     = "MENTORSHIP_REQUEST"
    MENTORSHIP_ACCEPTED    = "MENTORSHIP_ACCEPTED"
    MENTORSHIP_REJECTED    = "MENTORSHIP_REJECTED"
    NEW_ANNOUNCEMENT       = "NEW_ANNOUNCEMENT"
    NEW_EVENT              = "NEW_EVENT"
    NEW_OPPORTUNITY        = "NEW_OPPORTUNITY"
    POST_COMMENT           = "POST_COMMENT"
    POST_REACTION          = "POST_REACTION"


# ── Connection ────────────────────────────────────────────────────────────────

class Connection(db.Model):
    """
    Represents a connection (friendship) between two users.

    Canonical pair: user_a_id < user_b_id (lexicographic).
    Use ConnectionService.canonical_pair() to build before INSERT.
    """
    __tablename__ = "connections"
    __table_args__ = (
        db.UniqueConstraint("user_a_id", "user_b_id", name="uq_connection_pair"),
    )

    id           = db.Column(db.String(36), primary_key=True, default=_uuid)
    user_a_id    = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    user_b_id    = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    initiator_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                             nullable=False)
    status       = db.Column(db.Enum(ConnectionStatus), nullable=False,
                             default=ConnectionStatus.PENDING)
    # Optional introductory message sent with the request (plain-text, max 500 chars)
    intro_message = db.Column(db.String(500), nullable=True)
    unit_id       = db.Column(db.String(36), db.ForeignKey("institutional_units.id",
                              ondelete="SET NULL"), nullable=True, index=True)
    created_at   = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    responded_at = db.Column(db.DateTime(timezone=True), nullable=True)

    user_a    = db.relationship("User", foreign_keys=[user_a_id], lazy="select")
    user_b    = db.relationship("User", foreign_keys=[user_b_id], lazy="select")
    initiator = db.relationship("User", foreign_keys=[initiator_id], lazy="select")

    def other_user_id(self, this_user_id: str) -> str:
        """Return the peer's user_id from this connection row."""
        return self.user_b_id if self.user_a_id == this_user_id else self.user_a_id

    def __repr__(self) -> str:
        return f"<Connection {self.user_a_id[:8]}↔{self.user_b_id[:8]} {self.status.value}>"


# ── Block ─────────────────────────────────────────────────────────────────────

class Block(db.Model):
    """
    Asymmetric block.  blocker_id has blocked blocked_id.

    UniqueConstraint prevents duplicate blocks.
    A block in either direction (A→B or B→A) prevents:
      - New connection requests.
      - Sending or reading messages in any shared conversation.
      - Viewing each other's profile cards in discovery.
    """
    __tablename__ = "blocks"
    __table_args__ = (
        db.UniqueConstraint("blocker_id", "blocked_id", name="uq_block_pair"),
    )

    id         = db.Column(db.String(36), primary_key=True, default=_uuid)
    blocker_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                           nullable=False, index=True)
    blocked_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                           nullable=False, index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)

    blocker = db.relationship("User", foreign_keys=[blocker_id], lazy="select")
    blocked = db.relationship("User", foreign_keys=[blocked_id], lazy="select")

    def __repr__(self) -> str:
        return f"<Block {self.blocker_id[:8]}→{self.blocked_id[:8]}>"


# ── Conversation ──────────────────────────────────────────────────────────────

class Conversation(db.Model):
    """
    A private 1-to-1 conversation between two users.

    unit_id: the institutional unit that scopes the conversation.
      Both participants must have an active appointment in this unit.
    is_active: set to False when a block is applied to close the channel.
    """
    __tablename__ = "conversations"

    id         = db.Column(db.String(36), primary_key=True, default=_uuid)
    unit_id    = db.Column(db.String(36), db.ForeignKey("institutional_units.id",
                           ondelete="SET NULL"), nullable=True, index=True)
    is_active  = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now,
                           onupdate=_now)

    members  = db.relationship("ConversationMember", back_populates="conversation",
                               lazy="dynamic", cascade="all, delete-orphan")
    messages = db.relationship("Message", back_populates="conversation",
                               lazy="dynamic", cascade="all, delete-orphan",
                               order_by="Message.sent_at")

    def __repr__(self) -> str:
        return f"<Conversation {self.id[:8]}>"


class ConversationMember(db.Model):
    """
    Many-to-many join between Conversation and User.
    Tracks per-member read state.
    """
    __tablename__ = "conversation_members"
    __table_args__ = (
        db.UniqueConstraint("conversation_id", "user_id", name="uq_conv_member"),
    )

    id              = db.Column(db.String(36), primary_key=True, default=_uuid)
    conversation_id = db.Column(db.String(36), db.ForeignKey("conversations.id",
                                ondelete="CASCADE"), nullable=False, index=True)
    user_id         = db.Column(db.String(36), db.ForeignKey("users.id",
                                ondelete="CASCADE"), nullable=False, index=True)
    # last message sequence seen by this member
    last_read_message_id = db.Column(db.String(36), db.ForeignKey("messages.id",
                                     ondelete="SET NULL"), nullable=True)
    joined_at       = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)

    conversation = db.relationship("Conversation", back_populates="members")
    user         = db.relationship("User", foreign_keys=[user_id], lazy="select")

    def __repr__(self) -> str:
        return f"<ConvMember conv={self.conversation_id[:8]} user={self.user_id[:8]}>"


# ── Message ───────────────────────────────────────────────────────────────────

class Message(db.Model):
    """
    A single message within a Conversation.

    is_deleted: soft delete — body is set to '' but the row is retained
      so conversation threading is preserved for the other participant.
    """
    __tablename__ = "messages"

    id              = db.Column(db.String(36), primary_key=True, default=_uuid)
    conversation_id = db.Column(db.String(36), db.ForeignKey("conversations.id",
                                ondelete="CASCADE"), nullable=False, index=True)
    sender_id       = db.Column(db.String(36), db.ForeignKey("users.id",
                                ondelete="SET NULL"), nullable=True, index=True)
    body            = db.Column(db.Text, nullable=False, default="")
    sent_at         = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    is_deleted      = db.Column(db.Boolean, nullable=False, default=False)
    is_edited       = db.Column(db.Boolean, nullable=False, default=False)

    conversation = db.relationship("Conversation", back_populates="messages")
    sender       = db.relationship("User", foreign_keys=[sender_id], lazy="select")

    def __repr__(self) -> str:
        return f"<Message {self.id[:8]} in {self.conversation_id[:8]}>"


# ── Notification ──────────────────────────────────────────────────────────────

class Notification(db.Model):
    """
    In-app notification for a user.

    actor_id: the user whose action triggered the notification (may be None
      for system notifications).
    target_type / target_id: the entity the notification refers to
      (e.g. 'Connection', connection_id).
    is_read: False until the user views the notification.
    """
    __tablename__ = "notifications"

    id          = db.Column(db.String(36), primary_key=True, default=_uuid)
    recipient_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    actor_id    = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="SET NULL"),
                            nullable=True)
    notif_type  = db.Column(db.Enum(NotifType), nullable=False)
    target_type = db.Column(db.String(64), nullable=True)
    target_id   = db.Column(db.String(36), nullable=True)
    message     = db.Column(db.String(500), nullable=False, default="")
    is_read     = db.Column(db.Boolean, nullable=False, default=False)
    is_cleared  = db.Column(db.Boolean, nullable=False, default=False)
    created_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)

    recipient = db.relationship("User", foreign_keys=[recipient_id], lazy="select")
    actor     = db.relationship("User", foreign_keys=[actor_id], lazy="select")

    def __repr__(self) -> str:
        return f"<Notification {self.notif_type.value} → {self.recipient_id[:8]}>"
