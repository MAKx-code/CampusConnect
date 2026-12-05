"""
CampusConnect — app/services/opportunity_service.py

Milestone 8: Opportunity business logic.

Publishing rules:
  - Faculty (non-student role holders) may publish opportunities.
  - Principal and HOD may also publish.
  - Students cannot publish opportunities.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from ..extensions import db
from ..models.activity import Opportunity, OpportunityType, OpportunityStatus


# ── Errors ────────────────────────────────────────────────────────────────────

class OpportunityError(Exception):
    """Raised for invalid opportunity operations."""


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _assert_can_publish(user_id: str, unit_id: str) -> None:
    """Raise OpportunityError if user cannot publish opportunities."""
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
            Role.name != "STUDENT",
        )
        .filter(
            (RoleAppointment.effective_until.is_(None))
            | (RoleAppointment.effective_until > now)
        )
        .first()
    )
    if result is None:
        raise OpportunityError(
            "Only faculty or administrative staff can publish opportunities."
        )


# ── CRUD ──────────────────────────────────────────────────────────────────────

def create_opportunity(
    author_id: str,
    unit_id: str,
    title: str,
    description: str,
    opp_type: OpportunityType = OpportunityType.OTHER,
    eligibility: Optional[str] = None,
    deadline: Optional[datetime] = None,
    link: Optional[str] = None,
) -> Opportunity:
    """Create a new opportunity posting."""
    _assert_can_publish(author_id, unit_id)

    title = title.strip()
    if not title or len(title) > 200:
        raise OpportunityError("Title must be between 1 and 200 characters.")
    description = description.strip()
    if not description:
        raise OpportunityError("Description cannot be empty.")

    if deadline is not None:
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        if deadline < _now():
            raise OpportunityError("Deadline must be in the future.")

    opp = Opportunity(
        unit_id=unit_id,
        author_id=author_id,
        opp_type=opp_type,
        title=title,
        description=description,
        eligibility=eligibility.strip() if eligibility else None,
        deadline=deadline,
        link=link.strip() if link else None,
        status=OpportunityStatus.OPEN,
    )
    db.session.add(opp)
    db.session.commit()
    return opp


def update_opportunity(
    editor_id: str,
    opp_id: str,
    unit_id: str,
    title: Optional[str] = None,
    description: Optional[str] = None,
    eligibility: Optional[str] = None,
    deadline: Optional[datetime] = None,
    link: Optional[str] = None,
    status: Optional[OpportunityStatus] = None,
) -> Opportunity:
    """Edit an opportunity. Only the author may edit."""
    opp = db.session.get(Opportunity, opp_id)
    if opp is None or opp.unit_id != unit_id:
        raise OpportunityError("Opportunity not found.")
    if opp.author_id != editor_id:
        from ..services.rbac_service import get_active_appointment  # noqa: PLC0415
        is_principal = get_active_appointment(editor_id, "PRINCIPAL", unit_id) is not None
        if not is_principal:
            raise OpportunityError("Only the author or Principal can edit this opportunity.")

    if title is not None:
        t = title.strip()
        if not t or len(t) > 200:
            raise OpportunityError("Title must be between 1 and 200 characters.")
        opp.title = t
    if description is not None:
        d = description.strip()
        if not d:
            raise OpportunityError("Description cannot be empty.")
        opp.description = d
    if eligibility is not None:
        opp.eligibility = eligibility.strip() or None
    if link is not None:
        opp.link = link.strip() or None
    if deadline is not None:
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        opp.deadline = deadline
    if status is not None:
        opp.status = status

    db.session.commit()
    return opp


def delete_opportunity(actor_id: str, opp_id: str, unit_id: str) -> None:
    """Delete an opportunity. Author or Principal may delete."""
    opp = db.session.get(Opportunity, opp_id)
    if opp is None or opp.unit_id != unit_id:
        raise OpportunityError("Opportunity not found.")

    from ..services.rbac_service import get_active_appointment  # noqa: PLC0415
    is_principal = get_active_appointment(actor_id, "PRINCIPAL", unit_id) is not None
    if opp.author_id != actor_id and not is_principal:
        raise OpportunityError("Only the author or Principal can delete this opportunity.")

    db.session.delete(opp)
    db.session.commit()


def get_opportunities(
    viewer_id: str,
    unit_id: str,
    opp_type: Optional[OpportunityType] = None,
    open_only: bool = True,
    page: int = 1,
    per_page: int = 20,
):
    """Return paginated opportunities for the institution (all units)."""
    from ..services.rbac_service import (  # noqa: PLC0415
        get_active_appointment_any_role,
        get_institution_id_for_unit,
        get_unit_ids_for_institution,
        get_institution_id_for_user,
    )
    if get_active_appointment_any_role(viewer_id, unit_id) is None:
        viewer_inst = get_institution_id_for_user(viewer_id)
        unit_inst   = get_institution_id_for_unit(unit_id)
        if viewer_inst is None or unit_inst is None or viewer_inst != unit_inst:
            raise OpportunityError("You do not have access to this campus community.")

    institution_id = get_institution_id_for_unit(unit_id)
    unit_ids = get_unit_ids_for_institution(institution_id) if institution_id else [unit_id]
    if not unit_ids:
        unit_ids = [unit_id]

    q = Opportunity.query.filter(Opportunity.unit_id.in_(unit_ids))
    if open_only:
        q = q.filter_by(status=OpportunityStatus.OPEN)
    if opp_type is not None:
        q = q.filter_by(opp_type=opp_type)
    return q.order_by(Opportunity.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )


def get_opportunity(opp_id: str, viewer_id: str, unit_id: str) -> Opportunity:
    """Return a single opportunity if the viewer is in the same institution."""
    from ..services.rbac_service import (  # noqa: PLC0415
        get_active_appointment_any_role,
        get_institution_id_for_unit,
        get_institution_id_for_user,
    )
    if get_active_appointment_any_role(viewer_id, unit_id) is None:
        viewer_inst = get_institution_id_for_user(viewer_id)
        unit_inst   = get_institution_id_for_unit(unit_id)
        if viewer_inst is None or unit_inst is None or viewer_inst != unit_inst:
            raise OpportunityError("You do not have access to this campus community.")

    opp = db.session.get(Opportunity, opp_id)
    if opp is None:
        raise OpportunityError("Opportunity not found.")
    opp_inst = get_institution_id_for_unit(opp.unit_id)
    caller_inst = get_institution_id_for_unit(unit_id)
    if opp_inst != caller_inst:
        raise OpportunityError("Opportunity not found.")
    return opp


# ── Opportunity Applications ──────────────────────────────────────────────────

class ApplicationError(Exception):
    """Raised for invalid opportunity application operations."""


def apply_to_opportunity(
    applicant_id: str,
    opp_id: str,
    unit_id: str,
    cover_note: Optional[str] = None,
) -> "OpportunityApplication":
    """
    Submit an in-app application for an opportunity.

    Rules:
      - Opportunity must be OPEN.
      - Deadline must not have passed (if set).
      - No duplicate application.
      - External-link opportunities should not use this function.
    """
    from ..models.activity import OpportunityApplication, ApplicationStatus  # noqa: PLC0415
    from ..services.rbac_service import get_active_appointment_any_role  # noqa: PLC0415

    if get_active_appointment_any_role(applicant_id, unit_id) is None:
        from ..services.rbac_service import get_institution_id_for_user, get_institution_id_for_unit  # noqa: PLC0415
        viewer_inst = get_institution_id_for_user(applicant_id)
        unit_inst   = get_institution_id_for_unit(unit_id)
        if viewer_inst is None or unit_inst is None or viewer_inst != unit_inst:
            raise ApplicationError("You do not have access to this campus community.")

    opp = db.session.get(Opportunity, opp_id)
    if opp is None:
        raise ApplicationError("Opportunity not found.")
    if opp.status != OpportunityStatus.OPEN:
        raise ApplicationError("This opportunity is not accepting applications.")

    if opp.deadline is not None:
        d = opp.deadline
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        if d < _now():
            raise ApplicationError("Application deadline has passed.")

    # Duplicate check
    existing = OpportunityApplication.query.filter_by(
        opportunity_id=opp_id, applicant_id=applicant_id,
    ).filter(
        OpportunityApplication.status.in_([
            ApplicationStatus.SUBMITTED,
            ApplicationStatus.UNDER_REVIEW,
            ApplicationStatus.SHORTLISTED,
            ApplicationStatus.ACCEPTED,
        ])
    ).first()
    if existing is not None:
        raise ApplicationError("You have already applied for this opportunity.")

    app_obj = OpportunityApplication(
        opportunity_id=opp_id,
        applicant_id=applicant_id,
        cover_note=cover_note.strip() if cover_note else None,
        status=ApplicationStatus.SUBMITTED,
    )
    db.session.add(app_obj)
    db.session.commit()
    return app_obj


def withdraw_application(applicant_id: str, app_id: str) -> None:
    """Withdraw an application (applicant only)."""
    from ..models.activity import OpportunityApplication, ApplicationStatus  # noqa: PLC0415

    app_obj = db.session.get(OpportunityApplication, app_id)
    if app_obj is None or app_obj.applicant_id != applicant_id:
        raise ApplicationError("Application not found.")
    if app_obj.status in (ApplicationStatus.WITHDRAWN, ApplicationStatus.REJECTED):
        raise ApplicationError("Application is already withdrawn or rejected.")
    app_obj.status = ApplicationStatus.WITHDRAWN
    db.session.commit()


def update_application_status(
    actor_id: str,
    app_id: str,
    unit_id: str,
    new_status: "ApplicationStatus",
) -> "OpportunityApplication":
    """
    Publisher updates an application's status.
    Allowed transitions: SUBMITTED→UNDER_REVIEW/ACCEPTED/REJECTED,
    UNDER_REVIEW→SHORTLISTED/ACCEPTED/REJECTED,
    SHORTLISTED→ACCEPTED/REJECTED.
    """
    from ..models.activity import OpportunityApplication, ApplicationStatus  # noqa: PLC0415

    app_obj = db.session.get(OpportunityApplication, app_id)
    if app_obj is None:
        raise ApplicationError("Application not found.")

    opp = db.session.get(Opportunity, app_obj.opportunity_id)
    if opp is None:
        raise ApplicationError("Opportunity not found.")
    if opp.author_id != actor_id:
        from ..services.rbac_service import get_active_appointment  # noqa: PLC0415
        if get_active_appointment(actor_id, "PRINCIPAL", unit_id) is None:
            raise ApplicationError("Only the publisher or Principal can update application status.")

    # Validate transition
    allowed = {
        ApplicationStatus.SUBMITTED:    {ApplicationStatus.UNDER_REVIEW, ApplicationStatus.ACCEPTED, ApplicationStatus.REJECTED},
        ApplicationStatus.UNDER_REVIEW: {ApplicationStatus.SHORTLISTED, ApplicationStatus.ACCEPTED, ApplicationStatus.REJECTED},
        ApplicationStatus.SHORTLISTED:  {ApplicationStatus.ACCEPTED, ApplicationStatus.REJECTED},
    }
    if new_status not in allowed.get(app_obj.status, set()):
        raise ApplicationError(
            f"Cannot transition from {app_obj.status.value} to {new_status.value}."
        )

    app_obj.status = new_status
    db.session.commit()
    return app_obj


def get_user_application(applicant_id: str, opp_id: str):
    """Return the user's application for an opportunity, or None."""
    from ..models.activity import OpportunityApplication  # noqa: PLC0415
    return OpportunityApplication.query.filter_by(
        opportunity_id=opp_id, applicant_id=applicant_id,
    ).first()


def get_opportunity_applications(
    actor_id: str,
    opp_id: str,
    unit_id: str,
    page: int = 1,
    per_page: int = 50,
):
    """Return paginated applications for an opportunity (publisher only)."""
    from ..models.activity import OpportunityApplication  # noqa: PLC0415
    opp = db.session.get(Opportunity, opp_id)
    if opp is None:
        raise ApplicationError("Opportunity not found.")
    if opp.author_id != actor_id:
        from ..services.rbac_service import get_active_appointment  # noqa: PLC0415
        if get_active_appointment(actor_id, "PRINCIPAL", unit_id) is None:
            raise ApplicationError("Only the publisher or Principal can view applications.")

    return OpportunityApplication.query.filter_by(
        opportunity_id=opp_id,
    ).order_by(OpportunityApplication.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )
