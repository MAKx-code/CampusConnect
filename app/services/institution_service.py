"""
CampusConnect — app/services/institution_service.py

Business logic for institution management, college request workflow,
institution verification/activation, and principal invitation.

All public functions operate inside the caller's DB session.
Callers (routes) are responsible for commit/rollback.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone

from flask import current_app

from ..extensions import db
from ..models.institution import Institution, InstitutionalUnit, Department, InstitutionStatus
from ..models.college_request import CollegeRequest, CollegeRequestHistory, CollegeRequestStatus
from ..models.principal_invitation import PrincipalInvitation, InvitationStatus
from . import audit_service


# ---------------------------------------------------------------------------
# College request status transition map  (Fix 2)
# ---------------------------------------------------------------------------

# Each key is the current status; the set contains all statuses it may
# legally move to.  Terminal statuses (APPROVED, REJECTED) have empty sets —
# they cannot be reopened or moved backwards once set.
ALLOWED_TRANSITIONS: dict[CollegeRequestStatus, set[CollegeRequestStatus]] = {
    CollegeRequestStatus.SUBMITTED:          {CollegeRequestStatus.UNDER_VERIFICATION,
                                              CollegeRequestStatus.REJECTED},
    CollegeRequestStatus.UNDER_VERIFICATION: {CollegeRequestStatus.COLLEGE_CONTACTED,
                                              CollegeRequestStatus.REJECTED},
    CollegeRequestStatus.COLLEGE_CONTACTED:  {CollegeRequestStatus.AWAITING_APPROVAL,
                                              CollegeRequestStatus.REJECTED},
    CollegeRequestStatus.AWAITING_APPROVAL:  {CollegeRequestStatus.APPROVED,
                                              CollegeRequestStatus.REJECTED},
    CollegeRequestStatus.APPROVED:           set(),   # terminal — cannot be changed
    CollegeRequestStatus.REJECTED:           set(),   # terminal — cannot be reopened
}


class InvalidStatusTransitionError(ValueError):
    """Raised when a requested status transition is not permitted."""


# ---------------------------------------------------------------------------
# College request workflow
# ---------------------------------------------------------------------------

def submit_college_request(
    institution_name: str,
    requester_name: str,
    requester_email: str,
    **kwargs,
) -> CollegeRequest:
    """
    Create a new college request.  Does NOT create an Institution.

    kwargs accepted: institution_type, official_website, address, city, state,
    country, official_contact_email, official_contact_phone,
    requester_phone, requester_designation, reason.
    """
    req = CollegeRequest(
        institution_name=institution_name,
        requester_name=requester_name,
        requester_email=requester_email,
        institution_type=kwargs.get("institution_type"),
        official_website=kwargs.get("official_website"),
        address=kwargs.get("address"),
        city=kwargs.get("city"),
        state=kwargs.get("state"),
        country=kwargs.get("country", "India"),
        official_contact_email=kwargs.get("official_contact_email"),
        official_contact_phone=kwargs.get("official_contact_phone"),
        requester_phone=kwargs.get("requester_phone"),
        requester_designation=kwargs.get("requester_designation"),
        reason=kwargs.get("reason"),
        status=CollegeRequestStatus.SUBMITTED,
    )
    db.session.add(req)
    # flush so req.id is populated before the FK is written to history
    db.session.flush()
    _append_request_history(req, "SUBMITTED", None, CollegeRequestStatus.SUBMITTED, None)
    audit_service.record(
        "COLLEGE_REQUEST_SUBMITTED",
        target_type="CollegeRequest",
        target_id=req.id,
        metadata={"institution_name": institution_name, "requester_email": requester_email},
    )
    return req


def advance_request_status(
    req: CollegeRequest,
    new_status: CollegeRequestStatus,
    actor_id: str | None,
    note: str | None = None,
) -> None:
    """
    Advance a college request to a new status and record history.

    Raises InvalidStatusTransitionError if the transition is not permitted
    by ALLOWED_TRANSITIONS.  Terminal statuses (APPROVED, REJECTED) cannot
    be changed once set.
    """
    old_status = req.status
    # Normalise: the DB may store a raw string if loaded before the enum existed
    if not isinstance(old_status, CollegeRequestStatus):
        old_status = CollegeRequestStatus(old_status)

    allowed = ALLOWED_TRANSITIONS.get(old_status, set())
    if new_status not in allowed:
        raise InvalidStatusTransitionError(
            f"Cannot move college request from '{old_status.value}' "
            f"to '{new_status.value}'.  "
            f"Allowed next statuses: {[s.value for s in allowed] or 'none (terminal)'}."
        )

    req.status = new_status
    if note:
        req.reviewer_notes = note
    if actor_id:
        req.reviewer_id = actor_id
    _append_request_history(req, "STATUS_CHANGE", old_status, new_status, actor_id, note)
    audit_service.record(
        "COLLEGE_REQUEST_STATUS_CHANGED",
        target_type="CollegeRequest",
        target_id=req.id,
        actor_id=actor_id,
        metadata={"from": old_status.value, "to": new_status.value},
    )


def _append_request_history(
    req: CollegeRequest,
    action: str,
    from_status,
    to_status,
    actor_id: str | None,
    note: str | None = None,
) -> CollegeRequestHistory:
    # Use .value for enums so we store 'SUBMITTED' not 'CollegeRequestStatus.SUBMITTED'
    def _status_str(s) -> str | None:
        if s is None:
            return None
        return s.value if hasattr(s, "value") else str(s)

    h = CollegeRequestHistory(
        request_id=req.id,
        action=action,
        from_status=_status_str(from_status),
        to_status=_status_str(to_status),
        actor_id=actor_id,
        note=note,
    )
    db.session.add(h)
    return h


# ---------------------------------------------------------------------------
# Institution activation
# ---------------------------------------------------------------------------

def activate_institution(
    institution: Institution,
    actor_id: str | None,
    college_request: CollegeRequest | None = None,
) -> None:
    """
    Mark an institution as ACTIVE.

    This is an admin-only operation.  The Platform Admin must have
    independently verified the institution before calling this.
    """
    now = datetime.now(timezone.utc)
    institution.status    = InstitutionStatus.ACTIVE
    institution.verified  = True
    institution.verified_at  = now
    institution.verified_by  = actor_id
    institution.activated_at = now
    institution.activated_by = actor_id

    if college_request:
        college_request.institution_id = institution.id
        advance_request_status(
            college_request,
            CollegeRequestStatus.APPROVED,
            actor_id,
            "Institution activated.",
        )

    audit_service.record(
        "INSTITUTION_ACTIVATED",
        target_type="Institution",
        target_id=institution.id,
        actor_id=actor_id,
        metadata={"name": institution.name},
    )


def create_institution_with_unit(
    name: str,
    inst_type: str,
    actor_id: str | None,
    unit_name: str | None = None,
    academic_calendar_start_month: int = 6,
    **institution_kwargs,
) -> tuple[Institution, InstitutionalUnit]:
    """
    Create an Institution and its primary InstitutionalUnit in one call.

    For a simple independent college these are one-to-one.
    unit_name defaults to the institution name if not provided.
    """
    from ..models.institution import InstitutionType

    inst = Institution(
        name=name,
        type=InstitutionType(inst_type),
        **institution_kwargs,
    )
    db.session.add(inst)
    db.session.flush()  # get inst.id before creating unit

    unit = InstitutionalUnit(
        institution_id=inst.id,
        name=unit_name or name,
        academic_calendar_start_month=academic_calendar_start_month,
        active=True,
    )
    db.session.add(unit)

    audit_service.record(
        "INSTITUTION_CREATED",
        target_type="Institution",
        target_id=inst.id,
        actor_id=actor_id,
        metadata={"name": name, "type": inst_type},
    )
    return inst, unit


def add_department(
    unit: InstitutionalUnit,
    name: str,
    code: str | None,
    actor_id: str | None,
) -> Department:
    """Add a department to an InstitutionalUnit."""
    dept = Department(unit_id=unit.id, name=name, code=code)
    db.session.add(dept)
    audit_service.record(
        "DEPARTMENT_CREATED",
        target_type="Department",
        target_id=dept.id,
        actor_id=actor_id,
        metadata={"unit_id": unit.id, "name": name, "code": code},
    )
    return dept


# ---------------------------------------------------------------------------
# Principal invitation
# ---------------------------------------------------------------------------

def create_principal_invitation(
    unit: InstitutionalUnit,
    invitee_email: str,
    actor_id: str | None,
    admin_note: str | None = None,
) -> tuple[PrincipalInvitation, str]:
    """
    Generate a secure Principal invitation.

    Returns (invitation_record, plaintext_token).
    The plaintext token must be sent by email to invitee_email and never stored.

    Any previous PENDING invitations for the same unit are revoked.
    """
    # Revoke any outstanding pending invitations for this unit
    existing = PrincipalInvitation.query.filter_by(
        unit_id=unit.id,
        status=InvitationStatus.PENDING,
    ).all()
    now = datetime.now(timezone.utc)
    for inv in existing:
        inv.status = InvitationStatus.REVOKED
        inv.revoked_at = now

    # Generate a cryptographically secure token
    plaintext_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(plaintext_token.encode()).hexdigest()

    invitation = PrincipalInvitation(
        unit_id=unit.id,
        institution_id=unit.institution_id,
        invitee_email=invitee_email,
        token_hash=token_hash,
        status=InvitationStatus.PENDING,
        created_by=actor_id,
        admin_note=admin_note,
    )
    db.session.add(invitation)

    audit_service.record(
        "PRINCIPAL_INVITATION_CREATED",
        target_type="PrincipalInvitation",
        target_id=invitation.id,
        actor_id=actor_id,
        metadata={
            "unit_id": unit.id,
            "invitee_email": invitee_email,
        },
    )
    return invitation, plaintext_token


def revoke_principal_invitation(
    invitation: PrincipalInvitation,
    actor_id: str | None,
) -> None:
    """Revoke a pending principal invitation."""
    invitation.status = InvitationStatus.REVOKED
    invitation.revoked_at = datetime.now(timezone.utc)
    audit_service.record(
        "PRINCIPAL_INVITATION_REVOKED",
        target_type="PrincipalInvitation",
        target_id=invitation.id,
        actor_id=actor_id,
        metadata={"unit_id": invitation.unit_id},
    )


def create_hod_invitation(
    unit: InstitutionalUnit,
    invitee_email: str,
    department_id: str,
    actor_id: str | None,
    admin_note: str | None = None,
) -> tuple[PrincipalInvitation, str]:
    """
    Generate a secure HOD invitation for an existing faculty member.

    Returns (invitation_record, plaintext_token).
    The plaintext token is sent by email to invitee_email and never stored.

    Any previous PENDING HOD invitations for the same unit+department are revoked.
    """
    existing = PrincipalInvitation.query.filter_by(
        unit_id=unit.id,
        department_id=department_id,
        role="HOD",
        status=InvitationStatus.PENDING,
    ).all()
    now = datetime.now(timezone.utc)
    for inv in existing:
        inv.status = InvitationStatus.REVOKED
        inv.revoked_at = now

    plaintext_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(plaintext_token.encode()).hexdigest()

    invitation = PrincipalInvitation(
        unit_id       = unit.id,
        institution_id= unit.institution_id,
        invitee_email = invitee_email,
        token_hash    = token_hash,
        status        = InvitationStatus.PENDING,
        role          = "HOD",
        department_id = department_id,
        created_by    = actor_id,
        admin_note    = admin_note,
    )
    db.session.add(invitation)

    audit_service.record(
        "HOD_INVITATION_CREATED",
        target_type="PrincipalInvitation",
        target_id=invitation.id,
        actor_id=actor_id,
        metadata={
            "unit_id":       unit.id,
            "department_id": department_id,
            "invitee_email": invitee_email,
        },
    )
    return invitation, plaintext_token
