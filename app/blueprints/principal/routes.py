"""
CampusConnect — app/blueprints/principal/routes.py

Principal routes — institution-scoped administration.

URL prefix: /principal/<unit_id>

Every route requires:
  - Authenticated, ACTIVE user
  - Active PRINCIPAL role_appointment at the given unit_id

Routes
──────
GET  /principal/<unit_id>/dashboard           — overview dashboard
GET  /principal/<unit_id>/faculty-approvals   — pending faculty approval queue
POST /principal/<unit_id>/faculty-approvals/<user_id>/approve  — approve faculty
POST /principal/<unit_id>/faculty-approvals/<user_id>/reject   — reject faculty
GET  /principal/<unit_id>/hod-appointments    — HOD appointment management
POST /principal/<unit_id>/hod-appointments/invite              — invite HOD candidate
POST /principal/<unit_id>/hod-appointments/<appt_id>/revoke    — revoke HOD appointment
GET  /principal/<unit_id>/delegation          — delegation management
POST /principal/<unit_id>/delegation/<appt_id>/grant           — grant HOD permission
POST /principal/<unit_id>/delegation/<appt_id>/revoke-perm     — revoke HOD permission
"""

from __future__ import annotations

from flask import render_template, request, redirect, url_for, flash, abort, Response
from flask_login import current_user, login_required

from . import principal_bp
from ...extensions import db
from ...models.institution import InstitutionalUnit, Department
from ...models.user import User, AccountStatus
from ...models.registry import FacultyRegistry, EmploymentStatus
from ...models.rbac import (
    Role, RoleAppointment, AppointmentStatus, AppointmentPermissionGrant,
)
from ...models.principal_invitation import PrincipalInvitation, InvitationStatus
from ...models.audit import AuditLog
from ...services.rbac_service import (
    require_role,
    user_has_role,
    user_has_permission,
    create_appointment,
    revoke_appointment,
    grant_hod_permission,
    revoke_hod_permission,
    get_active_appointment,
    DELEGATION_ALLOWLIST,
    DelegationError,
    RBACError,
)
from ...services import audit_service
from ...services import institution_service


def _get_unit_or_403(unit_id: str) -> InstitutionalUnit:
    """Return the unit if the current user is a Principal there, else abort."""
    unit = InstitutionalUnit.query.get_or_404(unit_id)
    if not user_has_role(current_user.id, "PRINCIPAL", unit_id):
        abort(403)
    return unit


# ── Dashboard ──────────────────────────────────────────────────────────────────

@principal_bp.route("/<unit_id>/dashboard")
@login_required
def dashboard(unit_id: str):
    unit = _get_unit_or_403(unit_id)

    # Faculty approval queue — users with PENDING_APPROVAL status and faculty
    # registry record linked to this unit
    pending_faculty = (
        User.query
        .join(FacultyRegistry, FacultyRegistry.linked_user_id == User.id)
        .filter(
            FacultyRegistry.unit_id == unit_id,
            User.account_status == AccountStatus.PENDING_APPROVAL,
        )
        .all()
    )

    # HOD appointments at this unit
    hod_role = Role.query.filter_by(name="HOD").first()
    hod_appointments = (
        RoleAppointment.query
        .filter(
            RoleAppointment.unit_id == unit_id,
            RoleAppointment.role_id == (hod_role.id if hod_role else ""),
            RoleAppointment.status  == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
        )
        .all()
    ) if hod_role else []

    departments = Department.query.filter_by(unit_id=unit_id).all()

    recent_audit = (
        AuditLog.query
        .filter_by(target_type="InstitutionalUnit", target_id=unit_id)
        .order_by(AuditLog.created_at.desc())
        .limit(10)
        .all()
    )

    return render_template(
        "principal/dashboard.html",
        unit=unit,
        pending_faculty=pending_faculty,
        hod_appointments=hod_appointments,
        departments=departments,
        recent_audit=recent_audit,
    )


# ── Faculty approval queue ─────────────────────────────────────────────────────

@principal_bp.route("/<unit_id>/faculty-approvals")
@login_required
def faculty_approvals(unit_id: str):
    unit = _get_unit_or_403(unit_id)

    pending = (
        User.query
        .join(FacultyRegistry, FacultyRegistry.linked_user_id == User.id)
        .filter(
            FacultyRegistry.unit_id == unit_id,
            User.account_status == AccountStatus.PENDING_APPROVAL,
        )
        .all()
    )

    return render_template(
        "principal/faculty_approvals.html",
        unit=unit,
        pending_faculty=pending,
    )


@principal_bp.route("/<unit_id>/faculty-approvals/<user_id>/approve", methods=["POST"])
@login_required
def approve_faculty(unit_id: str, user_id: str):
    unit = _get_unit_or_403(unit_id)

    if not user_has_permission(current_user.id, "PRINCIPAL_APPROVE_FACULTY", unit_id):
        abort(403)

    faculty_user = User.query.get_or_404(user_id)
    if faculty_user.account_status != AccountStatus.PENDING_APPROVAL:
        flash("This account is not pending approval.", "warning")
        return redirect(url_for("principal.faculty_approvals", unit_id=unit_id))

    # Verify the user has a faculty registry record at this unit
    fac_reg = FacultyRegistry.query.filter_by(
        unit_id=unit_id,
        linked_user_id=user_id,
    ).first()
    if not fac_reg:
        flash("No faculty registry record found for this user at this campus.", "danger")
        return redirect(url_for("principal.faculty_approvals", unit_id=unit_id))

    try:
        # Activate the account
        faculty_user.account_status = AccountStatus.ACTIVE
        # Create FACULTY role_appointment
        create_appointment(
            user_id       = faculty_user.id,
            role_name     = "FACULTY",
            unit_id       = unit_id,
            appointed_by  = current_user.id,
            department_id = fac_reg.department_id,
            evidence      = f"Approved by Principal {current_user.id}",
        )
        audit_service.record(
            "FACULTY_APPROVED",
            actor_id    = current_user.id,
            target_type = "User",
            target_id   = faculty_user.id,
            metadata    = {"unit_id": unit_id},
        )
        db.session.commit()
        flash(f"{faculty_user.display_name or faculty_user.email} approved as Faculty.", "success")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error approving faculty: {exc}", "danger")

    return redirect(url_for("principal.faculty_approvals", unit_id=unit_id))


@principal_bp.route("/<unit_id>/faculty-approvals/<user_id>/reject", methods=["POST"])
@login_required
def reject_faculty(unit_id: str, user_id: str):
    unit = _get_unit_or_403(unit_id)

    if not user_has_permission(current_user.id, "PRINCIPAL_APPROVE_FACULTY", unit_id):
        abort(403)

    faculty_user = User.query.get_or_404(user_id)
    reason = request.form.get("reason", "").strip() or None

    if faculty_user.account_status != AccountStatus.PENDING_APPROVAL:
        flash("This account is not pending approval.", "warning")
        return redirect(url_for("principal.faculty_approvals", unit_id=unit_id))

    try:
        faculty_user.account_status = AccountStatus.REJECTED
        audit_service.record(
            "FACULTY_REJECTED",
            actor_id    = current_user.id,
            target_type = "User",
            target_id   = faculty_user.id,
            metadata    = {"unit_id": unit_id, "reason": reason},
        )
        db.session.commit()
        flash(f"{faculty_user.display_name or faculty_user.email} registration rejected.", "info")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error rejecting faculty: {exc}", "danger")

    return redirect(url_for("principal.faculty_approvals", unit_id=unit_id))


# ── HOD appointment management ────────────────────────────────────────────────

@principal_bp.route("/<unit_id>/hod-appointments")
@login_required
def hod_appointments(unit_id: str):
    unit = _get_unit_or_403(unit_id)

    hod_role = Role.query.filter_by(name="HOD").first()
    current_hods = (
        RoleAppointment.query
        .filter(
            RoleAppointment.unit_id == unit_id,
            RoleAppointment.role_id == (hod_role.id if hod_role else ""),
            RoleAppointment.status  == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
        )
        .all()
    ) if hod_role else []

    # Pending HOD invitations
    pending_hod_invitations = PrincipalInvitation.query.filter_by(
        unit_id=unit_id,
        role="HOD",
        status=InvitationStatus.PENDING,
    ).all()

    departments = Department.query.filter_by(unit_id=unit_id).all()

    # Active faculty at this unit (eligible HOD candidates)
    faculty_role = Role.query.filter_by(name="FACULTY").first()
    eligible_faculty = (
        RoleAppointment.query
        .filter(
            RoleAppointment.unit_id == unit_id,
            RoleAppointment.role_id == (faculty_role.id if faculty_role else ""),
            RoleAppointment.status  == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
        )
        .all()
    ) if faculty_role else []
    eligible_users = [
        User.query.get(a.user_id)
        for a in eligible_faculty
        if User.query.get(a.user_id) is not None
    ]

    return render_template(
        "principal/hod_appointments.html",
        unit=unit,
        current_hods=current_hods,
        pending_hod_invitations=pending_hod_invitations,
        departments=departments,
        eligible_faculty=eligible_users,
    )


@principal_bp.route("/<unit_id>/hod-appointments/invite", methods=["POST"])
@login_required
def invite_hod(unit_id: str):
    """
    Invite an existing verified faculty member to become HOD for a department.
    A PrincipalInvitation is created with role='HOD'.
    The faculty member must accept through the dedicated accept-hod-invitation route.
    """
    unit = _get_unit_or_403(unit_id)

    if not user_has_permission(current_user.id, "PRINCIPAL_APPOINT_HOD", unit_id):
        abort(403)

    invitee_email = request.form.get("invitee_email", "").strip().lower()
    department_id = request.form.get("department_id", "").strip() or None
    admin_note    = request.form.get("admin_note", "").strip() or None

    if not invitee_email:
        flash("Invitee email is required.", "danger")
        return redirect(url_for("principal.hod_appointments", unit_id=unit_id))

    if not department_id:
        flash("Department is required for HOD appointment.", "danger")
        return redirect(url_for("principal.hod_appointments", unit_id=unit_id))

    # Verify the candidate is a faculty member at this unit
    candidate = User.query.filter_by(email=invitee_email).first()
    if not candidate:
        flash("No user with that email address was found.", "danger")
        return redirect(url_for("principal.hod_appointments", unit_id=unit_id))

    if not user_has_role(candidate.id, "FACULTY", unit_id):
        flash("That user does not have a verified FACULTY role at this campus.", "danger")
        return redirect(url_for("principal.hod_appointments", unit_id=unit_id))

    # Check if already HOD of this department
    dept_hod = (
        RoleAppointment.query
        .join(Role, RoleAppointment.role_id == Role.id)
        .filter(
            RoleAppointment.unit_id       == unit_id,
            RoleAppointment.department_id == department_id,
            RoleAppointment.status        == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            Role.name == "HOD",
        )
        .first()
    )
    if dept_hod:
        flash("This department already has an active HOD appointment.", "warning")
        return redirect(url_for("principal.hod_appointments", unit_id=unit_id))

    try:
        invitation, token = institution_service.create_hod_invitation(
            unit          = unit,
            invitee_email = invitee_email,
            department_id = department_id,
            actor_id      = current_user.id,
            admin_note    = admin_note,
        )
        db.session.commit()
        from flask import current_app  # noqa: PLC0415
        if current_app.config.get("TESTING") or current_app.debug:
            flash(
                f"HOD invitation created for {invitee_email}. "
                f"[DEV] Token: {token}",
                "success",
            )
        else:
            flash(
                f"HOD invitation sent to {invitee_email}. "
                "They will receive the invitation link by email.",
                "success",
            )
    except Exception as exc:
        db.session.rollback()
        flash(f"Error creating HOD invitation: {exc}", "danger")

    return redirect(url_for("principal.hod_appointments", unit_id=unit_id))


@principal_bp.route("/<unit_id>/hod-appointments/<appt_id>/revoke", methods=["POST"])
@login_required
def revoke_hod(unit_id: str, appt_id: str):
    unit = _get_unit_or_403(unit_id)

    if not user_has_permission(current_user.id, "PRINCIPAL_APPOINT_HOD", unit_id):
        abort(403)

    appt = RoleAppointment.query.get_or_404(appt_id)
    if appt.unit_id != unit_id:
        abort(403)

    hod_role = Role.query.filter_by(name="HOD").first()
    if not hod_role or appt.role_id != hod_role.id:
        abort(403)

    reason = request.form.get("reason", "").strip() or None

    try:
        revoke_appointment(appt, current_user.id, reason=reason)
        audit_service.record(
            "HOD_REVOKED",
            actor_id    = current_user.id,
            target_type = "RoleAppointment",
            target_id   = appt_id,
            metadata    = {"unit_id": unit_id, "reason": reason},
        )
        db.session.commit()
        flash("HOD appointment revoked.", "success")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error revoking HOD: {exc}", "danger")

    return redirect(url_for("principal.hod_appointments", unit_id=unit_id))


# ── HOD delegation management ─────────────────────────────────────────────────

@principal_bp.route("/<unit_id>/delegation")
@login_required
def delegation(unit_id: str):
    unit = _get_unit_or_403(unit_id)

    if not user_has_permission(current_user.id, "PRINCIPAL_DELEGATE_HOD_PERMISSIONS", unit_id):
        abort(403)

    hod_role = Role.query.filter_by(name="HOD").first()
    hod_appointments = (
        RoleAppointment.query
        .filter(
            RoleAppointment.unit_id == unit_id,
            RoleAppointment.role_id == (hod_role.id if hod_role else ""),
            RoleAppointment.status  == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
        )
        .all()
    ) if hod_role else []

    # For each HOD appointment, load their active grants
    grants_by_appt: dict[str, list[AppointmentPermissionGrant]] = {}
    for appt in hod_appointments:
        grants_by_appt[appt.id] = (
            AppointmentPermissionGrant.query
            .filter_by(appointment_id=appt.id, revoked_at=None)
            .all()
        )

    return render_template(
        "principal/delegation.html",
        unit=unit,
        hod_appointments=hod_appointments,
        grants_by_appt=grants_by_appt,
        delegation_allowlist=sorted(DELEGATION_ALLOWLIST),
    )


@principal_bp.route("/<unit_id>/delegation/<appt_id>/grant", methods=["POST"])
@login_required
def grant_permission(unit_id: str, appt_id: str):
    unit = _get_unit_or_403(unit_id)

    if not user_has_permission(current_user.id, "PRINCIPAL_DELEGATE_HOD_PERMISSIONS", unit_id):
        abort(403)

    appt = RoleAppointment.query.get_or_404(appt_id)
    if appt.unit_id != unit_id:
        abort(403)

    permission_code = request.form.get("permission_code", "").strip()

    try:
        grant_hod_permission(appt, permission_code, current_user.id)
        audit_service.record(
            "HOD_PERMISSION_GRANTED",
            actor_id    = current_user.id,
            target_type = "RoleAppointment",
            target_id   = appt_id,
            metadata    = {"permission": permission_code},
        )
        db.session.commit()
        flash(f"Permission '{permission_code}' granted.", "success")
    except DelegationError as exc:
        db.session.rollback()
        flash(str(exc), "danger")

    return redirect(url_for("principal.delegation", unit_id=unit_id))


@principal_bp.route("/<unit_id>/delegation/<appt_id>/revoke-perm", methods=["POST"])
@login_required
def revoke_permission(unit_id: str, appt_id: str):
    unit = _get_unit_or_403(unit_id)

    if not user_has_permission(current_user.id, "PRINCIPAL_DELEGATE_HOD_PERMISSIONS", unit_id):
        abort(403)

    appt = RoleAppointment.query.get_or_404(appt_id)
    if appt.unit_id != unit_id:
        abort(403)

    permission_code = request.form.get("permission_code", "").strip()

    try:
        revoke_hod_permission(appt, permission_code, current_user.id)
        audit_service.record(
            "HOD_PERMISSION_REVOKED",
            actor_id    = current_user.id,
            target_type = "RoleAppointment",
            target_id   = appt_id,
            metadata    = {"permission": permission_code},
        )
        db.session.commit()
        flash(f"Permission '{permission_code}' revoked.", "success")
    except DelegationError as exc:
        db.session.rollback()
        flash(str(exc), "danger")

    return redirect(url_for("principal.delegation", unit_id=unit_id))


# ── Registry — student list ────────────────────────────────────────────────────

@principal_bp.route("/<unit_id>/registry/students")
@login_required
def registry_students(unit_id: str):
    _get_unit_or_403(unit_id)

    if not user_has_permission(current_user.id, "PRINCIPAL_MANAGE_REGISTRY", unit_id):
        abort(403)

    from ...models.registry import StudentRegistry  # noqa: PLC0415
    unit = InstitutionalUnit.query.get_or_404(unit_id)
    page     = request.args.get("page", 1, type=int)
    per_page = 30
    q_str    = request.args.get("q", "").strip()
    dept_filter = request.args.get("dept", "").strip()

    query = StudentRegistry.query.filter_by(unit_id=unit_id)
    if q_str:
        query = query.filter(
            db.or_(
                StudentRegistry.name.ilike(f"%{q_str}%"),
                StudentRegistry.usn.ilike(f"%{q_str}%"),
                StudentRegistry.registered_email.ilike(f"%{q_str}%"),
            )
        )
    if dept_filter:
        query = query.filter_by(department_id=dept_filter)

    total    = query.count()
    students = query.order_by(StudentRegistry.name).offset((page - 1) * per_page).limit(per_page).all()
    departments = Department.query.filter_by(unit_id=unit_id).all()

    return render_template(
        "principal/registry_students.html",
        unit=unit, students=students, departments=departments,
        total=total, page=page, per_page=per_page,
        q=q_str, dept_filter=dept_filter,
        pages=(total + per_page - 1) // per_page,
    )


@principal_bp.route("/<unit_id>/registry/students/export")
@login_required
def export_students(unit_id: str):
    """Full-unit CSV export of student registry."""
    _get_unit_or_403(unit_id)
    if not user_has_permission(current_user.id, "PRINCIPAL_EXPORT_CSV", unit_id):
        abort(403)

    import io, csv as csv_mod  # noqa: PLC0415
    from flask import Response  # noqa: PLC0415
    from ...models.registry import StudentRegistry  # noqa: PLC0415

    students = StudentRegistry.query.filter_by(unit_id=unit_id).order_by(StudentRegistry.name).all()

    buf = io.StringIO()
    writer = csv_mod.writer(buf)
    writer.writerow(["USN", "Name", "Email", "Department", "Programme",
                     "Admission Year", "Graduation Year", "Enrolment Status", "Linked Account"])
    for s in students:
        dept_name = s.department.name if s.department else ""
        writer.writerow([
            s.usn, s.name, s.registered_email, dept_name,
            s.programme or "", s.admission_year or "", s.expected_graduation_year or "",
            s.enrolment_status.value, "Yes" if s.linked_user_id else "No",
        ])

    audit_service.record(
        "PRINCIPAL_STUDENT_REGISTRY_EXPORTED",
        actor_id=current_user.id, target_type="InstitutionalUnit", target_id=unit_id,
        metadata={"count": len(students)},
    )
    db.session.commit()
    buf.seek(0)
    return Response(
        buf.getvalue(), mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=students_{unit_id[:8]}.csv"},
    )


# ── Registry — faculty list ────────────────────────────────────────────────────

@principal_bp.route("/<unit_id>/registry/faculty")
@login_required
def registry_faculty(unit_id: str):
    _get_unit_or_403(unit_id)
    if not user_has_permission(current_user.id, "PRINCIPAL_MANAGE_REGISTRY", unit_id):
        abort(403)

    from ...models.registry import FacultyRegistry  # noqa: PLC0415
    unit = InstitutionalUnit.query.get_or_404(unit_id)
    page     = request.args.get("page", 1, type=int)
    per_page = 30
    q_str    = request.args.get("q", "").strip()
    dept_filter = request.args.get("dept", "").strip()

    query = FacultyRegistry.query.filter_by(unit_id=unit_id)
    if q_str:
        query = query.filter(
            db.or_(
                FacultyRegistry.name.ilike(f"%{q_str}%"),
                FacultyRegistry.employee_id.ilike(f"%{q_str}%"),
                FacultyRegistry.registered_email.ilike(f"%{q_str}%"),
            )
        )
    if dept_filter:
        query = query.filter_by(department_id=dept_filter)

    total   = query.count()
    faculty = query.order_by(FacultyRegistry.name).offset((page - 1) * per_page).limit(per_page).all()
    departments = Department.query.filter_by(unit_id=unit_id).all()

    return render_template(
        "principal/registry_faculty.html",
        unit=unit, faculty=faculty, departments=departments,
        total=total, page=page, per_page=per_page,
        q=q_str, dept_filter=dept_filter,
        pages=(total + per_page - 1) // per_page,
    )


@principal_bp.route("/<unit_id>/registry/faculty/export")
@login_required
def export_faculty(unit_id: str):
    """Full-unit CSV export of faculty registry."""
    _get_unit_or_403(unit_id)
    if not user_has_permission(current_user.id, "PRINCIPAL_EXPORT_CSV", unit_id):
        abort(403)

    import io, csv as csv_mod  # noqa: PLC0415
    from flask import Response  # noqa: PLC0415
    from ...models.registry import FacultyRegistry  # noqa: PLC0415

    faculty = FacultyRegistry.query.filter_by(unit_id=unit_id).order_by(FacultyRegistry.name).all()

    buf = io.StringIO()
    writer = csv_mod.writer(buf)
    writer.writerow(["Employee ID", "Name", "Email", "Department",
                     "Designation", "Employment Status", "Linked Account"])
    for f in faculty:
        dept_name = f.department.name if f.department else ""
        writer.writerow([
            f.employee_id, f.name, f.registered_email, dept_name,
            f.designation or "", f.employment_status.value,
            "Yes" if f.linked_user_id else "No",
        ])

    audit_service.record(
        "PRINCIPAL_FACULTY_REGISTRY_EXPORTED",
        actor_id=current_user.id, target_type="InstitutionalUnit", target_id=unit_id,
        metadata={"count": len(faculty)},
    )
    db.session.commit()
    buf.seek(0)
    return Response(
        buf.getvalue(), mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=faculty_{unit_id[:8]}.csv"},
    )


# ── Audit log ─────────────────────────────────────────────────────────────────

@principal_bp.route("/<unit_id>/audit")
@login_required
def audit_log(unit_id: str):
    _get_unit_or_403(unit_id)
    if not user_has_permission(current_user.id, "PRINCIPAL_VIEW_AUDIT_LOG", unit_id):
        abort(403)

    unit     = InstitutionalUnit.query.get_or_404(unit_id)
    page     = request.args.get("page", 1, type=int)
    per_page = 30
    q_str    = request.args.get("q", "").strip()
    actor_filter = request.args.get("actor", "").strip()

    query = AuditLog.query.filter_by(target_type="InstitutionalUnit", target_id=unit_id)

    # Also include actions scoped to departments within this unit
    dept_ids = [d.id for d in Department.query.filter_by(unit_id=unit_id).all()]
    if dept_ids:
        query = AuditLog.query.filter(
            db.or_(
                db.and_(AuditLog.target_type == "InstitutionalUnit", AuditLog.target_id == unit_id),
                db.and_(AuditLog.target_type == "Department",        AuditLog.target_id.in_(dept_ids)),
                db.and_(AuditLog.target_type == "User",              AuditLog.metadata_json.ilike(f'%{unit_id}%')),
            )
        )

    if q_str:
        query = query.filter(AuditLog.action.ilike(f"%{q_str}%"))
    if actor_filter:
        query = query.filter_by(actor_id=actor_filter)

    total = query.count()
    logs  = query.order_by(AuditLog.created_at.desc()).offset((page - 1) * per_page).limit(per_page).all()

    return render_template(
        "principal/audit.html",
        unit=unit, logs=logs, total=total,
        page=page, per_page=per_page,
        q=q_str, actor_filter=actor_filter,
        pages=(total + per_page - 1) // per_page,
    )
