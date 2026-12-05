"""
CampusConnect — app/blueprints/admin/routes.py

Platform Administrator routes.

IMPORTANT security note from the plan:
  - The Platform Administrator is NOT automatically a Principal of any college.
  - Platform Admin does NOT have blanket access to private student records.
  - All institution activation and principal appointment actions are audited.

Auth guard:
  All admin routes are protected by rbac_service.require_platform_admin, which
  enforces real session-based PLATFORM_ADMIN authentication in all environments.
  There is no token bypass of any kind.
"""

from __future__ import annotations

from flask import (
    render_template, request, redirect, url_for,
    flash, abort, current_app,
)
from flask_login import current_user

from . import admin_bp
from ...extensions import db
from ...models.institution import (
    Institution, InstitutionalUnit, Department,
    InstitutionType, InstitutionStatus,
)
from ...models.college_request import CollegeRequest, CollegeRequestStatus
from ...models.principal_invitation import PrincipalInvitation, InvitationStatus
from ...models.audit import AuditLog
from ...services import institution_service, audit_service
from ...services.rbac_service import require_platform_admin  # noqa: F401 — used as decorator


# ---------------------------------------------------------------------------
# Actor-id helper
# ---------------------------------------------------------------------------

def _actor_id() -> str:
    """
    Return the authenticated user's UUID for audit records.
    require_platform_admin guarantees the user is authenticated before any
    route body runs, so current_user.is_authenticated is always True here.
    """
    return current_user.id


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

@admin_bp.route("/")
@admin_bp.route("/dashboard")
@require_platform_admin
def dashboard():
    """Platform Admin overview dashboard."""
    stats = {
        "total_institutions":  Institution.query.count(),
        "active_institutions": Institution.query.filter_by(status=InstitutionStatus.ACTIVE).count(),
        "pending_requests":    CollegeRequest.query.filter_by(
                                   status=CollegeRequestStatus.SUBMITTED).count(),
        "recent_audit":        AuditLog.query.order_by(AuditLog.created_at.desc()).limit(10).all(),
    }
    return render_template("admin/dashboard.html", stats=stats)


# ---------------------------------------------------------------------------
# Institutions
# ---------------------------------------------------------------------------

@admin_bp.route("/institutions")
@require_platform_admin
def institutions():
    """List all institutions."""
    q = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "")

    query = Institution.query
    if q:
        query = query.filter(Institution.name.ilike(f"%{q}%"))
    if status_filter:
        query = query.filter_by(status=status_filter)

    institutions_list = query.order_by(Institution.name).all()
    return render_template(
        "admin/institutions.html",
        institutions=institutions_list,
        q=q,
        status_filter=status_filter,
        InstitutionStatus=InstitutionStatus,
    )


@admin_bp.route("/institutions/new", methods=["GET", "POST"])
@require_platform_admin
def new_institution():
    """Create a new institution directly (for admin-initiated onboarding)."""
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        inst_type = request.form.get("type", "INDEPENDENT_COLLEGE").strip()
        unit_name = request.form.get("unit_name", "").strip() or None
        website = request.form.get("official_website", "").strip() or None
        contact_email = request.form.get("official_contact_email", "").strip() or None
        address = request.form.get("address", "").strip() or None
        city = request.form.get("city", "").strip() or None
        state = request.form.get("state", "").strip() or None
        cal_month = int(request.form.get("academic_calendar_start_month", 6))
        admin_notes = request.form.get("admin_notes", "").strip() or None

        if not name:
            flash("Institution name is required.", "danger")
            return render_template("admin/institution_form.html", InstitutionType=InstitutionType, form_data=request.form)

        try:
            inst, unit = institution_service.create_institution_with_unit(
                name=name,
                inst_type=inst_type,
                actor_id=_actor_id(),
                unit_name=unit_name,
                academic_calendar_start_month=cal_month,
                official_website=website,
                official_contact_email=contact_email,
                address=address,
                city=city,
                state=state,
                admin_notes=admin_notes,
            )
            db.session.commit()
            flash(f"Institution '{inst.name}' created successfully.", "success")
            return redirect(url_for("admin.institution_detail", uuid=inst.id))
        except Exception as exc:
            db.session.rollback()
            flash(f"Error creating institution: {exc}", "danger")

    return render_template("admin/institution_form.html", InstitutionType=InstitutionType, form_data={})


@admin_bp.route("/institutions/<uuid>")
@require_platform_admin
def institution_detail(uuid: str):
    """Institution detail page — verification, activation, departments, invitation."""
    from ...models.rbac import Role, RoleAppointment, AppointmentStatus  # noqa: PLC0415
    from ...models.user import User  # noqa: PLC0415

    inst = Institution.query.get_or_404(uuid)
    units = InstitutionalUnit.query.filter_by(institution_id=inst.id).all()
    departments = {
        unit.id: Department.query.filter_by(unit_id=unit.id).all()
        for unit in units
    }
    pending_invitations = PrincipalInvitation.query.filter_by(
        institution_id=inst.id,
        status=InvitationStatus.PENDING,
    ).all()
    audit_entries = AuditLog.query.filter_by(
        target_type="Institution", target_id=uuid
    ).order_by(AuditLog.created_at.desc()).limit(20).all()

    # Current Principal per unit (for succession display)
    principal_role = Role.query.filter_by(name="PRINCIPAL").first()
    active_principals: dict[str, tuple] = {}  # unit_id -> (appointment, user)
    if principal_role:
        for unit in units:
            appt = (
                RoleAppointment.query
                .filter(
                    RoleAppointment.unit_id  == unit.id,
                    RoleAppointment.role_id  == principal_role.id,
                    RoleAppointment.status   == AppointmentStatus.ACTIVE,
                    RoleAppointment.revoked_at.is_(None),
                )
                .first()
            )
            if appt:
                user = User.query.get(appt.user_id)
                active_principals[unit.id] = (appt, user)

    return render_template(
        "admin/institution_detail.html",
        inst=inst,
        units=units,
        departments=departments,
        pending_invitations=pending_invitations,
        audit_entries=audit_entries,
        active_principals=active_principals,
        InstitutionStatus=InstitutionStatus,
    )


@admin_bp.route("/institutions/<uuid>/activate", methods=["POST"])
@require_platform_admin
def activate_institution(uuid: str):
    """Activate an institution (mark as verified and ACTIVE)."""
    inst = Institution.query.get_or_404(uuid)
    if inst.status == InstitutionStatus.ACTIVE:
        flash("Institution is already active.", "info")
        return redirect(url_for("admin.institution_detail", uuid=uuid))

    try:
        institution_service.activate_institution(inst, actor_id=_actor_id())
        db.session.commit()
        flash(f"'{inst.name}' has been activated.", "success")
    except Exception as exc:
        db.session.rollback()
        flash(f"Activation failed: {exc}", "danger")

    return redirect(url_for("admin.institution_detail", uuid=uuid))


@admin_bp.route("/institutions/<uuid>/add-department", methods=["POST"])
@require_platform_admin
def add_department(uuid: str):
    """Add a department to the primary unit of an institution."""
    inst = Institution.query.get_or_404(uuid)
    unit_id = request.form.get("unit_id", "").strip()
    name = request.form.get("name", "").strip()
    code = request.form.get("code", "").strip() or None

    if not name:
        flash("Department name is required.", "danger")
        return redirect(url_for("admin.institution_detail", uuid=uuid))

    unit = InstitutionalUnit.query.get_or_404(unit_id)
    if unit.institution_id != inst.id:
        abort(403)

    try:
        institution_service.add_department(unit, name, code, actor_id=_actor_id())
        db.session.commit()
        flash(f"Department '{name}' added.", "success")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error: {exc}", "danger")

    return redirect(url_for("admin.institution_detail", uuid=uuid))


# ---------------------------------------------------------------------------
# College requests
# ---------------------------------------------------------------------------

@admin_bp.route("/college-requests")
@require_platform_admin
def college_requests():
    """List all college requests with optional status filter."""
    status_filter = request.args.get("status", "")
    query = CollegeRequest.query
    if status_filter:
        query = query.filter_by(status=status_filter)
    requests_list = query.order_by(CollegeRequest.created_at.desc()).all()
    return render_template(
        "admin/college_requests.html",
        requests=requests_list,
        status_filter=status_filter,
        CollegeRequestStatus=CollegeRequestStatus,
    )


@admin_bp.route("/college-requests/<uuid>")
@require_platform_admin
def college_request_detail(uuid: str):
    """College request detail with history and status-advance form."""
    req = CollegeRequest.query.get_or_404(uuid)
    return render_template(
        "admin/college_request_detail.html",
        req=req,
        CollegeRequestStatus=CollegeRequestStatus,
    )


@admin_bp.route("/college-requests/<uuid>/advance", methods=["POST"])
@require_platform_admin
def advance_college_request(uuid: str):
    """Advance a college request to the next status."""
    req = CollegeRequest.query.get_or_404(uuid)
    new_status = request.form.get("status", "").strip()
    note = request.form.get("note", "").strip() or None

    valid_statuses = [s.value for s in CollegeRequestStatus]
    if new_status not in valid_statuses:
        flash("Invalid status.", "danger")
        return redirect(url_for("admin.college_request_detail", uuid=uuid))

    try:
        institution_service.advance_request_status(
            req, CollegeRequestStatus(new_status), _actor_id(), note
        )
        db.session.commit()
        flash(f"Request status updated to {new_status}.", "success")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error: {exc}", "danger")

    return redirect(url_for("admin.college_request_detail", uuid=uuid))


# ---------------------------------------------------------------------------
# Principal invitations
# ---------------------------------------------------------------------------

@admin_bp.route("/institutions/<uuid>/invite-principal", methods=["POST"])
@require_platform_admin
def invite_principal(uuid: str):
    """Create a Principal invitation for an institutional unit."""
    inst = Institution.query.get_or_404(uuid)
    unit_id = request.form.get("unit_id", "").strip()
    invitee_email = request.form.get("invitee_email", "").strip()

    if not invitee_email:
        flash("Invitee email is required.", "danger")
        return redirect(url_for("admin.institution_detail", uuid=uuid))

    unit = InstitutionalUnit.query.get_or_404(unit_id)
    if unit.institution_id != inst.id:
        abort(403)

    if inst.status != InstitutionStatus.ACTIVE:
        flash("Institution must be activated before a Principal can be invited.", "warning")
        return redirect(url_for("admin.institution_detail", uuid=uuid))

    try:
        admin_note = request.form.get("admin_note", "").strip() or None
        invitation, plaintext_token = institution_service.create_principal_invitation(
            unit=unit,
            invitee_email=invitee_email,
            actor_id=_actor_id(),
            admin_note=admin_note,
        )
        db.session.commit()
        # Fix 4: never expose the plaintext token outside dev/testing.
        # In production this message must trigger an email send (Milestone 4).
        if current_app.config.get("TESTING") or current_app.debug:
            flash(
                f"Invitation created for {invitee_email}. "
                f"[DEV ONLY – never shown in production] Token: {plaintext_token}",
                "success",
            )
        else:
            # Production path: token is sent by email only (not displayed).
            # Email delivery is implemented in Milestone 4.
            flash(
                f"Invitation created for {invitee_email}. "
                "The invitation link will be sent by email.",
                "success",
            )
    except Exception as exc:
        db.session.rollback()
        flash(f"Error creating invitation: {exc}", "danger")

    return redirect(url_for("admin.institution_detail", uuid=uuid))


@admin_bp.route("/institutions/<uuid>/invitations/<inv_uuid>/revoke", methods=["POST"])
@require_platform_admin
def revoke_invitation(uuid: str, inv_uuid: str):
    """Revoke a pending principal invitation."""
    invitation = PrincipalInvitation.query.get_or_404(inv_uuid)
    if invitation.institution_id != uuid:
        abort(403)
    try:
        institution_service.revoke_principal_invitation(invitation, _actor_id())
        db.session.commit()
        flash("Invitation revoked.", "success")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error: {exc}", "danger")
    return redirect(url_for("admin.institution_detail", uuid=uuid))


# ---------------------------------------------------------------------------
# Succession — revoke an existing Principal appointment
# ---------------------------------------------------------------------------

@admin_bp.route("/institutions/<uuid>/units/<unit_id>/revoke-principal", methods=["POST"])
@require_platform_admin
def revoke_principal_appointment(uuid: str, unit_id: str):
    """
    Succession step 1 of 2 — Platform Admin revokes the current Principal's
    active role_appointment at the given unit.

    After revocation the Platform Admin should issue a new invitation
    (via invite_principal) for the successor.

    This is the Platform-Admin-initiated path. The outgoing-Principal-initiated
    path uses the same rbac_service.revoke_appointment() helper and works through
    the same data flow; a self-nomination UI is deferred to a future milestone.

    Security:
    - Only the Platform Admin may revoke a Principal appointment here.
    - A reason string is required and stored in verification_evidence.
    - All active delegation grants are soft-revoked automatically.
    - Audit log entry is created.
    - The former Principal's ordinary faculty/user account is NOT deleted.
    """
    from ...models.rbac import Role, RoleAppointment, AppointmentStatus  # noqa: PLC0415
    from ...services.rbac_service import revoke_appointment  # noqa: PLC0415

    inst = Institution.query.get_or_404(uuid)
    unit = InstitutionalUnit.query.get_or_404(unit_id)
    if unit.institution_id != inst.id:
        abort(403)

    reason = request.form.get("reason", "").strip()
    if not reason:
        flash("A reason is required to revoke a Principal appointment.", "warning")
        return redirect(url_for("admin.institution_detail", uuid=uuid))

    # Find the active PRINCIPAL appointment for this unit
    principal_role = Role.query.filter_by(name="PRINCIPAL").first()
    if not principal_role:
        flash("PRINCIPAL role not found.", "danger")
        return redirect(url_for("admin.institution_detail", uuid=uuid))

    active_appt = (
        RoleAppointment.query
        .filter(
            RoleAppointment.unit_id   == unit_id,
            RoleAppointment.role_id   == principal_role.id,
            RoleAppointment.status    == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
        )
        .first()
    )

    if not active_appt:
        flash("No active Principal appointment found for this unit.", "warning")
        return redirect(url_for("admin.institution_detail", uuid=uuid))

    try:
        revoke_appointment(active_appt, _actor_id(), reason=reason)
        audit_service.record(
            "PRINCIPAL_APPOINTMENT_REVOKED",
            actor_id    = _actor_id(),
            target_type = "RoleAppointment",
            target_id   = active_appt.id,
            metadata    = {
                "unit_id":   unit_id,
                "user_id":   active_appt.user_id,
                "reason":    reason,
            },
        )
        db.session.commit()
        flash(
            "Principal appointment revoked. "
            "Issue a new invitation to appoint the successor.",
            "success",
        )
    except Exception as exc:
        db.session.rollback()
        flash(f"Error revoking appointment: {exc}", "danger")

    return redirect(url_for("admin.institution_detail", uuid=uuid))


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------

@admin_bp.route("/audit")
@require_platform_admin
def audit_log():
    """Platform-wide audit log."""
    page = request.args.get("page", 1, type=int)
    pagination = (
        AuditLog.query
        .order_by(AuditLog.created_at.desc())
        .paginate(page=page, per_page=50, error_out=False)
    )
    return render_template("admin/audit_log.html", pagination=pagination)
