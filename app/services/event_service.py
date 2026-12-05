"""
CampusConnect — app/services/event_service.py

Milestone 8: Event business logic.

Publishing rules:
  - Principal and HOD may create/edit events for their unit.
  - Faculty may also create events (FACULTY_MANAGE_EVENTS is implicit here;
    the plan grants event management to Principal; for M8 we also allow faculty
    to create events as it's a collaboration feature).
  - Students may only view events.

Status transitions:
  DRAFT → PUBLISHED → CANCELLED | COMPLETED
  DRAFT → CANCELLED
  PUBLISHED → COMPLETED (only after event_date has passed, or manually)
  Any → CANCELLED (by organiser or Principal)
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from ..extensions import db
from ..models.activity import Event, EventStatus


# ── Errors ────────────────────────────────────────────────────────────────────

class EventError(Exception):
    """Raised for invalid event operations."""


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _assert_can_manage(user_id: str, unit_id: str) -> None:
    """Raise EventError if user cannot manage events (must be faculty-type or principal)."""
    from ..services.rbac_service import get_active_appointment_any_role, get_active_appointment  # noqa: PLC0415
    # Must have some active role
    if get_active_appointment_any_role(user_id, unit_id) is None:
        raise EventError("You do not have an active campus membership in this unit.")
    # Must NOT be a plain student
    student_appt = get_active_appointment(user_id, "STUDENT", unit_id)
    if student_appt is not None:
        # Check if they have any non-student role too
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
            raise EventError("Only faculty or administrative staff can manage events.")


# ── CRUD ──────────────────────────────────────────────────────────────────────

def create_event(
    organiser_id: str,
    unit_id: str,
    title: str,
    event_date: datetime,
    description: Optional[str] = None,
    venue: Optional[str] = None,
    registration_deadline: Optional[datetime] = None,
    eligibility: Optional[str] = None,
    registration_link: Optional[str] = None,
    department_id: Optional[str] = None,
    registration_mode: Optional["RegistrationMode"] = None,
    capacity: Optional[int] = None,
    publish: bool = True,
) -> Event:
    """Create a new event."""
    _assert_can_manage(organiser_id, unit_id)

    title = title.strip()
    if not title or len(title) > 200:
        raise EventError("Title must be between 1 and 200 characters.")

    # Ensure event_date is timezone-aware
    if event_date.tzinfo is None:
        event_date = event_date.replace(tzinfo=timezone.utc)
    if event_date < _now():
        raise EventError("Event date must be in the future.")

    if registration_deadline is not None:
        if registration_deadline.tzinfo is None:
            registration_deadline = registration_deadline.replace(tzinfo=timezone.utc)
        if registration_deadline > event_date:
            raise EventError("Registration deadline must be before the event date.")

    from ..models.activity import RegistrationMode  # noqa: PLC0415
    event = Event(
        unit_id=unit_id,
        organiser_id=organiser_id,
        department_id=department_id,
        title=title,
        description=description.strip() if description else None,
        venue=venue.strip() if venue else None,
        event_date=event_date,
        registration_deadline=registration_deadline,
        eligibility=eligibility.strip() if eligibility else None,
        registration_link=registration_link.strip() if registration_link else None,
        registration_mode=registration_mode or RegistrationMode.DIRECT,
        capacity=capacity,
        status=EventStatus.PUBLISHED if publish else EventStatus.DRAFT,
    )
    db.session.add(event)
    db.session.commit()
    return event


def update_event(
    editor_id: str,
    event_id: str,
    unit_id: str,
    **kwargs,
) -> Event:
    """
    Update an event.  Only the organiser or a Principal may update.
    kwargs may include: title, description, venue, event_date,
    registration_deadline, eligibility, registration_link, status.
    """
    event = db.session.get(Event, event_id)
    if event is None or event.unit_id != unit_id:
        raise EventError("Event not found.")

    from ..services.rbac_service import get_active_appointment  # noqa: PLC0415
    is_principal = get_active_appointment(editor_id, "PRINCIPAL", unit_id) is not None
    if event.organiser_id != editor_id and not is_principal:
        raise EventError("Only the organiser or Principal can edit this event.")

    if event.status == EventStatus.CANCELLED:
        raise EventError("Cannot edit a cancelled event.")

    for field in ("title", "description", "venue", "eligibility", "registration_link"):
        if field in kwargs and kwargs[field] is not None:
            val = kwargs[field].strip() if isinstance(kwargs[field], str) else kwargs[field]
            setattr(event, field, val or None)

    if "title" in kwargs and kwargs["title"] is not None:
        t = kwargs["title"].strip()
        if not t or len(t) > 200:
            raise EventError("Title must be between 1 and 200 characters.")
        event.title = t

    if "event_date" in kwargs and kwargs["event_date"] is not None:
        ed = kwargs["event_date"]
        if ed.tzinfo is None:
            ed = ed.replace(tzinfo=timezone.utc)
        event.event_date = ed

    if "registration_deadline" in kwargs:
        rd = kwargs["registration_deadline"]
        if rd is not None:
            if rd.tzinfo is None:
                rd = rd.replace(tzinfo=timezone.utc)
        event.registration_deadline = rd

    if "status" in kwargs and kwargs["status"] is not None:
        new_status = kwargs["status"]
        _validate_status_transition(event.status, new_status)
        event.status = new_status

    db.session.commit()
    return event


def _validate_status_transition(current: EventStatus, new: EventStatus) -> None:
    """Raise EventError for invalid status transitions."""
    allowed = {
        EventStatus.DRAFT:      {EventStatus.PUBLISHED, EventStatus.CANCELLED},
        EventStatus.PUBLISHED:  {EventStatus.CANCELLED, EventStatus.COMPLETED},
        EventStatus.CANCELLED:  set(),  # terminal
        EventStatus.COMPLETED:  set(),  # terminal
    }
    if new not in allowed.get(current, set()):
        raise EventError(
            f"Cannot transition from {current.value} to {new.value}."
        )


def delete_event(actor_id: str, event_id: str, unit_id: str) -> None:
    """Delete a DRAFT event. Only organisers or Principals may delete."""
    event = db.session.get(Event, event_id)
    if event is None or event.unit_id != unit_id:
        raise EventError("Event not found.")

    from ..services.rbac_service import get_active_appointment  # noqa: PLC0415
    is_principal = get_active_appointment(actor_id, "PRINCIPAL", unit_id) is not None
    if event.organiser_id != actor_id and not is_principal:
        raise EventError("Only the organiser or Principal can delete this event.")

    if event.status not in (EventStatus.DRAFT, EventStatus.CANCELLED):
        raise EventError("Only draft or cancelled events can be deleted. Cancel it first.")

    db.session.delete(event)
    db.session.commit()


def get_events(
    viewer_id: str,
    unit_id: str,
    upcoming_only: bool = True,
    page: int = 1,
    per_page: int = 20,
):
    """Return paginated published events for the institution (all units)."""
    from ..services.rbac_service import (  # noqa: PLC0415
        get_active_appointment_any_role,
        get_institution_id_for_unit,
        get_unit_ids_for_institution,
    )
    if get_active_appointment_any_role(viewer_id, unit_id) is None:
        # Try institution-level access
        from ..services.rbac_service import get_institution_id_for_user  # noqa: PLC0415
        viewer_inst = get_institution_id_for_user(viewer_id)
        unit_inst   = get_institution_id_for_unit(unit_id)
        if viewer_inst is None or unit_inst is None or viewer_inst != unit_inst:
            raise EventError("You do not have access to this campus community.")

    institution_id = get_institution_id_for_unit(unit_id)
    if institution_id:
        unit_ids = get_unit_ids_for_institution(institution_id)
    else:
        unit_ids = [unit_id]
    if not unit_ids:
        unit_ids = [unit_id]

    q = Event.query.filter(
        Event.unit_id.in_(unit_ids),
        Event.status == EventStatus.PUBLISHED,
    )
    if upcoming_only:
        q = q.filter(Event.event_date >= _now())
    return q.order_by(Event.event_date.asc()).paginate(
        page=page, per_page=per_page, error_out=False
    )


def get_event(event_id: str, viewer_id: str, unit_id: str) -> Event:
    """Return a single event if the viewer is in the same institution."""
    from ..services.rbac_service import (  # noqa: PLC0415
        get_active_appointment_any_role,
        get_institution_id_for_unit,
        get_institution_id_for_user,
    )
    if get_active_appointment_any_role(viewer_id, unit_id) is None:
        viewer_inst = get_institution_id_for_user(viewer_id)
        unit_inst   = get_institution_id_for_unit(unit_id)
        if viewer_inst is None or unit_inst is None or viewer_inst != unit_inst:
            raise EventError("You do not have access to this campus community.")

    event = db.session.get(Event, event_id)
    if event is None:
        raise EventError("Event not found.")
    # Cross-institution check
    event_inst = get_institution_id_for_unit(event.unit_id)
    caller_inst = get_institution_id_for_unit(unit_id)
    if event_inst != caller_inst:
        raise EventError("Event not found.")
    return event


# ── Event Registration ────────────────────────────────────────────────────────

class RegistrationError(Exception):
    """Raised for invalid event registration operations."""


def register_for_event(user_id: str, event_id: str, unit_id: str) -> "EventRegistration":
    """
    Register user for an event.

    Rules:
      - Event must be PUBLISHED.
      - Registration deadline must not have passed (if set).
      - No duplicate registration.
      - Capacity must not be exceeded (if set).
      - Returns EventRegistration with status REGISTERED (DIRECT) or PENDING (APPROVAL).
    """
    from ..models.activity import EventRegistration, RegistrationStatus  # noqa: PLC0415
    from ..services.rbac_service import get_active_appointment_any_role  # noqa: PLC0415

    # Viewer must be in the same institution
    if get_active_appointment_any_role(user_id, unit_id) is None:
        from ..services.rbac_service import get_institution_id_for_user, get_institution_id_for_unit  # noqa: PLC0415
        viewer_inst = get_institution_id_for_user(user_id)
        unit_inst   = get_institution_id_for_unit(unit_id)
        if viewer_inst is None or unit_inst is None or viewer_inst != unit_inst:
            raise RegistrationError("You do not have access to this campus community.")

    event = db.session.get(Event, event_id)
    if event is None:
        raise RegistrationError("Event not found.")
    if event.status != EventStatus.PUBLISHED:
        raise RegistrationError("This event is not accepting registrations.")

    now = _now()
    if event.registration_deadline is not None:
        rd = event.registration_deadline
        if rd.tzinfo is None:
            rd = rd.replace(tzinfo=timezone.utc)
        if rd < now:
            raise RegistrationError("Registration deadline has passed.")

    # --- Full duplicate check (all statuses) ---
    # We must check for ANY existing row, not just active ones.
    # CANCELLED/REJECTED rows still occupy the unique constraint slot.
    existing = EventRegistration.query.filter_by(
        event_id=event_id, registrant_id=user_id,
    ).first()

    if existing is not None:
        # Active registration — cannot register again
        if existing.status in (
            RegistrationStatus.REGISTERED,
            RegistrationStatus.PENDING,
            RegistrationStatus.APPROVED,
        ):
            raise RegistrationError("You are already registered for this event.")

        # REJECTED — organiser explicitly declined; re-registration not permitted
        if existing.status == RegistrationStatus.REJECTED:
            raise RegistrationError(
                "Your registration was declined by the organiser. "
                "Please contact the event organiser if you believe this was in error."
            )

        # CANCELLED — reactivate the existing row to avoid violating the
        # UNIQUE constraint on (event_id, registrant_id).
        # This preserves the existing primary key and audit trail.

    # Capacity check (count active registrations)
    if event.capacity is not None:
        active_count = EventRegistration.query.filter_by(event_id=event_id).filter(
            EventRegistration.status.in_([
                RegistrationStatus.REGISTERED,
                RegistrationStatus.PENDING,
                RegistrationStatus.APPROVED,
            ])
        ).count()
        if active_count >= event.capacity:
            raise RegistrationError("This event has reached its capacity.")

    from ..models.activity import RegistrationMode  # noqa: PLC0415
    new_status = (
        RegistrationStatus.PENDING
        if event.registration_mode == RegistrationMode.APPROVAL
        else RegistrationStatus.REGISTERED
    )

    if existing is not None:
        # Reactivate: update the existing CANCELLED row to new_status
        existing.status = new_status
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise RegistrationError(
                "Registration could not be completed. Please try again."
            )
        return existing

    # New registration — INSERT
    reg = EventRegistration(
        event_id=event_id,
        registrant_id=user_id,
        status=new_status,
    )
    db.session.add(reg)
    try:
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        # Catch concurrent duplicate INSERT (race condition safety net)
        from sqlalchemy.exc import IntegrityError  # noqa: PLC0415
        if isinstance(exc, IntegrityError):
            raise RegistrationError(
                "You are already registered for this event."
            ) from exc
        raise
    return reg


def cancel_registration(user_id: str, event_id: str, unit_id: str) -> None:
    """Cancel the user's own registration for an event."""
    from ..models.activity import EventRegistration, RegistrationStatus  # noqa: PLC0415

    reg = EventRegistration.query.filter_by(
        event_id=event_id, registrant_id=user_id,
    ).first()
    if reg is None:
        raise RegistrationError("No registration found.")
    if reg.status == RegistrationStatus.CANCELLED:
        raise RegistrationError("Already cancelled.")

    reg.status = RegistrationStatus.CANCELLED
    db.session.commit()


def approve_registration(actor_id: str, reg_id: str, unit_id: str) -> None:
    """Organiser approves a pending registration."""
    from ..models.activity import EventRegistration, RegistrationStatus  # noqa: PLC0415

    reg = EventRegistration.query.get(reg_id)
    if reg is None:
        raise RegistrationError("Registration not found.")

    event = db.session.get(Event, reg.event_id)
    if event is None or event.organiser_id != actor_id:
        raise RegistrationError("Only the event organiser can approve registrations.")

    if reg.status != RegistrationStatus.PENDING:
        raise RegistrationError("Registration is not pending approval.")

    reg.status = RegistrationStatus.APPROVED
    db.session.commit()


def reject_registration(actor_id: str, reg_id: str, unit_id: str) -> None:
    """Organiser rejects a pending registration."""
    from ..models.activity import EventRegistration, RegistrationStatus  # noqa: PLC0415

    reg = EventRegistration.query.get(reg_id)
    if reg is None:
        raise RegistrationError("Registration not found.")

    event = db.session.get(Event, reg.event_id)
    if event is None or event.organiser_id != actor_id:
        raise RegistrationError("Only the event organiser can reject registrations.")

    if reg.status not in (RegistrationStatus.PENDING,):
        raise RegistrationError("Registration is not pending approval.")

    reg.status = RegistrationStatus.REJECTED
    db.session.commit()


def get_user_registration(user_id: str, event_id: str):
    """Return the user's EventRegistration for an event, or None."""
    from ..models.activity import EventRegistration  # noqa: PLC0415
    return EventRegistration.query.filter_by(
        event_id=event_id, registrant_id=user_id,
    ).first()


def get_event_registrations(
    actor_id: str,
    event_id: str,
    unit_id: str,
    page: int = 1,
    per_page: int = 50,
):
    """Return paginated registrations for an event (organiser only)."""
    from ..models.activity import EventRegistration  # noqa: PLC0415
    event = db.session.get(Event, event_id)
    if event is None:
        raise RegistrationError("Event not found.")
    if event.organiser_id != actor_id:
        from ..services.rbac_service import get_active_appointment  # noqa: PLC0415
        if get_active_appointment(actor_id, "PRINCIPAL", unit_id) is None:
            raise RegistrationError("Only the organiser or Principal can view registrations.")

    return EventRegistration.query.filter_by(event_id=event_id).order_by(
        EventRegistration.created_at.desc()
    ).paginate(page=page, per_page=per_page, error_out=False)
