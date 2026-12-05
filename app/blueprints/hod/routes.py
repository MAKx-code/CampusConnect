"""
CampusConnect — app/blueprints/hod/routes.py

HOD (Head of Department) routes — department-scoped administration.

URL prefix: /hod/<unit_id>/<dept_id>

Every route requires:
  - Authenticated, ACTIVE user
  - Active HOD role_appointment for the given unit_id + dept_id

Routes
──────
GET  /hod/<unit_id>/<dept_id>/dashboard      — HOD overview
GET  /hod/<unit_id>/<dept_id>/registry       — department student registry
GET  /hod/<unit_id>/<dept_id>/faculty        — department faculty listing
GET  /hod/<unit_id>/<dept_id>/announcements  — HOD announcements
POST /hod/<unit_id>/<dept_id>/announcements/create   — publish dept announcement
GET  /hod/<unit_id>/<dept_id>/audit          — department audit log
"""

from __future__ import annotations

import io
import csv as csv_mod

from flask import render_template, request, redirect, url_for, flash, abort, Response
from flask_login import current_user, login_required

from . import hod_bp
from ...extensions import db
from ...models.institution import InstitutionalUnit, Department
from ...models.user import User, AccountStatus
from ...models.rbac import Role, RoleAppointment, AppointmentStatus
from ...models.registry import StudentRegistry, FacultyRegistry
from ...models.audit import AuditLog
from ...models.activity import Announcement, AnnouncementVisibility
from ...services.rbac_service import user_has_role, user_has_permission
from ...services import audit_service


def _get_dept_or_403(unit_id: str, dept_id: str):
    """Return (unit, dept) if the current user is HOD of that department, else 403."""
    unit = InstitutionalUnit.query.get_or_404(unit_id)
    dept = Department.query.get_or_404(dept_id)
    if dept.unit_id != unit_id:
        abort(404)
    # Must have active HOD appointment scoped to this unit AND this specific dept
    from ...models.rbac import Role, RoleAppointment, AppointmentStatus  # noqa: PLC0415
    from datetime import datetime, timezone  # noqa: PLC0415
    hod_role = Role.query.filter_by(name="HOD").first()
    if not hod_role:
        abort(403)
    appt = (
        RoleAppointment.query
        .filter(
            RoleAppointment.user_id       == current_user.id,
            RoleAppointment.unit_id       == unit_id,
            RoleAppointment.department_id == dept_id,
            RoleAppointment.role_id       == hod_role.id,
            RoleAppointment.status        == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
        )
        .first()
    )
    if appt is None:
        abort(403)
    return unit, dept


# ── Dashboard ─────────────────────────────────────────────────────────────────

@hod_bp.route("/<unit_id>/<dept_id>/dashboard")
@login_required
def dashboard(unit_id: str, dept_id: str):
    unit, dept = _get_dept_or_403(unit_id, dept_id)

    student_count = StudentRegistry.query.filter_by(
        unit_id=unit_id, department_id=dept_id,
    ).count()

    faculty_role = Role.query.filter_by(name="FACULTY").first()
    faculty_count = (
        RoleAppointment.query
        .filter(
            RoleAppointment.unit_id       == unit_id,
            RoleAppointment.department_id == dept_id,
            RoleAppointment.role_id       == (faculty_role.id if faculty_role else ""),
            RoleAppointment.status        == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
        )
        .count()
    ) if faculty_role else 0

    pending_faculty = (
        User.query
        .join(FacultyRegistry, FacultyRegistry.linked_user_id == User.id)
        .filter(
            FacultyRegistry.unit_id       == unit_id,
            FacultyRegistry.department_id == dept_id,
            User.account_status           == AccountStatus.PENDING_APPROVAL,
        )
        .all()
    )

    recent_audit = (
        AuditLog.query
        .filter_by(target_type="Department", target_id=dept_id)
        .order_by(AuditLog.created_at.desc())
        .limit(10)
        .all()
    )

    return render_template(
        "hod/dashboard.html",
        unit=unit,
        dept=dept,
        student_count=student_count,
        faculty_count=faculty_count,
        pending_faculty=pending_faculty,
        recent_audit=recent_audit,
    )


# ── Student registry (read-only view) ─────────────────────────────────────────

@hod_bp.route("/<unit_id>/<dept_id>/registry")
@login_required
def registry(unit_id: str, dept_id: str):
    unit, dept = _get_dept_or_403(unit_id, dept_id)

    if not user_has_permission(current_user.id, "HOD_VIEW_DEPARTMENT_REGISTRY", unit_id):
        abort(403)

    page     = request.args.get("page", 1, type=int)
    per_page = 30
    q_str    = request.args.get("q", "").strip()

    query = StudentRegistry.query.filter_by(unit_id=unit_id, department_id=dept_id)
    if q_str:
        query = query.filter(
            db.or_(
                StudentRegistry.name.ilike(f"%{q_str}%"),
                StudentRegistry.usn.ilike(f"%{q_str}%"),
            )
        )
    total    = query.count()
    students = query.order_by(StudentRegistry.name).offset((page - 1) * per_page).limit(per_page).all()

    return render_template(
        "hod/registry.html",
        unit=unit, dept=dept,
        students=students,
        total=total, page=page, per_page=per_page,
        q=q_str,
        pages=(total + per_page - 1) // per_page,
    )


@hod_bp.route("/<unit_id>/<dept_id>/registry/export")
@login_required
def export_registry(unit_id: str, dept_id: str):
    """CSV export of department student registry (requires HOD_EXPORT_DEPT_CSV)."""
    unit, dept = _get_dept_or_403(unit_id, dept_id)

    if not user_has_permission(current_user.id, "HOD_EXPORT_DEPT_CSV", unit_id):
        abort(403)

    students = StudentRegistry.query.filter_by(
        unit_id=unit_id, department_id=dept_id,
    ).order_by(StudentRegistry.name).all()

    buf = io.StringIO()
    writer = csv_mod.writer(buf)
    writer.writerow(["USN", "Name", "Email", "Programme", "Admission Year",
                     "Graduation Year", "Enrolment Status", "Linked Account"])
    for s in students:
        writer.writerow([
            s.usn, s.name, s.registered_email,
            s.programme or "", s.admission_year or "",
            s.expected_graduation_year or "",
            s.enrolment_status.value,
            "Yes" if s.linked_user_id else "No",
        ])

    audit_service.record(
        "HOD_REGISTRY_EXPORTED",
        actor_id    = current_user.id,
        target_type = "Department",
        target_id   = dept_id,
        metadata    = {"unit_id": unit_id, "count": len(students)},
    )
    db.session.commit()

    buf.seek(0)
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": (
                f"attachment; filename=dept_{dept_id[:8]}_students.csv"
            )
        },
    )


# ── Faculty listing ───────────────────────────────────────────────────────────

@hod_bp.route("/<unit_id>/<dept_id>/faculty")
@login_required
def faculty_list(unit_id: str, dept_id: str):
    unit, dept = _get_dept_or_403(unit_id, dept_id)

    faculty_role = Role.query.filter_by(name="FACULTY").first()
    appointments = (
        RoleAppointment.query
        .filter(
            RoleAppointment.unit_id       == unit_id,
            RoleAppointment.department_id == dept_id,
            RoleAppointment.role_id       == (faculty_role.id if faculty_role else ""),
            RoleAppointment.status        == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
        )
        .all()
    ) if faculty_role else []

    faculty_users = [
        User.query.get(a.user_id)
        for a in appointments
        if User.query.get(a.user_id) is not None
    ]

    pending = (
        User.query
        .join(FacultyRegistry, FacultyRegistry.linked_user_id == User.id)
        .filter(
            FacultyRegistry.unit_id       == unit_id,
            FacultyRegistry.department_id == dept_id,
            User.account_status           == AccountStatus.PENDING_APPROVAL,
        )
        .all()
    )

    return render_template(
        "hod/faculty.html",
        unit=unit, dept=dept,
        faculty_users=faculty_users,
        pending_faculty=pending,
    )


# ── HOD faculty approval (delegated) ─────────────────────────────────────────

@hod_bp.route("/<unit_id>/<dept_id>/faculty/<user_id>/approve", methods=["POST"])
@login_required
def approve_faculty(unit_id: str, dept_id: str, user_id: str):
    unit, dept = _get_dept_or_403(unit_id, dept_id)

    if not user_has_permission(current_user.id, "HOD_APPROVE_DEPT_FACULTY", unit_id):
        abort(403)

    faculty_user = User.query.get_or_404(user_id)
    if faculty_user.account_status != AccountStatus.PENDING_APPROVAL:
        flash("Account is not pending approval.", "warning")
        return redirect(url_for("hod.faculty_list", unit_id=unit_id, dept_id=dept_id))

    fac_reg = FacultyRegistry.query.filter_by(
        unit_id=unit_id, department_id=dept_id, linked_user_id=user_id,
    ).first()
    if not fac_reg:
        flash("No faculty registry record for this user in this department.", "danger")
        return redirect(url_for("hod.faculty_list", unit_id=unit_id, dept_id=dept_id))

    try:
        from ...services.rbac_service import create_appointment  # noqa: PLC0415
        faculty_user.account_status = AccountStatus.ACTIVE
        create_appointment(
            user_id      = faculty_user.id,
            role_name    = "FACULTY",
            unit_id      = unit_id,
            appointed_by = current_user.id,
            department_id= dept_id,
            evidence     = f"Approved by HOD {current_user.id}",
        )
        audit_service.record(
            "FACULTY_APPROVED_BY_HOD",
            actor_id    = current_user.id,
            target_type = "User",
            target_id   = faculty_user.id,
            metadata    = {"unit_id": unit_id, "dept_id": dept_id},
        )
        db.session.commit()
        flash(f"{faculty_user.display_name or faculty_user.email} approved.", "success")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error: {exc}", "danger")

    return redirect(url_for("hod.faculty_list", unit_id=unit_id, dept_id=dept_id))


# ── Announcements ─────────────────────────────────────────────────────────────

@hod_bp.route("/<unit_id>/<dept_id>/announcements")
@login_required
def announcements(unit_id: str, dept_id: str):
    unit, dept = _get_dept_or_403(unit_id, dept_id)

    items = (
        Announcement.query
        .filter_by(unit_id=unit_id, department_id=dept_id)
        .order_by(Announcement.published_at.desc())
        .limit(50)
        .all()
    )

    return render_template(
        "hod/announcements.html",
        unit=unit, dept=dept, announcements=items,
    )


@hod_bp.route("/<unit_id>/<dept_id>/announcements/create", methods=["POST"])
@login_required
def create_announcement(unit_id: str, dept_id: str):
    unit, dept = _get_dept_or_403(unit_id, dept_id)

    if not user_has_permission(current_user.id, "HOD_PUBLISH_DEPT_ANNOUNCEMENT", unit_id):
        abort(403)

    title = request.form.get("title", "").strip()
    body  = request.form.get("body", "").strip()

    if not title or not body:
        flash("Title and body are required.", "danger")
        return redirect(url_for("hod.announcements", unit_id=unit_id, dept_id=dept_id))

    from datetime import datetime, timezone  # noqa: PLC0415
    ann = Announcement(
        unit_id      = unit_id,
        department_id= dept_id,
        author_id    = current_user.id,
        title        = title,
        body         = body,
        visibility   = AnnouncementVisibility.DEPARTMENT,
        published_at = datetime.now(timezone.utc),
    )
    db.session.add(ann)
    audit_service.record(
        "HOD_ANNOUNCEMENT_PUBLISHED",
        actor_id    = current_user.id,
        target_type = "Announcement",
        target_id   = ann.id,
        metadata    = {"dept_id": dept_id},
    )
    db.session.commit()
    flash("Announcement published.", "success")
    return redirect(url_for("hod.announcements", unit_id=unit_id, dept_id=dept_id))


# ── Audit log ─────────────────────────────────────────────────────────────────

@hod_bp.route("/<unit_id>/<dept_id>/audit")
@login_required
def audit_log(unit_id: str, dept_id: str):
    unit, dept = _get_dept_or_403(unit_id, dept_id)

    page     = request.args.get("page", 1, type=int)
    per_page = 30

    query = AuditLog.query.filter_by(target_type="Department", target_id=dept_id)
    total = query.count()
    logs  = query.order_by(AuditLog.created_at.desc()).offset((page - 1) * per_page).limit(per_page).all()

    return render_template(
        "hod/audit.html",
        unit=unit, dept=dept,
        logs=logs, total=total,
        page=page, per_page=per_page,
        pages=(total + per_page - 1) // per_page,
    )
