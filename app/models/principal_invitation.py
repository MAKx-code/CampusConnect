"""
CampusConnect — app/models/principal_invitation.py

PrincipalInvitation model.

Plan §9 Principal Appointment Flow:
- Platform Admin creates a secure, time-limited, single-use invitation token.
- The token is sent to the independently verified Principal's email.
- The Principal accepts it to link their own account and create the
  role_appointments record (implemented in Milestone 4).

This model stores the pending invitation.  The acceptance handler is
implemented in Milestone 3/4 (requires User model).
"""

from __future__ import annotations

import enum
import secrets
import uuid
from datetime import datetime, timezone, timedelta

from ..extensions import db


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _default_expiry() -> datetime:
    """Invitations expire after 72 hours by default."""
    return datetime.now(timezone.utc) + timedelta(hours=72)


class InvitationStatus(str, enum.Enum):
    PENDING  = "PENDING"
    ACCEPTED = "ACCEPTED"
    REVOKED  = "REVOKED"
    EXPIRED  = "EXPIRED"


class PrincipalInvitation(db.Model):
    """
    A secure, time-limited invitation for a Principal appointment.

    Created by the Platform Administrator after independently verifying
    the institution and the candidate.  The candidate must accept this
    invitation using their own CampusConnect account credentials.

    token_hash: SHA-256 of the plaintext token (never store plaintext).
                The plaintext token is sent by email once and never stored.
    unit_id:    The InstitutionalUnit this Principal will be appointed to.
    """

    __tablename__ = "principal_invitations"

    id: str = db.Column(db.String(36), primary_key=True, default=_uuid)

    unit_id: str = db.Column(
        db.String(36),
        db.ForeignKey("institutional_units.id", name="fk_pinvite_unit"),
        nullable=False,
    )
    institution_id: str = db.Column(
        db.String(36),
        db.ForeignKey("institutions.id", name="fk_pinvite_institution"),
        nullable=False,
    )

    # The target email is the independently verified Principal's email
    invitee_email: str = db.Column(db.String(255), nullable=False)

    # Token is hashed; plaintext is one-time emailed and never stored
    token_hash: str = db.Column(db.String(64), nullable=False, unique=True)

    status: str = db.Column(
        db.Enum(InvitationStatus, name="invitation_status"),
        nullable=False,
        default=InvitationStatus.PENDING,
    )

    # Who created the invitation
    created_by: str | None = db.Column(db.String(36), nullable=True)  # future User.id

    # Timestamps
    created_at:  datetime = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_now
    )
    expires_at:  datetime = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_default_expiry
    )
    accepted_at: datetime | None = db.Column(db.DateTime(timezone=True), nullable=True)
    revoked_at:  datetime | None = db.Column(db.DateTime(timezone=True), nullable=True)

    # If accepted, which user accepted it (FK to users — added in Milestone 3)
    accepted_by: str | None = db.Column(db.String(36), nullable=True)

    # Admin note
    admin_note: str | None = db.Column(db.Text, nullable=True)

    # Role this invitation is for — 'PRINCIPAL' (default) or 'HOD'
    role: str = db.Column(db.String(30), nullable=False, default="PRINCIPAL")

    # For HOD invitations: the target department
    department_id: str | None = db.Column(
        db.String(36),
        db.ForeignKey("departments.id", name="fk_pinvite_department"),
        nullable=True,
    )

    # Relationships
    unit        = db.relationship("InstitutionalUnit", foreign_keys=[unit_id])
    institution = db.relationship("Institution",       foreign_keys=[institution_id])
    department  = db.relationship("Department",        foreign_keys=[department_id])

    __table_args__ = (
        db.Index("ix_pinvite_unit_id",       "unit_id"),
        db.Index("ix_pinvite_invitee_email", "invitee_email"),
        db.Index("ix_pinvite_status",        "status"),
    )

    @property
    def is_valid(self) -> bool:
        """True when the invitation is still usable."""
        expires = self.expires_at
        if expires is not None and expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return (
            self.status == InvitationStatus.PENDING
            and expires is not None
            and datetime.now(timezone.utc) < expires
        )

    def __repr__(self) -> str:
        return f"<PrincipalInvitation for {self.invitee_email!r} [{self.status}]>"
