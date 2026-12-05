"""
CampusConnect — app/models/support.py

Support ticket system.

Tables
──────
support_tickets  — submitted by any user (authenticated or anonymous)
ticket_replies   — replies from staff or the ticket submitter

Ticket flow:  OPEN → IN_PROGRESS → RESOLVED | CLOSED
              (staff may set any status; re-opening is allowed)
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone
from uuid import uuid4

from ..extensions import db


class TicketStatus(str, enum.Enum):
    OPEN        = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    RESOLVED    = "RESOLVED"
    CLOSED      = "CLOSED"


class TicketCategory(str, enum.Enum):
    ACCOUNT      = "ACCOUNT"
    TECHNICAL    = "TECHNICAL"
    CONTENT      = "CONTENT"
    REGISTRATION = "REGISTRATION"
    OTHER        = "OTHER"


class SupportTicket(db.Model):
    __tablename__ = "support_tickets"

    id          = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    # Submitter info — user_id is null for anonymous/public submissions
    user_id     = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=True, index=True)
    email       = db.Column(db.String(254), nullable=False)   # contact email
    category    = db.Column(
        db.Enum(TicketCategory, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        default=TicketCategory.OTHER,
    )
    subject     = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    status      = db.Column(
        db.Enum(TicketStatus, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        default=TicketStatus.OPEN,
        index=True,
    )
    # Optional: assigned staff member
    assigned_to = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=True)

    created_at  = db.Column(db.DateTime(timezone=True), nullable=False,
                            default=lambda: datetime.now(timezone.utc))
    updated_at  = db.Column(db.DateTime(timezone=True), nullable=False,
                            default=lambda: datetime.now(timezone.utc),
                            onupdate=lambda: datetime.now(timezone.utc))

    # Relationships
    submitter   = db.relationship("User", foreign_keys=[user_id], backref="support_tickets_submitted")
    assignee    = db.relationship("User", foreign_keys=[assigned_to], backref="support_tickets_assigned")
    replies     = db.relationship("TicketReply", back_populates="ticket",
                                  order_by="TicketReply.created_at", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<SupportTicket {self.id[:8]} status={self.status}>"


class TicketReply(db.Model):
    __tablename__ = "ticket_replies"

    id        = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    ticket_id = db.Column(db.String(36), db.ForeignKey("support_tickets.id"), nullable=False, index=True)
    author_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=True)
    body      = db.Column(db.Text, nullable=False)
    is_staff  = db.Column(db.Boolean, nullable=False, default=False)

    created_at = db.Column(db.DateTime(timezone=True), nullable=False,
                           default=lambda: datetime.now(timezone.utc))

    # Relationships
    ticket = db.relationship("SupportTicket", back_populates="replies")
    author = db.relationship("User", foreign_keys=[author_id])

    def __repr__(self) -> str:
        return f"<TicketReply {self.id[:8]} ticket={self.ticket_id[:8]}>"
