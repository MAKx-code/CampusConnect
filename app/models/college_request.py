"""
CampusConnect — app/models/college_request.py

CollegeRequest and CollegeRequestHistory models.

Plan §5 Operational Tables (college_requests, college_request_history).
Statuses from plan §5 College Request and Verification.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone

from ..extensions import db


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class CollegeRequestStatus(str, enum.Enum):
    SUBMITTED             = "SUBMITTED"
    UNDER_VERIFICATION    = "UNDER_VERIFICATION"
    COLLEGE_CONTACTED     = "COLLEGE_CONTACTED"
    AWAITING_APPROVAL     = "AWAITING_APPROVAL"   # awaiting institutional approval
    APPROVED              = "APPROVED"
    REJECTED              = "REJECTED"


class CollegeRequest(db.Model):
    """
    A public request to add a new institution to CampusConnect.

    Anyone may submit a request.  Submission does NOT create an Institution
    or grant the requester any privileges (plan §5).

    The Platform Administrator independently verifies the institution and
    manages the lifecycle through admin routes.
    """

    __tablename__ = "college_requests"

    id: str = db.Column(db.String(36), primary_key=True, default=_uuid)

    # Institution information
    institution_name:    str = db.Column(db.String(255), nullable=False)
    institution_type:    str | None = db.Column(db.String(50),  nullable=True)
    official_website:    str | None = db.Column(db.String(512), nullable=True)
    address:             str | None = db.Column(db.Text,        nullable=True)
    city:                str | None = db.Column(db.String(100), nullable=True)
    state:               str | None = db.Column(db.String(100), nullable=True)
    country:             str = db.Column(db.String(100), nullable=False, default="India")
    official_contact_email: str | None = db.Column(db.String(255), nullable=True)
    official_contact_phone: str | None = db.Column(db.String(50),  nullable=True)

    # Requester information
    requester_name:        str = db.Column(db.String(255), nullable=False)
    requester_email:       str = db.Column(db.String(255), nullable=False)
    requester_phone:       str | None = db.Column(db.String(50), nullable=True)
    requester_designation: str | None = db.Column(db.String(255), nullable=True)
    reason:                str | None = db.Column(db.Text, nullable=True)

    # Workflow status
    status: str = db.Column(
        db.Enum(CollegeRequestStatus, name="college_request_status"),
        nullable=False,
        default=CollegeRequestStatus.SUBMITTED,
    )

    # Platform Admin review
    reviewer_id: str | None = db.Column(db.String(36), nullable=True)  # future User.id FK
    reviewer_notes: str | None = db.Column(db.Text, nullable=True)

    # If the request led to an institution being created
    institution_id: str | None = db.Column(
        db.String(36),
        db.ForeignKey("institutions.id", name="fk_request_institution"),
        nullable=True,
    )

    # Timestamps
    created_at: datetime = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_now
    )
    updated_at: datetime = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    # Relationships
    institution = db.relationship("Institution", foreign_keys=[institution_id])
    history = db.relationship(
        "CollegeRequestHistory",
        back_populates="request",
        cascade="all, delete-orphan",
        order_by="CollegeRequestHistory.created_at",
    )

    # Indexes
    __table_args__ = (
        db.Index("ix_college_requests_status", "status"),
        db.Index("ix_college_requests_requester_email", "requester_email"),
    )

    def __repr__(self) -> str:
        return f"<CollegeRequest {self.institution_name!r} [{self.status}]>"


class CollegeRequestHistory(db.Model):
    """
    Immutable audit trail for every status change on a CollegeRequest.
    """

    __tablename__ = "college_request_history"

    id: str = db.Column(db.String(36), primary_key=True, default=_uuid)

    request_id: str = db.Column(
        db.String(36),
        db.ForeignKey("college_requests.id", name="fk_req_history_request"),
        nullable=False,
    )
    action:     str = db.Column(db.String(50),  nullable=False)  # e.g. "STATUS_CHANGE"
    from_status: str | None = db.Column(db.String(50), nullable=True)
    to_status:   str | None = db.Column(db.String(50), nullable=True)
    actor_id:   str | None = db.Column(db.String(36), nullable=True)  # future User.id
    note:       str | None = db.Column(db.Text, nullable=True)

    created_at: datetime = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_now
    )

    # Relationships
    request = db.relationship("CollegeRequest", back_populates="history")

    __table_args__ = (
        db.Index("ix_req_history_request_id", "request_id"),
    )

    def __repr__(self) -> str:
        return f"<CollegeRequestHistory {self.action!r} on {self.request_id}>"
