"""
CampusConnect — app/services/mentorship_service.py

Milestone 8: Mentorship request business logic.

This service also contains the M8 activation of Student↔Faculty messaging:
  has_accepted_mentorship(student_id, faculty_id, unit_id) → bool

check_eligibility() in connection_service.py calls this function once
MentorshipRequest is available, replacing the DEFERRED_DEPENDENCY stub.

Lifecycle:
  PENDING  → ACCEPTED (faculty accepts)
  PENDING  → REJECTED (faculty rejects)
  PENDING  → WITHDRAWN (student withdraws before faculty responds)
  ACCEPTED → WITHDRAWN (student withdraws after acceptance — closes messaging)

A student may have at most one PENDING or ACCEPTED request per faculty member
in a given unit.  Resubmission is allowed after REJECTED or WITHDRAWN.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from ..extensions import db
from ..models.activity import MentorshipRequest, MentorshipStatus


# ── Errors ────────────────────────────────────────────────────────────────────

class MentorshipError(Exception):
    """Raised for invalid mentorship operations."""


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _assert_active_student(user_id: str, unit_id: str) -> None:
    from ..services.rbac_service import get_active_appointment  # noqa: PLC0415
    if get_active_appointment(user_id, "STUDENT", unit_id) is None:
        raise MentorshipError("You must be an active student to request mentorship.")


def _assert_active_faculty(user_id: str, unit_id: str) -> None:
    from ..models.rbac import RoleAppointment, AppointmentStatus, Role  # noqa: PLC0415
    now = _now()
    result = (
        db.session.query(RoleAppointment)
        .join(Role, RoleAppointment.role_id == Role.id)
        .filter(
            RoleAppointment.user_id == user_id,
            RoleAppointment.unit_id == unit_id,
            RoleAppointment.status == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            Role.name.in_(["FACULTY", "HOD", "PRINCIPAL"]),
        )
        .filter(
            (RoleAppointment.effective_until.is_(None))
            | (RoleAppointment.effective_until > now)
        )
        .first()
    )
    if result is None:
        raise MentorshipError(
            "The requested faculty member does not have an active faculty role in this unit."
        )


# ── Eligibility check (used by connection_service.check_eligibility) ──────────

def has_accepted_mentorship(student_id: str, faculty_id: str, unit_id: str) -> bool:
    """
    Return True if an ACCEPTED mentorship request exists between student and faculty
    in the given unit.

    This is the M8 activation of Student↔Faculty messaging eligibility.
    Called by connection_service.check_eligibility() once this module exists.
    """
    return MentorshipRequest.query.filter_by(
        unit_id=unit_id,
        student_id=student_id,
        faculty_id=faculty_id,
        status=MentorshipStatus.ACCEPTED,
    ).first() is not None


# ── CRUD ──────────────────────────────────────────────────────────────────────

def send_request(
    student_id: str,
    faculty_id: str,
    unit_id: str,
    message: Optional[str] = None,
) -> MentorshipRequest:
    """
    Student sends a mentorship request to a faculty member.

    Validates:
      - Student is active in unit_id.
      - Faculty is active (non-student role) in unit_id.
      - No existing PENDING or ACCEPTED request for this pair in this unit.
    """
    if student_id == faculty_id:
        raise MentorshipError("You cannot request mentorship from yourself.")

    _assert_active_student(student_id, unit_id)
    _assert_active_faculty(faculty_id, unit_id)

    # Check for existing active request
    existing = MentorshipRequest.query.filter_by(
        unit_id=unit_id,
        student_id=student_id,
        faculty_id=faculty_id,
    ).filter(
        MentorshipRequest.status.in_([MentorshipStatus.PENDING, MentorshipStatus.ACCEPTED])
    ).first()

    if existing:
        if existing.status == MentorshipStatus.PENDING:
            raise MentorshipError("You already have a pending mentorship request to this faculty member.")
        if existing.status == MentorshipStatus.ACCEPTED:
            raise MentorshipError("You already have an accepted mentorship relationship with this faculty member.")

    req = MentorshipRequest(
        unit_id=unit_id,
        student_id=student_id,
        faculty_id=faculty_id,
        message=message.strip()[:1000] if message else None,
        status=MentorshipStatus.PENDING,
    )
    db.session.add(req)
    db.session.commit()
    _notify_mentorship_request(student_id, faculty_id, req)
    return req


def accept_request(faculty_id: str, request_id: str, unit_id: str) -> MentorshipRequest:
    """
    Faculty accepts a pending mentorship request.
    Re-validates both parties' active roles at acceptance time.
    """
    req = db.session.get(MentorshipRequest, request_id)
    if req is None or req.unit_id != unit_id:
        raise MentorshipError("Mentorship request not found.")
    if req.faculty_id != faculty_id:
        raise MentorshipError("This request is not addressed to you.")
    if req.status != MentorshipStatus.PENDING:
        raise MentorshipError(f"Request is not pending (status: {req.status.value}).")

    # Re-validate both parties
    _assert_active_student(req.student_id, unit_id)
    _assert_active_faculty(faculty_id, unit_id)

    req.status = MentorshipStatus.ACCEPTED
    db.session.commit()
    _notify_mentorship_accepted(faculty_id, req.student_id, req)
    return req


def reject_request(faculty_id: str, request_id: str, unit_id: str) -> MentorshipRequest:
    """Faculty rejects a pending mentorship request."""
    req = db.session.get(MentorshipRequest, request_id)
    if req is None or req.unit_id != unit_id:
        raise MentorshipError("Mentorship request not found.")
    if req.faculty_id != faculty_id:
        raise MentorshipError("This request is not addressed to you.")
    if req.status != MentorshipStatus.PENDING:
        raise MentorshipError(f"Request is not pending (status: {req.status.value}).")

    req.status = MentorshipStatus.REJECTED
    db.session.commit()
    _notify_mentorship_rejected(faculty_id, req.student_id, req)
    return req


def withdraw_request(student_id: str, request_id: str, unit_id: str) -> MentorshipRequest:
    """Student withdraws a PENDING or ACCEPTED mentorship request."""
    req = db.session.get(MentorshipRequest, request_id)
    if req is None or req.unit_id != unit_id:
        raise MentorshipError("Mentorship request not found.")
    if req.student_id != student_id:
        raise MentorshipError("This is not your mentorship request.")
    if req.status not in (MentorshipStatus.PENDING, MentorshipStatus.ACCEPTED):
        raise MentorshipError(f"Cannot withdraw a {req.status.value} request.")

    req.status = MentorshipStatus.WITHDRAWN
    db.session.commit()
    return req


def get_incoming_requests(faculty_id: str, unit_id: str):
    """Return PENDING mentorship requests addressed to the faculty member."""
    return (
        MentorshipRequest.query
        .filter_by(faculty_id=faculty_id, unit_id=unit_id, status=MentorshipStatus.PENDING)
        .order_by(MentorshipRequest.created_at.desc())
        .all()
    )


def get_my_mentorship_requests(student_id: str, unit_id: str):
    """Return all mentorship requests sent by the student in a unit."""
    return (
        MentorshipRequest.query
        .filter_by(student_id=student_id, unit_id=unit_id)
        .order_by(MentorshipRequest.created_at.desc())
        .all()
    )


def get_accepted_mentorships(faculty_id: str, unit_id: str):
    """Return accepted mentorship requests for the faculty member."""
    return (
        MentorshipRequest.query
        .filter_by(faculty_id=faculty_id, unit_id=unit_id, status=MentorshipStatus.ACCEPTED)
        .order_by(MentorshipRequest.created_at.desc())
        .all()
    )


# ── Notification helpers ───────────────────────────────────────────────────────

def _add_notif(recipient_id: str, actor_id: str, notif_type, target_type: str,
               target_id: str, message: str) -> None:
    from ..models.social import Notification  # noqa: PLC0415
    notif = Notification(
        recipient_id=recipient_id,
        actor_id=actor_id,
        notif_type=notif_type,
        target_type=target_type,
        target_id=target_id,
        message=message,
    )
    db.session.add(notif)
    db.session.commit()


def _get_display_name(user_id: str) -> str:
    from ..models.profile import StudentProfile, FacultyProfile  # noqa: PLC0415
    sp = StudentProfile.query.filter_by(user_id=user_id).first()
    if sp and sp.display_name:
        return sp.display_name
    fp = FacultyProfile.query.filter_by(user_id=user_id).first()
    if fp and fp.display_name:
        return fp.display_name
    return user_id[:8]


def _notify_mentorship_request(student_id: str, faculty_id: str,
                                req: MentorshipRequest) -> None:
    from ..models.social import NotifType  # noqa: PLC0415
    name = _get_display_name(student_id)
    _add_notif(
        recipient_id=faculty_id,
        actor_id=student_id,
        notif_type=NotifType.MENTORSHIP_REQUEST,
        target_type="MentorshipRequest",
        target_id=req.id,
        message=f"{name} has sent you a mentorship request.",
    )


def _notify_mentorship_accepted(faculty_id: str, student_id: str,
                                 req: MentorshipRequest) -> None:
    from ..models.social import NotifType  # noqa: PLC0415
    name = _get_display_name(faculty_id)
    _add_notif(
        recipient_id=student_id,
        actor_id=faculty_id,
        notif_type=NotifType.MENTORSHIP_ACCEPTED,
        target_type="MentorshipRequest",
        target_id=req.id,
        message=f"{name} has accepted your mentorship request.",
    )


def _notify_mentorship_rejected(faculty_id: str, student_id: str,
                                 req: MentorshipRequest) -> None:
    from ..models.social import NotifType  # noqa: PLC0415
    _add_notif(
        recipient_id=student_id,
        actor_id=faculty_id,
        notif_type=NotifType.MENTORSHIP_REJECTED,
        target_type="MentorshipRequest",
        target_id=req.id,
        message="Your mentorship request was not accepted at this time.",
    )
