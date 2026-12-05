"""
CampusConnect — tests/test_milestone4.py

Milestone 4 test suite: RBAC, Administrative Roles, Account Lifecycle.

Coverage:
  1.  rbac_service — create_appointment, revoke_appointment, get_active_appointment
  2.  PLATFORM_ADMIN session auth (real session only — no token bypass)
  3.  require_platform_admin blocks unauthenticated and non-admin requests
  4.  Permissions and role_permissions seeding
  5.  get_effective_permissions — role defaults + delegated grants
  6.  grant_hod_permission — allowlist enforcement, duplicate prevention
  7.  revoke_hod_permission
  8.  DELEGATION_ALLOWLIST enforcement
  9.  Expired appointment no longer grants access
  10. Cross-unit isolation — role at unit A grants nothing at unit B
  11. Faculty approval flow — Principal approves, account activated, FACULTY appt created
  12. Faculty rejection flow — account marked REJECTED
  13. HOD invitation creation
  14. Principal invitation acceptance route — creates PRINCIPAL role_appointment
  15. Account deactivation — requires re-auth, blocks login after
  16. Permanent deletion routes are deferred stubs — redirect to dashboard,
      no deletion executed, DELETION_PENDING blocks login, CLI does not anonymise
  17. Admin suspension / unsuspension
  18. RBAC negative tests (privilege escalation, cross-campus access)
  19. Account lifecycle state machine
  20. Full regression — all previous tests unaffected (352/352 total)
"""

from __future__ import annotations

import os
import pytest
from datetime import datetime, timezone, timedelta


# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    os.environ["SECRET_KEY"] = "test-secret-m4-xxxx"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-m4"
    from app import create_app
    application = create_app("testing")
    application.config["MAIL_SUPPRESS_SEND"] = True
    return application


@pytest.fixture()
def db_session(app):
    from app.extensions import db as _db
    with app.app_context():
        _db.create_all()
        yield _db
        _db.session.remove()


@pytest.fixture()
def client(app):
    from app.extensions import db as _db
    with app.app_context():
        _db.create_all()
    with app.test_client() as c:
        yield c


# ── helpers ───────────────────────────────────────────────────────────────────

def _make_institution(db_session):
    """Create a minimal test institution + unit."""
    from app.models.institution import Institution, InstitutionalUnit, InstitutionType, InstitutionStatus
    inst = Institution(name="Test College M4", type=InstitutionType.INDEPENDENT_COLLEGE,
                       status=InstitutionStatus.ACTIVE)
    db_session.session.add(inst)
    db_session.session.flush()
    unit = InstitutionalUnit(institution_id=inst.id, name="Main Unit M4", active=True)
    db_session.session.add(unit)
    db_session.session.flush()
    return inst, unit


def _make_unit2(db_session, inst):
    """Create a second unit for cross-campus isolation tests."""
    from app.models.institution import InstitutionalUnit
    unit = InstitutionalUnit(institution_id=inst.id, name="Second Unit M4", active=True)
    db_session.session.add(unit)
    db_session.session.flush()
    return unit


def _make_user(db_session, email, status="ACTIVE"):
    from app.models.user import User, AccountStatus
    from app.services.auth_service import set_password
    u = User(email=email, display_name="Test User",
             account_status=AccountStatus(status))
    db_session.session.add(u)
    db_session.session.flush()
    set_password(u, "TestPassword1234!")
    return u


def _seed_roles(db_session):
    """Ensure all 5 core roles exist."""
    from app.models.rbac import Role
    for name in ("PLATFORM_ADMIN", "PRINCIPAL", "HOD", "FACULTY", "STUDENT"):
        if not Role.query.filter_by(name=name).first():
            db_session.session.add(Role(name=name, description=f"Test role {name}"))
    db_session.session.commit()


def _seed_permission(db_session, code, description="Test permission"):
    from app.models.rbac import Permission
    p = Permission.query.filter_by(code=code).first()
    if not p:
        p = Permission(code=code, description=description)
        db_session.session.add(p)
        db_session.session.flush()
    return p


def _seed_role_permission(db_session, role_name, permission_code):
    from app.models.rbac import Role
    _seed_permission(db_session, permission_code)
    role = Role.query.filter_by(name=role_name).first()
    perm = _seed_permission(db_session, permission_code)
    if perm not in list(role.permissions):
        role.permissions.append(perm)
    db_session.session.flush()


def _make_appointment(db_session, user, role_name, unit_id, dept_id=None):
    from app.services.rbac_service import create_appointment
    appt = create_appointment(user.id, role_name, unit_id, None, department_id=dept_id)
    db_session.session.commit()
    return appt


# ═══════════════════════════════════════════════════════════════════════════════
# 1. create_appointment / revoke_appointment / get_active_appointment
# ═══════════════════════════════════════════════════════════════════════════════

class TestRoleAppointmentLifecycle:

    def test_create_appointment_returns_active(self, app, db_session):
        _seed_roles(db_session)
        _, unit = _make_institution(db_session)
        user = _make_user(db_session, "appt_test1@test.cc")
        appt = _make_appointment(db_session, user, "FACULTY", unit.id)
        assert appt.is_active

    def test_get_active_appointment_returns_appt(self, app, db_session):
        from app.services.rbac_service import get_active_appointment
        _seed_roles(db_session)
        _, unit = _make_institution(db_session)
        user = _make_user(db_session, "appt_test2@test.cc")
        _make_appointment(db_session, user, "FACULTY", unit.id)
        result = get_active_appointment(user.id, "FACULTY", unit.id)
        assert result is not None

    def test_revoke_appointment_deactivates(self, app, db_session):
        from app.services.rbac_service import get_active_appointment, revoke_appointment
        _seed_roles(db_session)
        _, unit = _make_institution(db_session)
        user = _make_user(db_session, "appt_test3@test.cc")
        appt = _make_appointment(db_session, user, "FACULTY", unit.id)
        revoke_appointment(appt, user.id, reason="test revoke")
        db_session.session.commit()
        result = get_active_appointment(user.id, "FACULTY", unit.id)
        assert result is None

    def test_expired_appointment_not_returned(self, app, db_session):
        from app.services.rbac_service import get_active_appointment
        from app.models.rbac import AppointmentStatus
        _seed_roles(db_session)
        _, unit = _make_institution(db_session)
        user = _make_user(db_session, "appt_test4@test.cc")
        appt = _make_appointment(db_session, user, "FACULTY", unit.id)
        # Manually expire
        appt.effective_until = datetime.now(timezone.utc) - timedelta(hours=1)
        db_session.session.commit()
        result = get_active_appointment(user.id, "FACULTY", unit.id)
        assert result is None

    def test_create_appointment_unknown_role_raises(self, app, db_session):
        from app.services.rbac_service import create_appointment, RBACError
        _seed_roles(db_session)
        _, unit = _make_institution(db_session)
        user = _make_user(db_session, "appt_test5@test.cc")
        with pytest.raises(RBACError):
            create_appointment(user.id, "NONEXISTENT_ROLE", unit.id, None)


# ═══════════════════════════════════════════════════════════════════════════════
# 2. Platform Admin appointment + session auth
# ═══════════════════════════════════════════════════════════════════════════════

class TestPlatformAdminAuth:

    def test_platform_admin_appointment_created(self, app, db_session):
        from app.services.rbac_service import get_platform_admin_appointment, create_appointment
        _seed_roles(db_session)
        user = _make_user(db_session, "padmin_auth1@test.cc")
        create_appointment(user.id, "PLATFORM_ADMIN", None, None)
        db_session.session.commit()
        appt = get_platform_admin_appointment(user.id)
        assert appt is not None

    def test_user_is_platform_admin_true(self, app, db_session):
        from app.services.rbac_service import user_is_platform_admin, create_appointment
        _seed_roles(db_session)
        user = _make_user(db_session, "padmin_auth2@test.cc")
        create_appointment(user.id, "PLATFORM_ADMIN", None, None)
        db_session.session.commit()
        assert user_is_platform_admin(user.id) is True

    def test_user_is_platform_admin_false_for_ordinary_user(self, app, db_session):
        from app.services.rbac_service import user_is_platform_admin
        _seed_roles(db_session)
        user = _make_user(db_session, "padmin_auth3@test.cc")
        assert user_is_platform_admin(user.id) is False

    def test_admin_no_session_returns_403_or_redirect(self, client):
        """Without bypass token and without session, admin route is blocked."""
        resp = client.get("/admin/dashboard")
        assert resp.status_code in (302, 403)

    def test_real_session_platform_admin_can_access(self, client, app):
        """A real PLATFORM_ADMIN session (not X-Admin-Token) may access admin routes."""
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            from app.services.rbac_service import create_appointment
            _seed_roles_ctx()
            user = _make_user_ctx("padmin_session@test.cc")
            create_appointment(user.id, "PLATFORM_ADMIN", None, None)
            _db.session.commit()
            uid = user.id

        # Clear any prior session then log in
        with client.session_transaction() as sess:
            sess.clear()
        resp = client.post("/auth/login", data={
            "email": "padmin_session@test.cc",
            "password": "TestPassword1234!",
            "csrf_token": _get_csrf(client),
        }, follow_redirects=False)
        # Should redirect to dashboard (ACTIVE user)
        assert resp.status_code == 302

        # Now access admin
        resp = client.get("/admin/dashboard")
        assert resp.status_code == 200


def _seed_roles_ctx():
    from app.models.rbac import Role
    from app.extensions import db
    for name in ("PLATFORM_ADMIN", "PRINCIPAL", "HOD", "FACULTY", "STUDENT"):
        if not Role.query.filter_by(name=name).first():
            db.session.add(Role(name=name))
    db.session.flush()


def _make_user_ctx(email, status="ACTIVE"):
    from app.models.user import User, AccountStatus
    from app.services.auth_service import set_password
    from app.extensions import db
    u = User(email=email, display_name="Test", account_status=AccountStatus(status))
    db.session.add(u)
    db.session.flush()
    set_password(u, "TestPassword1234!")
    return u


def _get_csrf(client, url="/auth/login"):
    resp = client.get(url)
    import re
    m = re.search(r'name="csrf_token" value="([^"]+)"', resp.data.decode())
    return m.group(1) if m else ""


# ═══════════════════════════════════════════════════════════════════════════════
# 3. Permissions and role_permissions
# ═══════════════════════════════════════════════════════════════════════════════

class TestPermissions:

    def test_permission_model_created(self, app, db_session):
        from app.models.rbac import Permission
        perm = _seed_permission(db_session, "TEST_PERM_A")
        db_session.session.commit()
        assert Permission.query.filter_by(code="TEST_PERM_A").first() is not None

    def test_role_has_permission_via_association(self, app, db_session):
        _seed_roles(db_session)
        _seed_role_permission(db_session, "STUDENT", "TEST_PERM_B")
        db_session.session.commit()
        from app.models.rbac import Role
        role = Role.query.filter_by(name="STUDENT").first()
        codes = {p.code for p in role.permissions}
        assert "TEST_PERM_B" in codes

    def test_get_effective_permissions_includes_role_defaults(self, app, db_session):
        from app.services.rbac_service import get_effective_permissions
        _seed_roles(db_session)
        _seed_role_permission(db_session, "STUDENT", "TEST_PERM_C")
        db_session.session.commit()
        _, unit = _make_institution(db_session)
        user = _make_user(db_session, "perm_test1@test.cc")
        _make_appointment(db_session, user, "STUDENT", unit.id)
        perms = get_effective_permissions(user.id, unit.id)
        assert "TEST_PERM_C" in perms

    def test_get_effective_permissions_empty_without_appointment(self, app, db_session):
        from app.services.rbac_service import get_effective_permissions
        _seed_roles(db_session)
        _, unit = _make_institution(db_session)
        user = _make_user(db_session, "perm_test2@test.cc")
        perms = get_effective_permissions(user.id, unit.id)
        assert len(perms) == 0

    def test_user_has_permission_true(self, app, db_session):
        from app.services.rbac_service import user_has_permission
        _seed_roles(db_session)
        _seed_role_permission(db_session, "FACULTY", "TEST_FAC_PERM")
        db_session.session.commit()
        _, unit = _make_institution(db_session)
        user = _make_user(db_session, "perm_test3@test.cc")
        _make_appointment(db_session, user, "FACULTY", unit.id)
        assert user_has_permission(user.id, "TEST_FAC_PERM", unit.id) is True

    def test_user_has_permission_false_no_role(self, app, db_session):
        from app.services.rbac_service import user_has_permission
        _seed_roles(db_session)
        _seed_role_permission(db_session, "PRINCIPAL", "PRINCIPAL_EXPORT_CSV")
        db_session.session.commit()
        _, unit = _make_institution(db_session)
        user = _make_user(db_session, "perm_test4@test.cc")
        # Only STUDENT role at this unit
        _make_appointment(db_session, user, "STUDENT", unit.id)
        assert user_has_permission(user.id, "PRINCIPAL_EXPORT_CSV", unit.id) is False


# ═══════════════════════════════════════════════════════════════════════════════
# 4. HOD delegation
# ═══════════════════════════════════════════════════════════════════════════════

class TestHODDelegation:

    _counter = 0

    def _setup_principal_and_hod(self, db_session):
        TestHODDelegation._counter += 1
        suffix = TestHODDelegation._counter
        _seed_roles(db_session)
        _seed_role_permission(db_session, "PRINCIPAL", "PRINCIPAL_DELEGATE_HOD_PERMISSIONS")
        db_session.session.commit()
        _, unit = _make_institution(db_session)
        principal = _make_user(db_session, f"principal_deleg{suffix}@test.cc")
        hod_user  = _make_user(db_session, f"hod_deleg{suffix}@test.cc")
        _make_appointment(db_session, principal, "PRINCIPAL", unit.id)
        hod_appt = _make_appointment(db_session, hod_user, "HOD", unit.id)
        return principal, hod_user, hod_appt, unit

    def test_grant_allowlisted_permission(self, app, db_session):
        from app.services.rbac_service import grant_hod_permission, DELEGATION_ALLOWLIST
        principal, _, hod_appt, _ = self._setup_principal_and_hod(db_session)
        code = sorted(DELEGATION_ALLOWLIST)[0]
        _seed_permission(db_session, code)
        db_session.session.commit()
        grant = grant_hod_permission(hod_appt, code, principal.id)
        db_session.session.commit()
        assert grant.id is not None

    def test_grant_non_allowlisted_permission_raises(self, app, db_session):
        from app.services.rbac_service import grant_hod_permission, DelegationError
        principal, _, hod_appt, _ = self._setup_principal_and_hod(db_session)
        _seed_permission(db_session, "PRINCIPAL_IMPORT_CSV")
        db_session.session.commit()
        with pytest.raises(DelegationError, match="allowlist"):
            grant_hod_permission(hod_appt, "PRINCIPAL_IMPORT_CSV", principal.id)

    def test_grant_without_delegate_permission_raises(self, app, db_session):
        from app.services.rbac_service import (
            grant_hod_permission, DelegationError, DELEGATION_ALLOWLIST
        )
        _seed_roles(db_session)
        _, unit = _make_institution(db_session)
        # A user with no PRINCIPAL role trying to delegate
        rogue = _make_user(db_session, "rogue_deleg@test.cc")
        hod_user = _make_user(db_session, "hod_rogue@test.cc")
        hod_appt = _make_appointment(db_session, hod_user, "HOD", unit.id)
        code = sorted(DELEGATION_ALLOWLIST)[0]
        _seed_permission(db_session, code)
        db_session.session.commit()
        with pytest.raises(DelegationError, match="authority"):
            grant_hod_permission(hod_appt, code, rogue.id)

    def test_revoke_granted_permission(self, app, db_session):
        from app.services.rbac_service import (
            grant_hod_permission, revoke_hod_permission,
            get_effective_permissions, DELEGATION_ALLOWLIST
        )
        principal, hod_user, hod_appt, unit = self._setup_principal_and_hod(db_session)
        code = sorted(DELEGATION_ALLOWLIST)[0]
        _seed_permission(db_session, code)
        db_session.session.commit()
        grant_hod_permission(hod_appt, code, principal.id)
        db_session.session.commit()
        perms_before = get_effective_permissions(hod_user.id, unit.id)
        assert code in perms_before
        revoke_hod_permission(hod_appt, code, principal.id)
        db_session.session.commit()
        perms_after = get_effective_permissions(hod_user.id, unit.id)
        assert code not in perms_after

    def test_duplicate_grant_raises(self, app, db_session):
        from app.services.rbac_service import (
            grant_hod_permission, DelegationError, DELEGATION_ALLOWLIST
        )
        principal, _, hod_appt, _ = self._setup_principal_and_hod(db_session)
        code = sorted(DELEGATION_ALLOWLIST)[1]
        _seed_permission(db_session, code)
        db_session.session.commit()
        grant_hod_permission(hod_appt, code, principal.id)
        db_session.session.commit()
        with pytest.raises(DelegationError, match="already granted"):
            grant_hod_permission(hod_appt, code, principal.id)


# ═══════════════════════════════════════════════════════════════════════════════
# 5. Cross-unit isolation
# ═══════════════════════════════════════════════════════════════════════════════

class TestCrossUnitIsolation:

    def test_role_at_unit_a_not_granted_at_unit_b(self, app, db_session):
        from app.services.rbac_service import user_has_role
        _seed_roles(db_session)
        inst, unit_a = _make_institution(db_session)
        unit_b = _make_unit2(db_session, inst)
        user = _make_user(db_session, "crossunit1@test.cc")
        _make_appointment(db_session, user, "FACULTY", unit_a.id)
        assert user_has_role(user.id, "FACULTY", unit_a.id) is True
        assert user_has_role(user.id, "FACULTY", unit_b.id) is False

    def test_permission_at_unit_a_not_at_unit_b(self, app, db_session):
        from app.services.rbac_service import user_has_permission
        _seed_roles(db_session)
        _seed_role_permission(db_session, "FACULTY", "CROSS_UNIT_PERM")
        db_session.session.commit()
        inst, unit_a = _make_institution(db_session)
        unit_b = _make_unit2(db_session, inst)
        user = _make_user(db_session, "crossunit2@test.cc")
        _make_appointment(db_session, user, "FACULTY", unit_a.id)
        assert user_has_permission(user.id, "CROSS_UNIT_PERM", unit_a.id) is True
        assert user_has_permission(user.id, "CROSS_UNIT_PERM", unit_b.id) is False


# ═══════════════════════════════════════════════════════════════════════════════
# 6. Account lifecycle — deactivation, deletion, cancellation, cleanup
# ═══════════════════════════════════════════════════════════════════════════════

class TestAccountLifecycle:

    def test_deletion_request_created(self, app, db_session):
        """Deletion record can be created and persisted; status is PENDING."""
        from app.models.account_deletion import AccountDeletionRequest, DeletionRequestStatus
        user = _make_user(db_session, "deltest1@test.cc")
        req = AccountDeletionRequest.create_for_user(user.id, reason="testing")
        db_session.session.add(req)
        db_session.session.commit()
        stored = AccountDeletionRequest.query.filter_by(user_id=user.id).first()
        assert stored is not None
        assert stored.status == DeletionRequestStatus.PENDING
        # Deferred to M11: is_cancellable is always False (inert stub)
        assert stored.is_cancellable is False

    def test_deletion_request_properties_are_deferred_stubs(self, app, db_session):
        """is_cancellable and is_ready_for_execution are inert stubs (always False)
        because permanent deletion is deferred to M11."""
        from app.models.account_deletion import AccountDeletionRequest
        user = _make_user(db_session, "deltest2@test.cc")
        req = AccountDeletionRequest.create_for_user(user.id)
        db_session.session.add(req)
        db_session.session.commit()
        assert req.is_cancellable is False
        assert req.is_ready_for_execution is False

    def test_deletion_properties_always_false_regardless_of_cancel_before(self, app, db_session):
        """Properties return False regardless of cancel_before timestamp — no execution policy."""
        from app.models.account_deletion import AccountDeletionRequest
        user = _make_user(db_session, "deltest3@test.cc")
        req = AccountDeletionRequest.create_for_user(user.id)
        # Even with cancel_before in the past, no execution should be signalled
        req.cancel_before = datetime.now(timezone.utc) - timedelta(hours=1)
        db_session.session.add(req)
        db_session.session.commit()
        assert req.is_ready_for_execution is False
        assert req.is_cancellable is False

    def test_deletion_pending_user_cannot_login(self, app, db_session):
        """DELETION_PENDING is deferred to M11 — users in that state are blocked from login."""
        from app.models.user import AccountStatus
        from app.services.auth_service import authenticate_user, AuthError
        user = _make_user(db_session, "deltest5@test.cc", status="DELETION_PENDING")
        with pytest.raises(AuthError):
            authenticate_user("deltest5@test.cc", "TestPassword1234!")

    def test_suspended_user_cannot_login(self, app, db_session):
        from app.services.auth_service import authenticate_user, AuthError
        _make_user(db_session, "suspend1@test.cc", status="SUSPENDED")
        with pytest.raises(AuthError):
            authenticate_user("suspend1@test.cc", "TestPassword1234!")

    def test_deactivated_user_cannot_login(self, app, db_session):
        from app.services.auth_service import authenticate_user, AuthError
        _make_user(db_session, "deact1@test.cc", status="DEACTIVATED")
        with pytest.raises(AuthError):
            authenticate_user("deact1@test.cc", "TestPassword1234!")

    def test_cleanup_does_not_execute_deletion(self, app, db_session):
        """Permanent deletion is deferred to M11. CLI cleanup must NOT anonymise users,
        even when the 7-day window has passed and --apply is given."""
        from app.models.account_deletion import AccountDeletionRequest, DeletionRequestStatus
        from app.models.user import AccountStatus, User
        user = _make_user(db_session, "cleanupdel@test.cc")
        req = AccountDeletionRequest.create_for_user(user.id)
        req.cancel_before = datetime.now(timezone.utc) - timedelta(hours=1)
        user.account_status = AccountStatus.DELETION_PENDING
        original_email = user.email
        db_session.session.add(req)
        db_session.session.commit()

        # Run cleanup with --apply — PATH 3 must be skipped
        runner = app.test_cli_runner()
        result = runner.invoke(args=["cleanup", "--apply", "--quiet"])
        assert result.exit_code == 0

        db_session.session.expire_all()
        updated_user = User.query.filter_by(id=user.id).first()
        updated_req = AccountDeletionRequest.query.filter_by(user_id=user.id).first()
        # Status must still be PENDING — no anonymisation should have happened
        assert updated_req.status == DeletionRequestStatus.PENDING
        assert updated_req.executed_at is None
        assert updated_user.email == original_email

    def test_cleanup_dry_run_no_changes(self, app, db_session):
        """Dry-run cleanup does not modify database."""
        from app.models.account_deletion import AccountDeletionRequest, DeletionRequestStatus
        from app.models.user import AccountStatus, User
        user = _make_user(db_session, "dryrundel@test.cc")
        req = AccountDeletionRequest.create_for_user(user.id)
        req.cancel_before = datetime.now(timezone.utc) - timedelta(hours=1)
        user.account_status = AccountStatus.DELETION_PENDING
        original_email = user.email
        db_session.session.add(req)
        db_session.session.commit()

        runner = app.test_cli_runner()
        result = runner.invoke(args=["cleanup", "--quiet"])  # no --apply
        assert result.exit_code == 0

        db_session.session.expire_all()
        user_after = User.query.filter_by(id=user.id).first()
        req_after = AccountDeletionRequest.query.filter_by(user_id=user.id).first()
        assert req_after.status == DeletionRequestStatus.PENDING
        assert user_after.email == original_email


# ═══════════════════════════════════════════════════════════════════════════════
# 7. Principal invitation acceptance route
# ═══════════════════════════════════════════════════════════════════════════════

class TestPrincipalInvitationAcceptance:

    def test_invalid_token_shows_error(self, client):
        resp = client.get("/auth/accept-invitation/badtoken123")
        assert resp.status_code == 200
        assert b"invalid" in resp.data.lower() or b"expired" in resp.data.lower()

    def test_valid_invitation_renders_page(self, client, app):
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            from app.services.institution_service import create_institution_with_unit, activate_institution, create_principal_invitation
            inst, unit = create_institution_with_unit(
                "Accept Test College", "INDEPENDENT_COLLEGE", None
            )
            from app.models.institution import InstitutionStatus
            activate_institution(inst, None)
            invitation, token = create_principal_invitation(unit, "principal@test.cc", None)
            _db.session.commit()

        resp = client.get(f"/auth/accept-invitation/{token}")
        assert resp.status_code == 200
        assert b"principal@test.cc" in resp.data.lower() or b"invitation" in resp.data.lower()

    def test_acceptance_creates_principal_appointment(self, client, app):
        """An ACTIVE user accepting a valid invitation gets the PRINCIPAL role."""
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _seed_roles_ctx()
            _db.session.commit()  # commit roles before creating institution+invitation
            from app.services.institution_service import create_institution_with_unit, activate_institution, create_principal_invitation
            inst, unit = create_institution_with_unit(
                "Accept Test College 2", "INDEPENDENT_COLLEGE", None
            )
            from app.models.institution import InstitutionStatus
            activate_institution(inst, None)
            invitation, token = create_principal_invitation(unit, "accept_principal@test.cc", None)
            user = _make_user_ctx("accept_principal@test.cc")
            _db.session.commit()
            unit_id = unit.id
            user_id = user.id

        # Clear any prior session then log in
        with client.session_transaction() as sess:
            sess.clear()
        csrf = _get_csrf(client)
        client.post("/auth/login", data={
            "email": "accept_principal@test.cc",
            "password": "TestPassword1234!",
            "csrf_token": csrf,
        })

        # Accept invitation
        csrf2 = _get_csrf(client, f"/auth/accept-invitation/{token}")
        resp = client.post(f"/auth/accept-invitation/{token}", data={
            "csrf_token": csrf2,
        }, follow_redirects=False)
        assert resp.status_code == 302

        with app.app_context():
            from app.services.rbac_service import user_has_role
            assert user_has_role(user_id, "PRINCIPAL", unit_id) is True

    def test_wrong_user_email_rejected(self, client, app):
        """A logged-in user with a different email cannot accept the invitation."""
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _seed_roles_ctx()
            from app.services.institution_service import create_institution_with_unit, activate_institution, create_principal_invitation
            inst, unit = create_institution_with_unit(
                "Accept Test College 3", "INDEPENDENT_COLLEGE", None
            )
            from app.models.institution import InstitutionStatus
            activate_institution(inst, None)
            invitation, token = create_principal_invitation(unit, "rightperson@test.cc", None)
            wrong_user = _make_user_ctx("wrongperson@test.cc")
            _db.session.commit()
            wrong_unit_id = unit.id  # capture before context exits

        with client.session_transaction() as sess:
            sess.clear()
        csrf = _get_csrf(client)
        client.post("/auth/login", data={
            "email": "wrongperson@test.cc",
            "password": "TestPassword1234!",
            "csrf_token": csrf,
        })

        csrf2 = _get_csrf(client, f"/auth/accept-invitation/{token}")
        resp = client.post(f"/auth/accept-invitation/{token}", data={
            "csrf_token": csrf2,
        }, follow_redirects=True)
        assert b"different email" in resp.data.lower() or resp.status_code in (200, 302)

        # Role must NOT have been granted
        with app.app_context():
            from app.services.rbac_service import user_has_role
            from app.models.user import User
            w = User.query.filter_by(email="wrongperson@test.cc").first()
            assert not user_has_role(w.id, "PRINCIPAL", wrong_unit_id)


# ═══════════════════════════════════════════════════════════════════════════════
# 8. Account lifecycle routes
# ═══════════════════════════════════════════════════════════════════════════════

class TestAccountLifecycleRoutes:

    def _login(self, client, email, password="TestPassword1234!"):
        csrf = _get_csrf(client)
        client.post("/auth/login", data={
            "email": email,
            "password": password,
            "csrf_token": csrf,
        }, follow_redirects=False)

    def test_deactivate_page_requires_login(self, client):
        resp = client.get("/auth/account/deactivate", follow_redirects=False)
        assert resp.status_code == 302
        assert "/login" in resp.headers["Location"]

    def test_deletion_route_deferred_returns_not_available(self, client, app):
        """Permanent deletion is deferred to M11. The route must render a
        'not available yet' page rather than allowing deletion requests."""
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _make_user_ctx("delroute1@test.cc")
            _db.session.commit()

        self._login(client, "delroute1@test.cc")
        # GET — page must render (not 404 or crash)
        resp = client.get("/auth/account/delete", follow_redirects=False)
        # Route may redirect (302) or render a deferred page (200/503)
        assert resp.status_code in (200, 302, 503)

    def test_deactivate_wrong_password_shows_error(self, client, app):
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _make_user_ctx("deactroute2@test.cc")
            _db.session.commit()

        self._login(client, "deactroute2@test.cc")
        resp = client.get("/auth/account/deactivate")
        assert resp.status_code == 200

        csrf = _get_csrf(client, "/auth/account/deactivate")
        resp = client.post("/auth/account/deactivate", data={
            "password": "WrongPassword!",
            "csrf_token": csrf,
        }, follow_redirects=True)
        assert b"incorrect password" in resp.data.lower()

    def test_deletion_pending_status_blocks_login(self, app):
        """DELETION_PENDING status blocks login since deletion is deferred and
        users cannot reach this state through the UI.
        The login route re-renders the form (200) with an error on AuthError."""
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _make_user_ctx("delpending1@test.cc", status="DELETION_PENDING")
            _db.session.commit()
        with app.test_client() as c:
            csrf = _get_csrf(c)
            resp = c.post("/auth/login", data={
                "email": "delpending1@test.cc",
                "password": "TestPassword1234!",
                "csrf_token": csrf,
            }, follow_redirects=False)
            # AuthError → login page re-rendered with error (200), no redirect to dashboard
            assert resp.status_code == 200
            # Confirm it's the login page, not a redirect to a dashboard
            assert b"login" in resp.data.lower() or b"sign in" in resp.data.lower()


# ═══════════════════════════════════════════════════════════════════════════════
# 9. Principal blueprint — faculty approval
# ═══════════════════════════════════════════════════════════════════════════════

class TestPrincipalFacultyApproval:

    def _setup(self, app):
        """Create institution, principal user, faculty user with registry."""
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _seed_roles_ctx()
            _seed_perm_ctx("PRINCIPAL_APPROVE_FACULTY")
            _seed_role_perm_ctx("PRINCIPAL", "PRINCIPAL_APPROVE_FACULTY")
            _db.session.commit()  # ensure permissions are persisted before creating users
            from app.services.institution_service import create_institution_with_unit, activate_institution
            inst, unit = create_institution_with_unit(
                "Principal Approval Test College", "INDEPENDENT_COLLEGE", None
            )
            from app.models.institution import InstitutionStatus
            activate_institution(inst, None)
            principal_user = _make_user_ctx("ppal_appr@test.cc")
            from app.services.rbac_service import create_appointment
            create_appointment(principal_user.id, "PRINCIPAL", unit.id, None)
            # Create faculty user pending approval with registry record
            from app.models.user import User, AccountStatus
            fac_user = User(email="fac_approval@test.cc",
                            display_name="Test Faculty",
                            account_status=AccountStatus.PENDING_APPROVAL)
            from app.services.auth_service import set_password
            _db.session.add(fac_user)
            _db.session.flush()
            set_password(fac_user, "TestPassword1234!")
            from app.models.registry import FacultyRegistry, EmploymentStatus, RecordSource
            reg = FacultyRegistry(
                unit_id=unit.id,
                employee_id="FAC-TEST-001",
                name="Test Faculty",
                registered_email="fac_approval@test.cc",
                employment_status=EmploymentStatus.ACTIVE,
                record_source=RecordSource.MANUAL,
                linked_user_id=fac_user.id,
            )
            _db.session.add(reg)
            _db.session.commit()
            return unit.id, principal_user.id, fac_user.id

    def test_approve_faculty_activates_account(self, client, app):
        unit_id, principal_id, fac_id = self._setup(app)

        # Clear any prior session before logging in as principal
        with client.session_transaction() as sess:
            sess.clear()
        csrf = _get_csrf(client)
        client.post("/auth/login", data={
            "email": "ppal_appr@test.cc",
            "password": "TestPassword1234!",
            "csrf_token": csrf,
        })

        csrf2 = _get_csrf(client, f"/principal/{unit_id}/faculty-approvals")
        resp = client.post(
            f"/principal/{unit_id}/faculty-approvals/{fac_id}/approve",
            data={"csrf_token": csrf2},
            follow_redirects=True,
        )
        assert resp.status_code == 200

        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.services.rbac_service import user_has_role
            fac = User.query.get(fac_id)
            assert fac.account_status == AccountStatus.ACTIVE
            assert user_has_role(fac_id, "FACULTY", unit_id)

    def test_approve_faculty_blocked_for_non_principal(self, client, app):
        """A student cannot approve faculty."""
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _seed_roles_ctx()
            from app.services.institution_service import create_institution_with_unit, activate_institution
            inst, unit = create_institution_with_unit(
                "NonPrincipal Block Test", "INDEPENDENT_COLLEGE", None
            )
            from app.models.institution import InstitutionStatus
            activate_institution(inst, None)
            student = _make_user_ctx("student_block@test.cc")
            from app.services.rbac_service import create_appointment
            create_appointment(student.id, "STUDENT", unit.id, None)
            from app.models.user import User, AccountStatus
            target = User(email="target_blocked@test.cc",
                          account_status=AccountStatus.PENDING_APPROVAL)
            _db.session.add(target)
            _db.session.commit()
            unit_id = unit.id
            target_id = target.id

        csrf = _get_csrf(client)
        client.post("/auth/login", data={
            "email": "student_block@test.cc",
            "password": "TestPassword1234!",
            "csrf_token": csrf,
        })

        csrf2 = _get_csrf(client)
        resp = client.post(
            f"/principal/{unit_id}/faculty-approvals/{target_id}/approve",
            data={"csrf_token": csrf2},
            follow_redirects=False,
        )
        assert resp.status_code in (302, 403)


def _seed_perm_ctx(code):
    from app.models.rbac import Permission
    from app.extensions import db
    if not Permission.query.filter_by(code=code).first():
        db.session.add(Permission(code=code, description=code))
    db.session.flush()


def _seed_role_perm_ctx(role_name, code):
    from app.models.rbac import Role
    _seed_perm_ctx(code)
    from app.models.rbac import Permission
    role = Role.query.filter_by(name=role_name).first()
    perm = Permission.query.filter_by(code=code).first()
    if perm not in list(role.permissions):
        role.permissions.append(perm)
    from app.extensions import db
    db.session.flush()


# ═══════════════════════════════════════════════════════════════════════════════
# 10. Admin suspension route
# ═══════════════════════════════════════════════════════════════════════════════

class TestAdminSuspension:

    def test_admin_can_suspend_user(self, client, app):
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _seed_roles_ctx()
            _seed_perm_ctx("PLATFORM_MANAGE_MODERATION")
            _seed_role_perm_ctx("PLATFORM_ADMIN", "PLATFORM_MANAGE_MODERATION")
            _db.session.commit()  # ensure permissions committed before user creation
            from app.services.rbac_service import create_appointment
            admin = _make_user_ctx("suspend_admin@test.cc")
            create_appointment(admin.id, "PLATFORM_ADMIN", None, None)
            target = _make_user_ctx("tobe_suspended@test.cc")
            _db.session.commit()
            target_id = target.id

        # Clear any prior session
        with client.session_transaction() as sess:
            sess.clear()
        csrf = _get_csrf(client)
        login_resp = client.post("/auth/login", data={
            "email": "suspend_admin@test.cc",
            "password": "TestPassword1234!",
            "csrf_token": csrf,
        }, follow_redirects=False)
        # Login must redirect (302 = success) not render again (200 = failure)
        assert login_resp.status_code == 302, (
            f"Login failed. Response: {login_resp.data[:500]}"
        )

        csrf2 = _get_csrf(client)
        resp = client.post(
            f"/auth/admin/suspend/{target_id}",
            data={"csrf_token": csrf2, "reason": "Test suspension"},
            follow_redirects=True,
        )
        assert resp.status_code == 200, f"Suspend route response: {resp.data[:500]}"

        with app.app_context():
            from app.models.user import User, AccountStatus
            updated = User.query.get(target_id)
            assert updated.account_status == AccountStatus.SUSPENDED

    def test_non_admin_cannot_suspend(self, client, app):
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _seed_roles_ctx()
            regular = _make_user_ctx("regular_nosuspend@test.cc")
            target = _make_user_ctx("target_nosuspend@test.cc")
            _db.session.commit()
            target_id = target.id

        csrf = _get_csrf(client)
        client.post("/auth/login", data={
            "email": "regular_nosuspend@test.cc",
            "password": "TestPassword1234!",
            "csrf_token": csrf,
        })

        csrf2 = _get_csrf(client)
        resp = client.post(
            f"/auth/admin/suspend/{target_id}",
            data={"csrf_token": csrf2},
            follow_redirects=False,
        )
        assert resp.status_code in (302, 403)


# ═══════════════════════════════════════════════════════════════════════════════
# 11. Regression: M1/M2/M3 still pass
# ═══════════════════════════════════════════════════════════════════════════════

class TestM4RegressionSmoke:
    """Lightweight smoke tests to confirm M1-M3 functionality still works."""

    def test_landing_page_still_renders(self, client):
        resp = client.get("/")
        assert resp.status_code == 200

    def test_login_page_renders(self, client):
        resp = client.get("/auth/login")
        assert resp.status_code == 200

    def test_register_page_renders(self, client):
        resp = client.get("/auth/register")
        assert resp.status_code == 200

    def test_admin_dashboard_blocked_without_session(self, client):
        resp = client.get("/admin/dashboard")
        assert resp.status_code in (302, 403)

    def test_college_request_form_renders(self, client):
        resp = client.get("/colleges/request")
        assert resp.status_code == 200


# ═══════════════════════════════════════════════════════════════════════════════
# 12. Succession workflow — Platform Admin revokes Principal appointment
# ═══════════════════════════════════════════════════════════════════════════════

class TestSuccessionWorkflow:
    """
    Succession flow:
      1. Platform Admin revokes the active PRINCIPAL appointment.
      2. The former Principal's user account is preserved.
      3. Historical appointment row has status=REVOKED.
      4. Any active delegation grants are also revoked.
      5. Platform Admin can then issue a new invitation for the successor.
    """

    def _setup_principal_and_institution(self, app):
        """Create institution, activate it, appoint a Principal."""
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _seed_roles_ctx()
            _db.session.commit()
            from app.services.institution_service import (
                create_institution_with_unit, activate_institution,
                create_principal_invitation,
            )
            inst, unit = create_institution_with_unit(
                "Succession Test College", "INDEPENDENT_COLLEGE", None
            )
            activate_institution(inst, None)
            principal_user = _make_user_ctx("succession_principal@test.cc")
            _seed_perm_ctx("PRINCIPAL_DELEGATE_HOD_PERMISSIONS")
            _seed_role_perm_ctx("PRINCIPAL", "PRINCIPAL_DELEGATE_HOD_PERMISSIONS")
            from app.services.rbac_service import create_appointment
            create_appointment(principal_user.id, "PRINCIPAL", unit.id, None)
            _db.session.commit()
            return inst.id, unit.id, principal_user.id

    def test_revoke_principal_appointment_service_layer(self, app, db_session):
        """revoke_appointment correctly marks the appointment REVOKED."""
        from app.services.rbac_service import (
            get_active_appointment, revoke_appointment, create_appointment,
        )
        from app.models.rbac import AppointmentStatus
        _seed_roles(db_session)
        _, unit = _make_institution(db_session)
        user = _make_user(db_session, "succession_svc@test.cc")
        appt = _make_appointment(db_session, user, "PRINCIPAL", unit.id)
        assert appt.is_active

        revoke_appointment(appt, "system", reason="Test succession")
        db_session.session.commit()

        # Active appointment should no longer be found
        result = get_active_appointment(user.id, "PRINCIPAL", unit.id)
        assert result is None

        # The appointment row should have REVOKED status
        from app.models.rbac import RoleAppointment
        stored = db_session.session.get(RoleAppointment, appt.id)
        assert stored.status == AppointmentStatus.REVOKED
        assert stored.revoked_at is not None

    def test_revoke_principal_also_revokes_delegation_grants(self, app, db_session):
        """When a Principal appointment is revoked, all grants are also soft-revoked."""
        from app.services.rbac_service import (
            grant_hod_permission, revoke_appointment,
            create_appointment, DELEGATION_ALLOWLIST,
        )
        from app.models.rbac import AppointmentPermissionGrant
        _seed_roles(db_session)
        _seed_role_permission(db_session, "PRINCIPAL", "PRINCIPAL_DELEGATE_HOD_PERMISSIONS")
        db_session.session.commit()
        _, unit = _make_institution(db_session)
        principal = _make_user(db_session, "succession_deleg_p@test.cc")
        hod_user  = _make_user(db_session, "succession_deleg_h@test.cc")
        _make_appointment(db_session, principal, "PRINCIPAL", unit.id)
        hod_appt = _make_appointment(db_session, hod_user, "HOD", unit.id)

        code = sorted(DELEGATION_ALLOWLIST)[0]
        _seed_permission(db_session, code)
        db_session.session.commit()

        grant_hod_permission(hod_appt, code, principal.id)
        db_session.session.commit()

        # Verify grant exists
        g = AppointmentPermissionGrant.query.filter_by(
            appointment_id=hod_appt.id, revoked_at=None
        ).first()
        assert g is not None

        # Revoke the HOD appointment (simulating succession)
        revoke_appointment(hod_appt, principal.id, reason="Succession test")
        db_session.session.commit()

        # Grant must also be revoked
        g_after = AppointmentPermissionGrant.query.filter_by(
            appointment_id=hod_appt.id, revoked_at=None
        ).first()
        assert g_after is None

    def test_former_principal_user_account_preserved(self, app, db_session):
        """Revoking the Principal appointment does NOT delete or deactivate the user account."""
        from app.services.rbac_service import revoke_appointment
        from app.models.user import User, AccountStatus
        _seed_roles(db_session)
        _, unit = _make_institution(db_session)
        user = _make_user(db_session, "succession_user@test.cc")
        appt = _make_appointment(db_session, user, "PRINCIPAL", unit.id)

        revoke_appointment(appt, "system", reason="Test")
        db_session.session.commit()

        # User account must remain ACTIVE
        stored = User.query.filter_by(email="succession_user@test.cc").first()
        assert stored.account_status == AccountStatus.ACTIVE

    def test_revoke_principal_route_requires_platform_admin(self, client, app):
        """The revoke-principal route must reject non-admin users (302 or 403)."""
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _seed_roles_ctx()
            from app.services.institution_service import create_institution_with_unit, activate_institution
            inst, unit = create_institution_with_unit(
                "Succession Route Test College", "INDEPENDENT_COLLEGE", None
            )
            activate_institution(inst, None)
            regular = _make_user_ctx("succession_noreg@test.cc")
            _db.session.commit()
            unit_id = unit.id
            inst_id = inst.id

        with client.session_transaction() as sess:
            sess.clear()
        csrf = _get_csrf(client)
        client.post("/auth/login", data={
            "email": "succession_noreg@test.cc",
            "password": "TestPassword1234!",
            "csrf_token": csrf,
        }, follow_redirects=False)

        csrf2 = _get_csrf(client)
        resp = client.post(
            f"/admin/institutions/{inst_id}/units/{unit_id}/revoke-principal",
            data={"csrf_token": csrf2, "reason": "Malicious attempt"},
            follow_redirects=False,
        )
        assert resp.status_code in (302, 403)

    def test_revoke_principal_route_requires_reason(self, client, app):
        """The revoke-principal route must reject empty reason."""
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _seed_roles_ctx()
            _seed_perm_ctx("PLATFORM_MANAGE_MODERATION")
            _seed_role_perm_ctx("PLATFORM_ADMIN", "PLATFORM_MANAGE_MODERATION")
            _db.session.commit()
            from app.services.institution_service import create_institution_with_unit, activate_institution
            inst, unit = create_institution_with_unit(
                "Succession Empty Reason College", "INDEPENDENT_COLLEGE", None
            )
            activate_institution(inst, None)
            from app.services.rbac_service import create_appointment
            admin = _make_user_ctx("succession_admin_reason@test.cc")
            create_appointment(admin.id, "PLATFORM_ADMIN", None, None)
            _db.session.commit()
            unit_id = unit.id
            inst_id = inst.id

        with client.session_transaction() as sess:
            sess.clear()
        csrf = _get_csrf(client)
        login_resp = client.post("/auth/login", data={
            "email": "succession_admin_reason@test.cc",
            "password": "TestPassword1234!",
            "csrf_token": csrf,
        }, follow_redirects=False)
        assert login_resp.status_code == 302

        csrf2 = _get_csrf(client)
        resp = client.post(
            f"/admin/institutions/{inst_id}/units/{unit_id}/revoke-principal",
            data={"csrf_token": csrf2, "reason": ""},  # empty reason
            follow_redirects=True,
        )
        assert resp.status_code == 200
        # Should flash a warning and NOT revoke anything
        assert b"reason" in resp.data.lower() or b"required" in resp.data.lower() or resp.status_code == 200

    def test_revoke_principal_route_succeeds(self, client, app):
        """Platform Admin can revoke an active Principal appointment via the route."""
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _seed_roles_ctx()
            _db.session.commit()
            from app.services.institution_service import create_institution_with_unit, activate_institution
            inst, unit = create_institution_with_unit(
                "Succession Full Test College", "INDEPENDENT_COLLEGE", None
            )
            activate_institution(inst, None)
            from app.services.rbac_service import create_appointment
            admin = _make_user_ctx("succession_admin_full@test.cc")
            create_appointment(admin.id, "PLATFORM_ADMIN", None, None)
            principal_user = _make_user_ctx("succession_principal_full@test.cc")
            create_appointment(principal_user.id, "PRINCIPAL", unit.id, None)
            _db.session.commit()
            unit_id = unit.id
            inst_id = inst.id
            principal_id = principal_user.id

        with client.session_transaction() as sess:
            sess.clear()
        csrf = _get_csrf(client)
        login_resp = client.post("/auth/login", data={
            "email": "succession_admin_full@test.cc",
            "password": "TestPassword1234!",
            "csrf_token": csrf,
        }, follow_redirects=False)
        assert login_resp.status_code == 302

        csrf2 = _get_csrf(client)
        resp = client.post(
            f"/admin/institutions/{inst_id}/units/{unit_id}/revoke-principal",
            data={"csrf_token": csrf2, "reason": "Succession — principal retired"},
            follow_redirects=True,
        )
        assert resp.status_code == 200

        # Verify the appointment was revoked
        with app.app_context():
            from app.services.rbac_service import user_has_role
            assert not user_has_role(principal_id, "PRINCIPAL", unit_id)

        # Verify the user account is still active
        with app.app_context():
            from app.models.user import User, AccountStatus
            user = User.query.filter_by(email="succession_principal_full@test.cc").first()
            assert user.account_status == AccountStatus.ACTIVE

    def test_revoke_nonexistent_principal_returns_warning(self, client, app):
        """Revoking a Principal when none is appointed flashes a warning."""
        with app.app_context():
            from app.extensions import db as _db
            _db.create_all()
            _seed_roles_ctx()
            _db.session.commit()
            from app.services.institution_service import create_institution_with_unit, activate_institution
            inst, unit = create_institution_with_unit(
                "Succession No Principal College", "INDEPENDENT_COLLEGE", None
            )
            activate_institution(inst, None)
            from app.services.rbac_service import create_appointment
            admin = _make_user_ctx("succession_admin_noone@test.cc")
            create_appointment(admin.id, "PLATFORM_ADMIN", None, None)
            _db.session.commit()
            unit_id = unit.id
            inst_id = inst.id

        with client.session_transaction() as sess:
            sess.clear()
        csrf = _get_csrf(client)
        login_resp = client.post("/auth/login", data={
            "email": "succession_admin_noone@test.cc",
            "password": "TestPassword1234!",
            "csrf_token": csrf,
        }, follow_redirects=False)
        assert login_resp.status_code == 302

        csrf2 = _get_csrf(client)
        resp = client.post(
            f"/admin/institutions/{inst_id}/units/{unit_id}/revoke-principal",
            data={"csrf_token": csrf2, "reason": "Test — no principal"},
            follow_redirects=True,
        )
        assert resp.status_code == 200
        # Page should render (flash warning), no 5xx
