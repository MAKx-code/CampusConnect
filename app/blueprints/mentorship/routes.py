"""
CampusConnect — app/blueprints/mentorship/routes.py

Mentorship routes.

GET  /mentorship/<unit_id>/                           — student: my requests; faculty: incoming
POST /mentorship/<unit_id>/request/<faculty_id>       — student sends request
POST /mentorship/<unit_id>/<req_id>/accept            — faculty accepts
POST /mentorship/<unit_id>/<req_id>/reject            — faculty rejects
POST /mentorship/<unit_id>/<req_id>/withdraw          — student withdraws
"""

from __future__ import annotations

from flask import render_template, redirect, url_for, request, flash, abort
from flask_login import current_user

from . import mentorship_bp
from ...services.rbac_service import (
    require_active_user, get_active_appointment_any_role, get_active_appointment,
)
from ...services import mentorship_service as ms


def _assert_in_unit(unit_id: str) -> None:
    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)


def _is_student(unit_id: str) -> bool:
    return get_active_appointment(current_user.id, "STUDENT", unit_id) is not None


def _is_faculty(unit_id: str) -> bool:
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
            Role.name.in_(["FACULTY", "HOD", "PRINCIPAL"]),
        )
        .filter(
            (RoleAppointment.effective_until.is_(None))
            | (RoleAppointment.effective_until > now)
        )
        .first()
    )
    return result is not None


def _get_display_name(user_id: str) -> str:
    from ...models.profile import StudentProfile, FacultyProfile  # noqa: PLC0415
    sp = StudentProfile.query.filter_by(user_id=user_id).first()
    if sp and sp.display_name:
        return sp.display_name
    fp = FacultyProfile.query.filter_by(user_id=user_id).first()
    if fp and fp.display_name:
        return fp.display_name
    return user_id[:8]


@mentorship_bp.route("/<unit_id>/")
@require_active_user
def dashboard(unit_id: str):
    _assert_in_unit(unit_id)

    is_student_view = _is_student(unit_id)
    is_faculty_view = _is_faculty(unit_id)

    student_requests = []
    incoming_requests = []
    accepted_mentorships = []

    if is_student_view:
        student_requests = ms.get_my_mentorship_requests(current_user.id, unit_id)

    if is_faculty_view:
        incoming_requests = ms.get_incoming_requests(current_user.id, unit_id)
        accepted_mentorships = ms.get_accepted_mentorships(current_user.id, unit_id)

    # Enrich with display names
    def _enrich(reqs):
        return [
            {
                "req": r,
                "student_name": _get_display_name(r.student_id),
                "faculty_name": _get_display_name(r.faculty_id),
            }
            for r in reqs
        ]

    return render_template(
        "mentorship/dashboard.html",
        unit_id=unit_id,
        is_student=is_student_view,
        is_faculty=is_faculty_view,
        student_requests=_enrich(student_requests),
        incoming_requests=_enrich(incoming_requests),
        accepted_mentorships=_enrich(accepted_mentorships),
    )


@mentorship_bp.route("/<unit_id>/request/<faculty_id>", methods=["POST"])
@require_active_user
def send_request(unit_id: str, faculty_id: str):
    _assert_in_unit(unit_id)
    if not _is_student(unit_id):
        flash("Only students can send mentorship requests.", "danger")
        return redirect(url_for("mentorship.dashboard", unit_id=unit_id))

    message = request.form.get("message", "").strip()
    try:
        ms.send_request(
            student_id=current_user.id,
            faculty_id=faculty_id,
            unit_id=unit_id,
            message=message or None,
        )
        flash("Mentorship request sent.", "success")
    except ms.MentorshipError as exc:
        flash(str(exc), "danger")

    # Try to redirect back to faculty profile if referrer set
    return redirect(url_for("mentorship.dashboard", unit_id=unit_id))


@mentorship_bp.route("/<unit_id>/<req_id>/accept", methods=["POST"])
@require_active_user
def accept(unit_id: str, req_id: str):
    _assert_in_unit(unit_id)
    try:
        ms.accept_request(current_user.id, req_id, unit_id)
        flash("Mentorship request accepted.", "success")
    except ms.MentorshipError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("mentorship.dashboard", unit_id=unit_id))


@mentorship_bp.route("/<unit_id>/<req_id>/reject", methods=["POST"])
@require_active_user
def reject(unit_id: str, req_id: str):
    _assert_in_unit(unit_id)
    try:
        ms.reject_request(current_user.id, req_id, unit_id)
        flash("Request declined.", "info")
    except ms.MentorshipError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("mentorship.dashboard", unit_id=unit_id))


@mentorship_bp.route("/<unit_id>/<req_id>/withdraw", methods=["POST"])
@require_active_user
def withdraw(unit_id: str, req_id: str):
    _assert_in_unit(unit_id)
    try:
        ms.withdraw_request(current_user.id, req_id, unit_id)
        flash("Mentorship request withdrawn.", "info")
    except ms.MentorshipError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("mentorship.dashboard", unit_id=unit_id))
