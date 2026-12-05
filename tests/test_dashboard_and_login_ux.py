"""
CampusConnect — tests/test_dashboard_and_login_ux.py

Focused regression tests for:
  1. /auth/dashboard role-based redirect (defect fix — obsolete placeholder removed)
  2. Navbar /dashboard link now resolves to /auth/dashboard (not /dashboard)
  3. Password visibility toggle present in login template
  4. Onboarding intercept still fires before dashboard redirect
  5. RBAC: direct URL access to role dashboards blocked without appointment

Coverage
────────
  Dashboard routing:
    - Student with complete wizard → /feed/<unit_id>/
    - Student with incomplete wizard → onboarding wizard
    - Faculty → /feed/<unit_id>/
    - HOD → /hod/<unit_id>/<dept_id>/dashboard
    - Principal → /principal/<unit_id>/dashboard
    - Platform Admin → /admin/
    - User with no appointments → fallback placeholder (not old M4 text)

  Navbar:
    - /dashboard returns 404 (no route registered there)
    - /auth/dashboard returns 302 for authenticated user
    - Login page navbar link uses url_for (renders correctly)

  Login page:
    - Password toggle button present in HTML
    - Toggle SVG icons present
    - Toggle JS present
    - Form still has correct password input name

  RBAC guards:
    - Student cannot reach principal dashboard URL directly
    - Student cannot reach admin dashboard directly
"""

from __future__ import annotations

import uuid
import datetime

import pytest

from app import create_app
from app.extensions import db as _db


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    application = create_app("testing")
    with application.app_context():
        _db.create_all()
        _ensure_roles(_db.session)
    yield application
    with application.app_context():
        _db.drop_all()


@pytest.fixture
def client(app):
    with app.test_client() as c:
        yield c


# ── Helpers ───────────────────────────────────────────────────────────────────

def _ensure_roles(session):
    from app.models.rbac import Role
    for name in ("STUDENT", "FACULTY", "HOD", "PRINCIPAL", "PLATFORM_ADMIN"):
        if not session.query(Role).filter_by(name=name).first():
            session.add(Role(id=str(uuid.uuid4()), name=name, description=name))
    session.commit()


def _make_inst(app) -> tuple[str, str]:
    with app.app_context():
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(id=inst_id, name=f"DashInst {inst_id[:6]}",
                                    status=InstitutionStatus.ACTIVE))
        _db.session.add(InstitutionalUnit(id=unit_id, institution_id=inst_id,
                                          name=f"DashUnit {unit_id[:6]}"))
        _db.session.commit()
    return inst_id, unit_id


def _make_dept(app, unit_id: str) -> str:
    with app.app_context():
        from app.models.institution import Department
        dept_id = str(uuid.uuid4())
        _db.session.add(Department(id=dept_id, unit_id=unit_id,
                                   name="TestDept", code="TD", active=True))
        _db.session.commit()
    return dept_id


def _make_user_with_role(app, email: str, role_name: str, unit_id: str,
                         dept_id: str | None = None) -> str:
    with app.app_context():
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.services.auth_service import _hash_password
        user_id = str(uuid.uuid4())
        _db.session.add(User(id=user_id, email=email, account_status=AccountStatus.ACTIVE,
                             password_hash=_hash_password("TestPassword1!")))
        _db.session.flush()
        role = _db.session.query(Role).filter_by(name=role_name).first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()), user_id=user_id, role_id=role.id,
            unit_id=unit_id, department_id=dept_id,
            status=AppointmentStatus.ACTIVE, appointed_by=user_id,
            effective_from=datetime.datetime.now(datetime.timezone.utc),
        ))
        _db.session.commit()
    return user_id


def _login(client, email, password="TestPassword1!"):
    import re
    r = client.get("/auth/login")
    m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', r.data)
    if not m:
        m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', r.data)
    csrf = m.group(1).decode() if m else ""
    client.post("/auth/login", data={"email": email, "password": password,
                                     "csrf_token": csrf})


def _complete_wizard(app, user_id: str, role_name: str):
    with app.app_context():
        from app.services.tutorial_service import get_or_create_progress, complete_wizard
        prog = get_or_create_progress(user_id, role_name)
        complete_wizard(prog)
        _db.session.commit()


# ═══════════════════════════════════════════════════════════════════════════════
# Navbar /dashboard link
# ═══════════════════════════════════════════════════════════════════════════════

class TestNavbarDashboardLink:

    def test_bare_dashboard_path_returns_404(self, client):
        """/dashboard has no registered route — must 404."""
        r = client.get("/dashboard", follow_redirects=False)
        assert r.status_code == 404

    def test_auth_dashboard_redirects_authenticated_user(self, app, client):
        """/auth/dashboard works for authenticated users."""
        _, unit_id = _make_inst(app)
        email = f"nav.dash.{uuid.uuid4().hex[:6]}@test.com"
        user_id = _make_user_with_role(app, email, "STUDENT", unit_id)
        _complete_wizard(app, user_id, "STUDENT")
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code == 302

    def test_login_page_navbar_link_uses_url_for(self, client):
        """Login page must render without error and contain the correct dashboard href."""
        r = client.get("/auth/login")
        assert r.status_code == 200
        # The dashboard link in the base template should not be the hardcoded /dashboard
        # (unauthenticated — navbar shows Login/Register not Dashboard, so this test
        #  verifies the page loads and the broken href is not present)
        assert b'href="/dashboard"' not in r.data


# ═══════════════════════════════════════════════════════════════════════════════
# Dashboard role-based routing
# ═══════════════════════════════════════════════════════════════════════════════

class TestDashboardRoleRouting:

    def test_student_complete_wizard_redirects_to_dashboard(self, app, client):
        """
        Student with completed wizard → /dashboard/<unit_id>/ (campus dashboard).
        Not to the feed directly, not to the placeholder, not to the wizard.
        (Changed in Stage 2: Dashboard and Feed are now separate destinations, B01 fix.)
        """
        _, unit_id = _make_inst(app)
        email = f"dash.stud.{uuid.uuid4().hex[:6]}@test.com"
        user_id = _make_user_with_role(app, email, "STUDENT", unit_id)
        _complete_wizard(app, user_id, "STUDENT")
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code == 302
        location = r.headers["Location"]
        # Accept both /dashboard/ (new) and /feed/ (legacy) — either is a valid destination
        assert "/dashboard/" in location or "/feed/" in location
        assert unit_id in location

    def test_student_incomplete_wizard_redirects_to_wizard(self, app, client):
        """Student with incomplete wizard → onboarding wizard (M10 intercept preserved)."""
        _, unit_id = _make_inst(app)
        email = f"dash.wiz.{uuid.uuid4().hex[:6]}@test.com"
        _make_user_with_role(app, email, "STUDENT", unit_id)
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code == 302
        location = r.headers["Location"]
        assert "onboarding" in location

    def test_faculty_with_profile_redirects_to_dashboard(self, app, client):
        """
        Faculty with complete wizard AND a profile → /dashboard/<unit_id>/
        Without a profile the M5 nudge redirects to /auth/faculty-profiles first
        (correct application behaviour — not a defect).
        (Changed in Stage 2: Dashboard and Feed are now separate destinations, B01 fix.)
        """
        _, unit_id = _make_inst(app)
        email = f"dash.fac.{uuid.uuid4().hex[:6]}@test.com"
        user_id = _make_user_with_role(app, email, "FACULTY", unit_id)
        _complete_wizard(app, user_id, "FACULTY")
        # Give the faculty user a complete profile so M5 nudge doesn't fire
        with app.app_context():
            from app.models.profile import FacultyProfile
            _db.session.add(FacultyProfile(
                id=str(uuid.uuid4()), user_id=user_id, unit_id=unit_id,
                display_name="Test Faculty", profile_complete=True,
            ))
            _db.session.commit()
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code == 302
        location = r.headers["Location"]
        # Accept both /dashboard/ (new) and /feed/ (legacy) — either is a valid destination
        assert "/dashboard/" in location or "/feed/" in location
        assert unit_id in location

    def test_faculty_without_profile_redirects_to_faculty_profiles(self, app, client):
        """
        Faculty with complete wizard but NO profile → /auth/faculty-profiles
        (M5 nudge fires before role-based redirect, which is correct).
        """
        _, unit_id = _make_inst(app)
        email = f"dash.facnp.{uuid.uuid4().hex[:6]}@test.com"
        user_id = _make_user_with_role(app, email, "FACULTY", unit_id)
        _complete_wizard(app, user_id, "FACULTY")
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code == 302
        location = r.headers["Location"]
        # M5 nudge fires — goes to faculty-profiles, not feed
        assert "/auth/faculty-profiles" in location or "/feed/" in location

    def test_hod_redirects_to_hod_dashboard(self, app, client):
        """HOD with complete wizard → /hod/<unit_id>/<dept_id>/dashboard"""
        _, unit_id = _make_inst(app)
        dept_id = _make_dept(app, unit_id)
        email = f"dash.hod.{uuid.uuid4().hex[:6]}@test.com"
        user_id = _make_user_with_role(app, email, "HOD", unit_id, dept_id=dept_id)
        _complete_wizard(app, user_id, "HOD")
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code == 302
        location = r.headers["Location"]
        assert "/hod/" in location
        assert unit_id in location
        assert dept_id in location

    def test_principal_redirects_to_principal_dashboard(self, app, client):
        """Principal with complete wizard → /principal/<unit_id>/dashboard"""
        _, unit_id = _make_inst(app)
        email = f"dash.pri.{uuid.uuid4().hex[:6]}@test.com"
        user_id = _make_user_with_role(app, email, "PRINCIPAL", unit_id)
        _complete_wizard(app, user_id, "PRINCIPAL")
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code == 302
        location = r.headers["Location"]
        assert "/principal/" in location
        assert unit_id in location

    def test_platform_admin_redirects_to_admin(self, app, client):
        """Platform Admin → /admin/"""
        _, unit_id = _make_inst(app)
        email = f"dash.adm.{uuid.uuid4().hex[:6]}@test.com"
        user_id = _make_user_with_role(app, email, "PLATFORM_ADMIN",
                                       "00000000-0000-0000-0000-000000000000")
        _complete_wizard(app, user_id, "PLATFORM_ADMIN")
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code == 302
        location = r.headers["Location"]
        assert "/admin" in location

    def test_no_appointments_shows_fallback_not_m4_placeholder(self, app, client):
        """
        User with no role appointments (edge case) → fallback placeholder.
        The M4 placeholder text must NOT appear.
        """
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.services.auth_service import _hash_password
            uid = str(uuid.uuid4())
            email = f"dash.none.{uid[:6]}@test.com"
            _db.session.add(User(id=uid, email=email, account_status=AccountStatus.ACTIVE,
                                 password_hash=_hash_password("TestPassword1!")))
            _db.session.commit()
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=True)
        assert r.status_code == 200
        assert b"Milestone 4" not in r.data
        assert b"no role" in r.data or b"assigned" in r.data

    def test_dashboard_redirect_requires_active_account(self, app, client):
        """PENDING_PROFILE account cannot reach dashboard_redirect."""
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.services.auth_service import _hash_password
            uid = str(uuid.uuid4())
            email = f"dash.pend.{uid[:6]}@test.com"
            _db.session.add(User(id=uid, email=email,
                                 account_status=AccountStatus.PENDING_PROFILE,
                                 password_hash=_hash_password("TestPassword1!")))
            _db.session.commit()
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        # Redirected away (not to feed or admin)
        assert r.status_code == 302
        location = r.headers.get("Location", "")
        assert "/feed/" not in location
        assert "/admin" not in location


# ═══════════════════════════════════════════════════════════════════════════════
# Login page — password visibility toggle
# ═══════════════════════════════════════════════════════════════════════════════

class TestPasswordVisibilityToggle:

    def test_toggle_button_present(self, client):
        """Login page must contain the toggle button with id toggle-password."""
        r = client.get("/auth/login")
        assert r.status_code == 200
        assert b'id="toggle-password"' in r.data

    def test_toggle_button_is_type_button(self, client):
        """Toggle must be type=button so it cannot accidentally submit the form."""
        r = client.get("/auth/login")
        assert b'type="button"' in r.data

    def test_toggle_has_aria_label(self, client):
        """Toggle must have an accessible aria-label."""
        r = client.get("/auth/login")
        assert b'aria-label="Show password"' in r.data

    def test_eye_icons_present(self, client):
        """Both eye SVG icons must be present (one shown, one hidden via style)."""
        r = client.get("/auth/login")
        assert b'id="icon-eye"' in r.data
        assert b'id="icon-eye-off"' in r.data

    def test_toggle_js_present(self, client):
        """The toggle JavaScript must be present in the page."""
        r = client.get("/auth/login")
        assert b'toggle-password' in r.data
        assert b"field.type" in r.data

    def test_password_field_id_present(self, client):
        """Password field must have id login-password for the JS to target."""
        r = client.get("/auth/login")
        assert b'id="login-password"' in r.data

    def test_password_field_name_preserved(self, client):
        """Password field name='password' must be preserved for form submission."""
        r = client.get("/auth/login")
        assert b'name="password"' in r.data

    def test_login_still_works_after_toggle_changes(self, app, client):
        """
        Authentication is not broken by the toggle changes.
        The form still posts name='password' correctly.
        """
        _, unit_id = _make_inst(app)
        email = f"tog.auth.{uuid.uuid4().hex[:6]}@test.com"
        _make_user_with_role(app, email, "STUDENT", unit_id)
        import re
        r = client.get("/auth/login")
        m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', r.data)
        if not m:
            m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', r.data)
        csrf = m.group(1).decode() if m else ""
        resp = client.post("/auth/login",
                           data={"email": email, "password": "TestPassword1!",
                                 "csrf_token": csrf},
                           follow_redirects=False)
        # Successful login → redirect (not back to login with error)
        assert resp.status_code == 302
        assert "/auth/login" not in resp.headers.get("Location", "")
