"""
CampusConnect — app/blueprints/events/routes.py

Event routes.

GET  /events/<unit_id>/                   — list upcoming events
GET  /events/<unit_id>/<event_id>         — event detail
GET  /events/<unit_id>/create             — create form (staff only)
POST /events/<unit_id>/create             — submit create
POST /events/<unit_id>/<event_id>/edit    — edit
POST /events/<unit_id>/<event_id>/cancel  — cancel
POST /events/<unit_id>/<event_id>/delete  — delete (draft/cancelled only)
"""

from __future__ import annotations

from datetime import datetime, timezone

from flask import render_template, redirect, url_for, request, flash, abort
from flask_login import current_user

from . import events_bp
from ...services.rbac_service import (
    require_active_user, get_active_appointment_any_role, get_active_appointment,
)
from ...services import event_service as es
from ...models.activity import EventStatus


def _assert_in_unit(unit_id: str) -> None:
    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)


def _can_manage(unit_id: str) -> bool:
    """True if the current user can manage events (non-student role)."""
    from ...models.rbac import RoleAppointment, AppointmentStatus, Role  # noqa: PLC0415
    from ...extensions import db  # noqa: PLC0415
    from datetime import datetime, timezone  # noqa: PLC0415
    now = datetime.now(timezone.utc)
    result = (
        db.session.query(RoleAppointment)
        .join(Role, RoleAppointment.role_id == Role.id)
        .filter(
            RoleAppointment.user_id == current_user.id,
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
    return result is not None


def _parse_dt(val: str) -> datetime | None:
    if not val:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(val, fmt)
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


@events_bp.route("/<unit_id>/")
@require_active_user
def list_events(unit_id: str):
    _assert_in_unit(unit_id)
    page = request.args.get("page", 1, type=int)
    upcoming_only = request.args.get("upcoming", "1") == "1"
    try:
        pagination = es.get_events(current_user.id, unit_id,
                                   upcoming_only=upcoming_only, page=page)
    except es.EventError as exc:
        flash(str(exc), "danger")
        pagination = None

    return render_template(
        "events/list.html",
        unit_id=unit_id,
        pagination=pagination,
        upcoming_only=upcoming_only,
        can_manage=_can_manage(unit_id),
    )


def _as_utc(dt):
    """
    Normalise a datetime to UTC-aware regardless of source.

    - None  → None
    - Naive → interpreted as UTC (SQLite behaviour).
    - Aware → converted to UTC (PostgreSQL behaviour).
    """
    from datetime import timezone  # noqa: PLC0415
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@events_bp.route("/<unit_id>/<event_id>")
@require_active_user
def detail(unit_id: str, event_id: str):
    _assert_in_unit(unit_id)
    try:
        event = es.get_event(event_id, current_user.id, unit_id)
    except es.EventError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("events.list_events", unit_id=unit_id))

    is_organiser = event.organiser_id == current_user.id
    is_principal = get_active_appointment(current_user.id, "PRINCIPAL", unit_id) is not None
    can_edit = is_organiser or is_principal

    # User's own registration status
    user_registration = es.get_user_registration(current_user.id, event.id)

    # Registration counts
    from ...models.activity import EventRegistration, RegistrationStatus  # noqa: PLC0415
    reg_count = EventRegistration.query.filter_by(event_id=event.id).filter(
        EventRegistration.status.in_([
            RegistrationStatus.REGISTERED, RegistrationStatus.APPROVED,
        ])
    ).count()

    from datetime import datetime, timezone  # noqa: PLC0415
    _now_utc = datetime.now(timezone.utc)
    # Compute registration deadline expiry in Python — portable across SQLite
    # (naive UTC) and PostgreSQL (aware UTC).
    reg_dl_utc = _as_utc(event.registration_deadline)
    reg_deadline_expired: bool = reg_dl_utc is not None and reg_dl_utc < _now_utc

    return render_template(
        "events/detail.html",
        unit_id=unit_id,
        event=event,
        can_edit=can_edit,
        user_registration=user_registration,
        reg_count=reg_count,
        reg_deadline_expired=reg_deadline_expired,
    )


@events_bp.route("/<unit_id>/create", methods=["GET", "POST"])
@require_active_user
def create(unit_id: str):
    _assert_in_unit(unit_id)
    if not _can_manage(unit_id):
        flash("Only faculty or staff can create events.", "danger")
        return redirect(url_for("events.list_events", unit_id=unit_id))

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        venue = request.form.get("venue", "").strip()
        event_date_str = request.form.get("event_date", "")
        reg_deadline_str = request.form.get("registration_deadline", "")
        eligibility = request.form.get("eligibility", "").strip()
        reg_link = request.form.get("registration_link", "").strip()
        publish = request.form.get("publish") == "on"

        event_date = _parse_dt(event_date_str)
        reg_deadline = _parse_dt(reg_deadline_str) if reg_deadline_str else None

        if event_date is None:
            flash("Please provide a valid event date.", "danger")
            return render_template("events/create.html", unit_id=unit_id)

        try:
            event = es.create_event(
                organiser_id=current_user.id,
                unit_id=unit_id,
                title=title,
                event_date=event_date,
                description=description or None,
                venue=venue or None,
                registration_deadline=reg_deadline,
                eligibility=eligibility or None,
                registration_link=reg_link or None,
                publish=publish,
            )
            flash(f"Event '{event.title}' created.", "success")
            return redirect(url_for("events.detail", unit_id=unit_id, event_id=event.id))
        except es.EventError as exc:
            flash(str(exc), "danger")

    return render_template("events/create.html", unit_id=unit_id)


@events_bp.route("/<unit_id>/<event_id>/edit", methods=["POST"])
@require_active_user
def edit(unit_id: str, event_id: str):
    _assert_in_unit(unit_id)
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    venue = request.form.get("venue", "").strip()
    event_date_str = request.form.get("event_date", "")
    reg_deadline_str = request.form.get("registration_deadline", "")
    eligibility = request.form.get("eligibility", "").strip()
    reg_link = request.form.get("registration_link", "").strip()

    kwargs = {
        "title": title or None,
        "description": description or None,
        "venue": venue or None,
        "eligibility": eligibility or None,
        "registration_link": reg_link or None,
    }
    if event_date_str:
        kwargs["event_date"] = _parse_dt(event_date_str)
    if reg_deadline_str:
        kwargs["registration_deadline"] = _parse_dt(reg_deadline_str)

    try:
        es.update_event(current_user.id, event_id, unit_id, **kwargs)
        flash("Event updated.", "success")
    except es.EventError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("events.detail", unit_id=unit_id, event_id=event_id))


@events_bp.route("/<unit_id>/<event_id>/cancel", methods=["POST"])
@require_active_user
def cancel(unit_id: str, event_id: str):
    _assert_in_unit(unit_id)
    try:
        es.update_event(current_user.id, event_id, unit_id, status=EventStatus.CANCELLED)
        flash("Event cancelled.", "info")
    except es.EventError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("events.detail", unit_id=unit_id, event_id=event_id))


@events_bp.route("/<unit_id>/<event_id>/delete", methods=["POST"])
@require_active_user
def delete(unit_id: str, event_id: str):
    _assert_in_unit(unit_id)
    try:
        es.delete_event(current_user.id, event_id, unit_id)
        flash("Event deleted.", "info")
    except es.EventError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("events.list_events", unit_id=unit_id))


@events_bp.route("/<unit_id>/<event_id>/register", methods=["POST"])
@require_active_user
def register(unit_id: str, event_id: str):
    """Register the current user for an event."""
    _assert_in_unit(unit_id)
    try:
        es.register_for_event(current_user.id, event_id, unit_id)
        flash("Successfully registered for the event.", "success")
    except (es.EventError, es.RegistrationError) as exc:
        flash(str(exc), "danger")
    return redirect(url_for("events.detail", unit_id=unit_id, event_id=event_id))


@events_bp.route("/<unit_id>/<event_id>/unregister", methods=["POST"])
@require_active_user
def unregister(unit_id: str, event_id: str):
    """Cancel the current user's registration for an event."""
    _assert_in_unit(unit_id)
    try:
        es.cancel_registration(current_user.id, event_id, unit_id)
        flash("Your registration has been cancelled.", "info")
    except (es.EventError, es.RegistrationError) as exc:
        flash(str(exc), "danger")
    return redirect(url_for("events.detail", unit_id=unit_id, event_id=event_id))


@events_bp.route("/<unit_id>/<event_id>/registrations")
@require_active_user
def registrations(unit_id: str, event_id: str):
    """View registrations for an event (organiser/Principal only)."""
    _assert_in_unit(unit_id)
    try:
        page = request.args.get("page", 1, type=int)
        pagination = es.get_event_registrations(current_user.id, event_id, unit_id, page=page)
        event = es.get_event(event_id, current_user.id, unit_id)
    except (es.EventError, es.RegistrationError) as exc:
        flash(str(exc), "danger")
        return redirect(url_for("events.list_events", unit_id=unit_id))
    return render_template(
        "events/registrations.html",
        unit_id=unit_id,
        event=event,
        pagination=pagination,
    )


@events_bp.route("/<unit_id>/<event_id>/registrations/<reg_id>/approve", methods=["POST"])
@require_active_user
def approve_registration(unit_id: str, event_id: str, reg_id: str):
    """Organiser approves a pending registration."""
    _assert_in_unit(unit_id)
    try:
        es.approve_registration(current_user.id, reg_id, unit_id)
        flash("Registration approved.", "success")
    except (es.EventError, es.RegistrationError) as exc:
        flash(str(exc), "danger")
    return redirect(url_for("events.registrations", unit_id=unit_id, event_id=event_id))


@events_bp.route("/<unit_id>/<event_id>/registrations/<reg_id>/reject", methods=["POST"])
@require_active_user
def reject_registration(unit_id: str, event_id: str, reg_id: str):
    """Organiser rejects a pending registration."""
    _assert_in_unit(unit_id)
    try:
        es.reject_registration(current_user.id, reg_id, unit_id)
        flash("Registration rejected.", "info")
    except (es.EventError, es.RegistrationError) as exc:
        flash(str(exc), "danger")
    return redirect(url_for("events.registrations", unit_id=unit_id, event_id=event_id))
