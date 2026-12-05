"""
CampusConnect — app/services/rbac_service.py

Server-side RBAC enforcement.

Architecture
────────────
role_appointments is the SOLE source of truth (Blocker B5).
No user_roles table. No frontend-only checks.

Effective permission resolution for a given (user, unit_id) pair:

  UNION of:
    (a) default permissions from role_permissions WHERE role matches the user's
        active role_appointment for unit_id
    (b) active appointment_permission_grants for the same role_appointment row
        (revoked_at IS NULL)

  Evaluated only when:
    - role_appointments.status = ACTIVE
    - role_appointments.revoked_at IS NULL
    - role_appointments.effective_until IS NULL OR effective_until > now()

Delegation allowlist
────────────────────
Only these permission codes may appear in appointment_permission_grants.
Attempting to insert any other code raises DelegationError.

  HOD_IMPORT_DEPT_CSV
  HOD_EXPORT_DEPT_CSV
  HOD_APPROVE_DEPT_FACULTY

The Principal who performs the delegation must hold PRINCIPAL_DELEGATE_HOD_PERMISSIONS.

Cross-campus isolation
──────────────────────
Every RBAC check takes an explicit unit_id.  A role at unit A grants nothing at unit B.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import wraps
from typing import Optional

from flask import abort, redirect, url_for, flash, request as _flask_request
from flask_login import current_user

from ..extensions import db
from ..models.rbac import (
    Role, Permission, RoleAppointment, AppointmentPermissionGrant,
    AppointmentStatus,
)
from ..models.user import AccountStatus


# ── Constants ─────────────────────────────────────────────────────────────────

DELEGATION_ALLOWLIST: frozenset[str] = frozenset({
    "HOD_IMPORT_DEPT_CSV",
    "HOD_EXPORT_DEPT_CSV",
    "HOD_APPROVE_DEPT_FACULTY",
})


# ── Errors ────────────────────────────────────────────────────────────────────

class RBACError(Exception):
    """Base RBAC error."""


class DelegationError(RBACError):
    """Raised when a delegation violates the allowlist or authority rules."""


# ── Core helpers ──────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _normalise_dt(dt: Optional[datetime]) -> Optional[datetime]:
    """SQLite returns tz-naive datetimes; normalise to UTC-aware."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def get_active_appointment(
    user_id: str,
    role_name: str,
    unit_id: str,
) -> Optional[RoleAppointment]:
    """
    Return the active RoleAppointment for (user, role, unit), or None.
    A single definitive query — used by all RBAC checks.
    """
    now = _now()
    appts = (
        RoleAppointment.query
        .join(Role, RoleAppointment.role_id == Role.id)
        .filter(
            RoleAppointment.user_id  == user_id,
            RoleAppointment.unit_id  == unit_id,
            RoleAppointment.status   == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            Role.name == role_name,
        )
        .all()
    )
    for appt in appts:
        eff_until = _normalise_dt(appt.effective_until)
        if eff_until is None or eff_until > now:
            return appt
    return None


def get_active_appointment_any_role(
    user_id: str,
    unit_id: str,
) -> Optional[RoleAppointment]:
    """Return the first active RoleAppointment for the user at the unit, any role."""
    now = _now()
    appts = (
        RoleAppointment.query
        .filter(
            RoleAppointment.user_id  == user_id,
            RoleAppointment.unit_id  == unit_id,
            RoleAppointment.status   == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
        )
        .all()
    )
    for appt in appts:
        eff_until = _normalise_dt(appt.effective_until)
        if eff_until is None or eff_until > now:
            return appt
    return None


def get_platform_admin_appointment(user_id: str) -> Optional[RoleAppointment]:
    """
    Return the active PLATFORM_ADMIN appointment for the user.
    PLATFORM_ADMIN is unit_id=NULL (platform-scoped).
    """
    now = _now()
    appts = (
        RoleAppointment.query
        .join(Role, RoleAppointment.role_id == Role.id)
        .filter(
            RoleAppointment.user_id  == user_id,
            RoleAppointment.status   == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            Role.name == "PLATFORM_ADMIN",
        )
        .all()
    )
    for appt in appts:
        eff_until = _normalise_dt(appt.effective_until)
        if eff_until is None or eff_until > now:
            return appt
    return None


def user_is_platform_admin(user_id: str) -> bool:
    """True if the user holds an active PLATFORM_ADMIN appointment."""
    return get_platform_admin_appointment(user_id) is not None


def user_is_staff_for_support(user_id: str) -> bool:
    """
    Return True if the user holds an active PLATFORM_ADMIN or PRINCIPAL
    role appointment with no revocation and a valid effective_until window,
    AND the user's account_status is ACTIVE.

    The User model allows some non-ACTIVE accounts to maintain a Flask-Login
    session (PENDING_PROFILE, PENDING_APPROVAL, REJECTED).  This check
    explicitly rejects those accounts so that a stale or incomplete account
    can never access the support-staff queue regardless of role appointments.

    Support tickets are not unit-scoped, so PRINCIPAL is checked across
    all units.  Both role types use the same effective_until / revoked_at
    semantics enforced throughout rbac_service.

    This is the single authoritative check for support-staff access;
    it replaces any local _is_staff() helper in blueprint routes.
    """
    from ..models.user import User  # noqa: PLC0415

    # Reject any account that is not fully ACTIVE
    user = db.session.get(User, user_id)
    if user is None or user.account_status != AccountStatus.ACTIVE:
        return False

    # PLATFORM_ADMIN path — already has a canonical helper
    if user_is_platform_admin(user_id):
        return True

    # PRINCIPAL path — no unit_id constraint (support tickets are global)
    now = _now()
    principal_role = Role.query.filter_by(name="PRINCIPAL").first()
    if principal_role is None:
        return False
    appts = (
        RoleAppointment.query
        .filter(
            RoleAppointment.user_id    == user_id,
            RoleAppointment.role_id    == principal_role.id,
            RoleAppointment.status     == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
        )
        .all()
    )
    for appt in appts:
        eff_until = _normalise_dt(appt.effective_until)
        if eff_until is None or eff_until > now:
            return True
    return False


def user_has_role(user_id: str, role_name: str, unit_id: str) -> bool:
    """True if the user holds an active role_appointments row for (role, unit)."""
    return get_active_appointment(user_id, role_name, unit_id) is not None


def get_effective_permissions(user_id: str, unit_id: str) -> frozenset[str]:
    """
    Return the full set of effective permission codes for the user at unit_id.
    Combines default role permissions with active delegated grants.
    """
    now = _now()
    # Load all active appointments for this user at this unit
    appts = (
        RoleAppointment.query
        .filter(
            RoleAppointment.user_id  == user_id,
            RoleAppointment.unit_id  == unit_id,
            RoleAppointment.status   == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
        )
        .all()
    )
    active_appts = [
        a for a in appts
        if (_normalise_dt(a.effective_until) is None
            or _normalise_dt(a.effective_until) > now)
    ]

    codes: set[str] = set()

    for appt in active_appts:
        # (a) Default role permissions
        role = db.session.get(Role, appt.role_id)
        if role:
            for perm in role.permissions:
                codes.add(perm.code)

        # (b) Active delegated appointment grants
        grants = (
            AppointmentPermissionGrant.query
            .join(Permission, AppointmentPermissionGrant.permission_id == Permission.id)
            .filter(
                AppointmentPermissionGrant.appointment_id == appt.id,
                AppointmentPermissionGrant.revoked_at.is_(None),
            )
            .all()
        )
        for grant in grants:
            perm = db.session.get(Permission, grant.permission_id)
            if perm:
                codes.add(perm.code)

    return frozenset(codes)


def user_has_permission(
    user_id: str,
    permission_code: str,
    unit_id: Optional[str] = None,
) -> bool:
    """
    True if the user holds the permission at the given unit.
    For PLATFORM_* permissions, unit_id may be None (platform-scoped).
    """
    if unit_id is None:
        # Platform-scoped permission: only check PLATFORM_ADMIN appointment
        appt = get_platform_admin_appointment(user_id)
        if appt is None:
            return False
        role = db.session.get(Role, appt.role_id)
        if role:
            return any(p.code == permission_code for p in role.permissions)
        return False

    return permission_code in get_effective_permissions(user_id, unit_id)


# ── HOD delegation ────────────────────────────────────────────────────────────

def grant_hod_permission(
    appointment: RoleAppointment,
    permission_code: str,
    granting_principal_user_id: str,
) -> AppointmentPermissionGrant:
    """
    Grant a delegated permission to an HOD appointment.

    Raises DelegationError if:
      - permission_code is not in DELEGATION_ALLOWLIST
      - the granting user does not hold PRINCIPAL_DELEGATE_HOD_PERMISSIONS at the unit
      - the appointment is not an active HOD appointment
      - the grant already exists (active)
    """
    if permission_code not in DELEGATION_ALLOWLIST:
        raise DelegationError(
            f"'{permission_code}' is not in the delegation allowlist. "
            f"Only {sorted(DELEGATION_ALLOWLIST)} may be delegated."
        )
    if appointment.status != AppointmentStatus.ACTIVE or appointment.revoked_at is not None:
        raise DelegationError("Cannot grant permission to an inactive appointment.")

    unit_id = appointment.unit_id
    if not user_has_permission(granting_principal_user_id,
                                "PRINCIPAL_DELEGATE_HOD_PERMISSIONS", unit_id):
        raise DelegationError("You do not have authority to delegate HOD permissions.")

    # Check for an existing active grant
    perm = Permission.query.filter_by(code=permission_code).first()
    if perm is None:
        raise DelegationError(f"Permission '{permission_code}' not found in the database.")

    existing = AppointmentPermissionGrant.query.filter_by(
        appointment_id=appointment.id,
        permission_id=perm.id,
        revoked_at=None,
    ).first()
    if existing:
        raise DelegationError(f"'{permission_code}' is already granted to this appointment.")

    grant = AppointmentPermissionGrant(
        appointment_id=appointment.id,
        permission_id=perm.id,
        granted_by=granting_principal_user_id,
    )
    db.session.add(grant)
    return grant


def revoke_hod_permission(
    appointment: RoleAppointment,
    permission_code: str,
    revoking_user_id: str,
) -> None:
    """
    Revoke a delegated permission from an HOD appointment.
    Raises DelegationError if the grant does not exist.
    """
    if not user_has_permission(revoking_user_id,
                                "PRINCIPAL_DELEGATE_HOD_PERMISSIONS", appointment.unit_id):
        raise DelegationError("You do not have authority to revoke HOD permissions.")

    perm = Permission.query.filter_by(code=permission_code).first()
    if perm is None:
        raise DelegationError(f"Permission '{permission_code}' not found.")

    grant = AppointmentPermissionGrant.query.filter_by(
        appointment_id=appointment.id,
        permission_id=perm.id,
        revoked_at=None,
    ).first()
    if grant is None:
        raise DelegationError(
            f"No active grant for '{permission_code}' on this appointment."
        )
    grant.revoked_at = _now()
    grant.revoked_by  = revoking_user_id


def revoke_all_appointment_grants(appointment_id: str, revoking_user_id: str) -> int:
    """
    Soft-revoke all active grants for an appointment (called on appointment revocation).
    Returns the count of grants revoked.
    """
    now = _now()
    grants = AppointmentPermissionGrant.query.filter_by(
        appointment_id=appointment_id,
        revoked_at=None,
    ).all()
    for g in grants:
        g.revoked_at = now
        g.revoked_by  = revoking_user_id
    return len(grants)


# ── Role appointment lifecycle ────────────────────────────────────────────────

def revoke_appointment(
    appointment: RoleAppointment,
    revoking_user_id: str,
    reason: Optional[str] = None,
) -> None:
    """
    Revoke a role_appointments row.
    Also soft-revokes all active permission grants for the appointment.
    """
    now = _now()
    appointment.status         = AppointmentStatus.REVOKED
    appointment.revoked_at     = now
    appointment.revoked_by     = revoking_user_id
    appointment.effective_until = now
    if reason:
        appointment.verification_evidence = (
            (appointment.verification_evidence or "") + f"\n[REVOCATION] {reason}"
        )
    revoke_all_appointment_grants(appointment.id, revoking_user_id)


def create_appointment(
    user_id: str,
    role_name: str,
    unit_id: Optional[str],
    appointed_by: Optional[str],
    department_id: Optional[str] = None,
    evidence: Optional[str] = None,
) -> RoleAppointment:
    """
    Create a new active role_appointments row.
    Does NOT commit — caller must commit after any additional steps.
    """
    role = Role.query.filter_by(name=role_name).first()
    if role is None:
        raise RBACError(f"Role '{role_name}' does not exist in the database.")
    appt = RoleAppointment(
        user_id               = user_id,
        role_id               = role.id,
        unit_id               = unit_id,
        department_id         = department_id,
        appointed_by          = appointed_by,
        status                = AppointmentStatus.ACTIVE,
        effective_from        = _now(),
        verification_evidence = evidence,
    )
    db.session.add(appt)
    return appt


# ── Flask route decorators ────────────────────────────────────────────────────

def require_platform_admin(f):
    """
    Route decorator: require an active PLATFORM_ADMIN session.

    The X-Admin-Token bypass has been permanently removed (M4 correction).
    Real authenticated sessions are required in every environment.

    Unauthenticated requests are redirected to the login page with a next= param.
    Authenticated non-admin requests receive 403.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        from flask import request as _req  # noqa: PLC0415

        if (current_user.is_authenticated
                and current_user.account_status == AccountStatus.ACTIVE
                and user_is_platform_admin(current_user.id)):
            return f(*args, **kwargs)

        if not current_user.is_authenticated:
            return redirect(url_for("auth.login", next=_req.path))

        abort(403)
    return decorated


def require_role(role_name: str, unit_id_arg: str = "unit_id"):
    """
    Route decorator factory.

    Checks that the current user holds the given role at the unit extracted
    from the route keyword argument named `unit_id_arg`.  Falls back to a
    `unit_id` query param if not in kwargs.

    Usage:
        @require_role("PRINCIPAL")
        def my_route(unit_id):
            ...
    """
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if not current_user.is_authenticated:
                from flask import request as _req  # noqa: PLC0415
                return redirect(url_for("auth.login", next=_req.path))
            if current_user.account_status != AccountStatus.ACTIVE:
                return redirect(url_for("auth.approval_status"))

            uid = kwargs.get(unit_id_arg) or request_unit_id()
            if uid is None:
                abort(400)
            if not user_has_role(current_user.id, role_name, uid):
                abort(403)
            return f(*args, **kwargs)
        return decorated
    return decorator


def require_permission(permission_code: str, unit_id_arg: str = "unit_id"):
    """
    Route decorator factory — checks a specific permission code.
    Handles both unit-scoped and platform-scoped (unit_id=None) permissions.
    """
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if not current_user.is_authenticated:
                from flask import request as _req  # noqa: PLC0415
                return redirect(url_for("auth.login", next=_req.path))
            if current_user.account_status != AccountStatus.ACTIVE:
                return redirect(url_for("auth.approval_status"))

            if permission_code.startswith("PLATFORM_"):
                uid = None
            else:
                uid = kwargs.get(unit_id_arg) or request_unit_id()
                if uid is None:
                    abort(400)

            if not user_has_permission(current_user.id, permission_code, uid):
                abort(403)
            return f(*args, **kwargs)
        return decorated
    return decorator


def require_verified_student(f):
    """Shorthand: require an active STUDENT role at any unit."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated:
            from flask import request as _req  # noqa: PLC0415
            return redirect(url_for("auth.login", next=_req.path))
        if current_user.account_status != AccountStatus.ACTIVE:
            from app.blueprints.auth.routes import _post_login_redirect  # noqa: PLC0415
            return redirect(_post_login_redirect())
        # Check at least one active STUDENT appointment exists
        now = _now()
        appt = (
            RoleAppointment.query
            .join(Role, RoleAppointment.role_id == Role.id)
            .filter(
                RoleAppointment.user_id  == current_user.id,
                RoleAppointment.status   == AppointmentStatus.ACTIVE,
                RoleAppointment.revoked_at.is_(None),
                Role.name == "STUDENT",
            )
            .first()
        )
        if appt is None:
            abort(403)
        eff_until = _normalise_dt(appt.effective_until)
        if eff_until is not None and eff_until <= now:
            abort(403)
        return f(*args, **kwargs)
    return decorated


def request_unit_id() -> Optional[str]:
    """Extract unit_id from the current request (query param or form field)."""
    from flask import request as _req  # noqa: PLC0415
    return _req.args.get("unit_id") or _req.form.get("unit_id")


# ── Institution-level social boundary helpers ─────────────────────────────────

def get_institution_id_for_unit(unit_id: str) -> Optional[str]:
    """Return the institution_id for a given InstitutionalUnit, or None."""
    from ..models.institution import InstitutionalUnit  # noqa: PLC0415
    unit = db.session.get(InstitutionalUnit, unit_id)
    return unit.institution_id if unit else None


def get_unit_ids_for_institution(institution_id: str) -> list[str]:
    """Return all InstitutionalUnit IDs belonging to an institution."""
    from ..models.institution import InstitutionalUnit  # noqa: PLC0415
    rows = (
        db.session.query(InstitutionalUnit.id)
        .filter_by(institution_id=institution_id, active=True)
        .all()
    )
    return [r[0] for r in rows]


def get_institution_id_for_user(user_id: str) -> Optional[str]:
    """
    Return the institution_id for a user based on their active role appointments.

    A user has at most one institution in the approved product architecture.
    Returns the institution_id of the first active appointment's unit, or None.
    """
    from ..models.institution import InstitutionalUnit  # noqa: PLC0415
    now = _now()
    appts = (
        RoleAppointment.query
        .filter(
            RoleAppointment.user_id   == user_id,
            RoleAppointment.status    == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            RoleAppointment.unit_id.isnot(None),
        )
        .all()
    )
    for appt in appts:
        eff = _normalise_dt(appt.effective_until)
        if eff is None or eff > now:
            unit = db.session.get(InstitutionalUnit, appt.unit_id)
            if unit:
                return unit.institution_id
    return None


def assert_same_institution(user_id_a: str, user_id_b: str) -> None:
    """
    Raise RBACError if the two users do not belong to the same institution.
    Used for institution-level social boundary enforcement.
    """
    inst_a = get_institution_id_for_user(user_id_a)
    inst_b = get_institution_id_for_user(user_id_b)
    if inst_a is None or inst_b is None or inst_a != inst_b:
        raise RBACError("Users are not in the same institution.")


def users_are_same_institution(user_id_a: str, user_id_b: str) -> bool:
    """Return True if both users belong to the same institution."""
    inst_a = get_institution_id_for_user(user_id_a)
    inst_b = get_institution_id_for_user(user_id_b)
    return inst_a is not None and inst_b is not None and inst_a == inst_b


def assert_viewer_in_institution(viewer_id: str, institution_id: str) -> None:
    """
    Abort 403 if the viewer does not belong to the given institution.
    Used for institution-level access guard on social routes.
    """
    inst = get_institution_id_for_user(viewer_id)
    if inst != institution_id:
        abort(403)

def require_active_user(f):
    """
    Decorator: requires the current user to be authenticated AND to have
    account_status == ACTIVE.

    Applied to every M5 profile, photo-serving, and discovery route instead
    of bare @login_required.

    Security guarantee:
      user_loader returns db.session.get(User, user_id), which issues a fresh
      SELECT on each request.  current_user.account_status therefore reflects
      the current database value.  A post-login suspension or deactivation is
      detected on the very next request that hits this guard.

      This guard does NOT rely on Flask-Login automatically rechecking is_active.
      The account_status check is explicit and independent (consistent with the
      pattern in require_role, require_permission, require_verified_student).

    Responses:
      Unauthenticated         → 302 redirect to login (with next= param)
      Authenticated, non-ACTIVE → 403 Forbidden
        (A redirect to _post_login_redirect() would loop for SUSPENDED/DEACTIVATED
        since those statuses have no defined redirect target in that helper.)
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login", next=_flask_request.path))
        # Check account status.  user_loader already issued a fresh SELECT so
        # current_user reflects current DB state.  The expire+reload pattern had
        # issues with nested test client contexts; a direct attribute read is safe.
        if current_user.account_status != AccountStatus.ACTIVE:
            abort(403)
        return f(*args, **kwargs)
    return decorated

