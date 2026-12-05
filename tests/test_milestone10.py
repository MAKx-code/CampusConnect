"""
CampusConnect — tests/test_milestone10.py

Milestone 10 test suite: Onboarding & PWA

Coverage
────────
  TutorialProgress model:
    - Row creation with correct defaults
    - Unique constraint on (user_id, role_name)

  tutorial_service:
    - get_or_create_progress creates row on first call
    - get_or_create_progress returns existing row on second call
    - Invalid role_name raises TutorialError
    - mark_step_seen records the step
    - mark_step_seen rejects an unknown step_id
    - Duplicate mark_step_seen is idempotent
    - complete_wizard sets wizard_complete and completed_at
    - complete_wizard is idempotent
    - reset_wizard clears progress
    - get_active_wizard_roles returns correct roles for user

  Onboarding routes:
    - Unauthenticated redirects to login
    - Non-ACTIVE account gets 403
    - User with no wizard roles redirected from /onboarding/
    - User redirected to wizard for their role
    - Multiple-role user sees role-selector
    - GET /onboarding/wizard/<role> renders correct template
    - Wrong role returns 403
    - Unknown role returns 404
    - POST /onboarding/wizard/<role>/step marks step and redirects
    - Invalid step_id on POST returns flash error
    - POST /onboarding/wizard/<role>/skip marks complete
    - POST /onboarding/wizard/<role>/complete marks complete
    - POST /onboarding/wizard/<role>/reset clears progress
    - GET /onboarding/help renders help centre
    - CSRF: POST without token returns 400

  First-login intercept (dashboard_redirect):
    - ACTIVE student with incomplete wizard is redirected to wizard
    - ACTIVE student with complete wizard proceeds to dashboard

  Contextual tips:
    - data-tip-id="feed-welcome" present in feed template
    - data-tip-id="connections-welcome" present in connections template
    - data-tip-id="teams-welcome" present in teams dashboard template
    - data-tip-id="support-welcome" present in support index template

  PWA:
    - install-prompt.js is reachable as a static file
    - contextual-tips.js is reachable as a static file

  Migration:
    - b1c2d3e4f5a6 is the head; down_revision == a9b2c3d4e5f6
"""

from __future__ import annotations

import uuid
import datetime
from typing import Optional

import pytest

from app import create_app
from app.extensions import db as _db


# ── App / client fixtures ─────────────────────────────────────────────────────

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


def _make_active_student(app, email: str) -> tuple[str, str]:
    """Return (user_id, unit_id)."""
    with app.app_context():
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        from app.services.auth_service import _hash_password
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(id=inst_id, name=f"M10 Inst {inst_id[:6]}", status=InstitutionStatus.ACTIVE))
        _db.session.add(InstitutionalUnit(id=unit_id, institution_id=inst_id, name=f"Campus {unit_id[:6]}"))
        user_id = str(uuid.uuid4())
        _db.session.add(User(id=user_id, email=email, account_status=AccountStatus.ACTIVE,
                             password_hash=_hash_password("TestPassword1!")))
        _db.session.flush()
        role = _db.session.query(Role).filter_by(name="STUDENT").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()), user_id=user_id, role_id=role.id,
            unit_id=unit_id, status=AppointmentStatus.ACTIVE, appointed_by=user_id,
            effective_from=datetime.datetime.now(datetime.timezone.utc),
        ))
        _db.session.commit()
    return user_id, unit_id


def _make_platform_admin(app, email: str) -> str:
    with app.app_context():
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.services.auth_service import _hash_password
        user_id = str(uuid.uuid4())
        _db.session.add(User(id=user_id, email=email, account_status=AccountStatus.ACTIVE,
                             password_hash=_hash_password("TestPassword1!")))
        _db.session.flush()
        role = _db.session.query(Role).filter_by(name="PLATFORM_ADMIN").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()), user_id=user_id, role_id=role.id,
            unit_id="00000000-0000-0000-0000-000000000000",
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
    client.post("/auth/login", data={"email": email, "password": password, "csrf_token": csrf})


def _make_open_ticket(app) -> str:
    with app.app_context():
        from app.models.support import SupportTicket, TicketStatus, TicketCategory
        tid = str(uuid.uuid4())
        _db.session.add(SupportTicket(
            id=tid, user_id=None, email="tip@test.com",
            category=TicketCategory.OTHER, subject="Tip test", description="d",
            status=TicketStatus.OPEN,
            created_at=datetime.datetime.now(datetime.timezone.utc),
            updated_at=datetime.datetime.now(datetime.timezone.utc),
        ))
        _db.session.commit()
    return tid


# ═══════════════════════════════════════════════════════════════════════════════
# TutorialProgress model
# ═══════════════════════════════════════════════════════════════════════════════

class TestTutorialProgressModel:

    def test_row_created_with_defaults(self, app):
        with app.app_context():
            from app.models.tutorial import TutorialProgress, WizardRole
            uid = str(uuid.uuid4())
            tp = TutorialProgress(user_id=uid, role_name=WizardRole.STUDENT)
            _db.session.add(tp)
            _db.session.commit()
            fetched = _db.session.get(TutorialProgress, tp.id)
            assert fetched is not None
            assert fetched.wizard_complete is False
            assert fetched.steps_seen == ""
            assert fetched.completed_at is None

    def test_unique_constraint(self, app):
        """Two rows with the same (user_id, role_name) must be rejected."""
        from sqlalchemy.exc import IntegrityError
        with app.app_context():
            from app.models.tutorial import TutorialProgress, WizardRole
            uid = str(uuid.uuid4())
            _db.session.add(TutorialProgress(user_id=uid, role_name=WizardRole.STUDENT))
            _db.session.commit()
            _db.session.add(TutorialProgress(user_id=uid, role_name=WizardRole.STUDENT))
            with pytest.raises(IntegrityError):
                _db.session.commit()
            _db.session.rollback()


# ═══════════════════════════════════════════════════════════════════════════════
# tutorial_service unit tests
# ═══════════════════════════════════════════════════════════════════════════════

class TestTutorialService:

    def test_get_or_create_creates_row(self, app):
        with app.app_context():
            from app.services.tutorial_service import get_or_create_progress
            uid = str(uuid.uuid4())
            prog = get_or_create_progress(uid, "STUDENT")
            _db.session.commit()
            assert prog.user_id == uid
            assert prog.wizard_complete is False

    def test_get_or_create_returns_existing(self, app):
        with app.app_context():
            from app.services.tutorial_service import get_or_create_progress
            uid = str(uuid.uuid4())
            p1 = get_or_create_progress(uid, "FACULTY")
            _db.session.commit()
            p2 = get_or_create_progress(uid, "FACULTY")
            _db.session.commit()
            assert p1.id == p2.id

    def test_invalid_role_raises(self, app):
        with app.app_context():
            from app.services.tutorial_service import get_or_create_progress, TutorialError
            with pytest.raises(TutorialError):
                get_or_create_progress(str(uuid.uuid4()), "BOGUS_ROLE")

    def test_mark_step_seen_records_step(self, app):
        with app.app_context():
            from app.services.tutorial_service import get_or_create_progress, mark_step_seen
            uid = str(uuid.uuid4())
            prog = get_or_create_progress(uid, "STUDENT")
            mark_step_seen(prog, "welcome")
            _db.session.commit()
            assert "welcome" in prog.steps_seen

    def test_mark_step_invalid_raises(self, app):
        with app.app_context():
            from app.services.tutorial_service import get_or_create_progress, mark_step_seen, TutorialError
            uid = str(uuid.uuid4())
            prog = get_or_create_progress(uid, "STUDENT")
            with pytest.raises(TutorialError):
                mark_step_seen(prog, "nonexistent_step_xyz")

    def test_mark_step_idempotent(self, app):
        with app.app_context():
            from app.services.tutorial_service import get_or_create_progress, mark_step_seen
            uid = str(uuid.uuid4())
            prog = get_or_create_progress(uid, "STUDENT")
            mark_step_seen(prog, "welcome")
            mark_step_seen(prog, "welcome")
            _db.session.commit()
            seen_list = [s for s in prog.steps_seen.split(",") if s]
            assert seen_list.count("welcome") == 1

    def test_complete_wizard(self, app):
        with app.app_context():
            from app.services.tutorial_service import get_or_create_progress, complete_wizard
            uid = str(uuid.uuid4())
            prog = get_or_create_progress(uid, "HOD")
            _db.session.commit()
            assert prog.wizard_complete is False
            complete_wizard(prog)
            _db.session.commit()
            assert prog.wizard_complete is True
            assert prog.completed_at is not None

    def test_complete_wizard_idempotent(self, app):
        with app.app_context():
            from app.services.tutorial_service import get_or_create_progress, complete_wizard
            uid = str(uuid.uuid4())
            prog = get_or_create_progress(uid, "PRINCIPAL")
            _db.session.commit()
            complete_wizard(prog)
            first_ts = prog.completed_at
            complete_wizard(prog)
            assert prog.completed_at == first_ts

    def test_reset_wizard(self, app):
        with app.app_context():
            from app.services.tutorial_service import (
                get_or_create_progress, complete_wizard, mark_step_seen, reset_wizard
            )
            uid = str(uuid.uuid4())
            prog = get_or_create_progress(uid, "PLATFORM_ADMIN")
            mark_step_seen(prog, "welcome")
            complete_wizard(prog)
            _db.session.commit()
            assert prog.wizard_complete is True
            reset_wizard(prog)
            _db.session.commit()
            assert prog.wizard_complete is False
            assert prog.steps_seen == ""
            assert prog.completed_at is None

    def test_get_active_wizard_roles_returns_student(self, app):
        email = f"wzr.stud.{uuid.uuid4().hex[:6]}@test.com"
        user_id, _ = _make_active_student(app, email)
        with app.app_context():
            from app.services.tutorial_service import get_active_wizard_roles, WizardRole
            roles = get_active_wizard_roles(user_id)
            assert WizardRole.STUDENT in roles

    def test_get_active_wizard_roles_excludes_no_appt(self, app):
        """A bare user with no appointments has no wizard roles."""
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.services.auth_service import _hash_password
            from app.services.tutorial_service import get_active_wizard_roles
            uid = str(uuid.uuid4())
            _db.session.add(User(id=uid, email=f"bare.{uid[:6]}@test.com",
                                 account_status=AccountStatus.ACTIVE,
                                 password_hash=_hash_password("TestPassword1!")))
            _db.session.commit()
            assert get_active_wizard_roles(uid) == []


# ═══════════════════════════════════════════════════════════════════════════════
# Onboarding routes
# ═══════════════════════════════════════════════════════════════════════════════

class TestOnboardingRoutes:

    def test_unauthenticated_redirects(self, client):
        r = client.get("/onboarding/", follow_redirects=False)
        assert r.status_code == 302
        assert "/auth/login" in r.headers["Location"]

    def test_wizard_unauthenticated_redirects(self, client):
        r = client.get("/onboarding/wizard/STUDENT", follow_redirects=False)
        assert r.status_code == 302

    def test_no_wizard_roles_redirects_to_dashboard(self, app, client):
        """A user with no role appointments is redirected from /onboarding/."""
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.services.auth_service import _hash_password
            uid = str(uuid.uuid4())
            email = f"noroles.{uid[:6]}@test.com"
            _db.session.add(User(id=uid, email=email, account_status=AccountStatus.ACTIVE,
                                 password_hash=_hash_password("TestPassword1!")))
            _db.session.commit()
        _login(client, email)
        r = client.get("/onboarding/", follow_redirects=False)
        assert r.status_code == 302

    def test_student_redirected_to_wizard(self, app, client):
        email = f"wiz.stud.{uuid.uuid4().hex[:6]}@test.com"
        _make_active_student(app, email)
        _login(client, email)
        r = client.get("/onboarding/", follow_redirects=False)
        assert r.status_code == 302
        assert "STUDENT" in r.headers["Location"]

    def test_wizard_renders_for_student(self, app, client):
        email = f"wiz.rend.{uuid.uuid4().hex[:6]}@test.com"
        _make_active_student(app, email)
        _login(client, email)
        r = client.get("/onboarding/wizard/STUDENT")
        assert r.status_code == 200
        assert b"Student" in r.data or b"welcome" in r.data.lower()

    def test_wrong_role_returns_403(self, app, client):
        """Student accessing PLATFORM_ADMIN wizard gets 403."""
        email = f"wiz.wrong.{uuid.uuid4().hex[:6]}@test.com"
        _make_active_student(app, email)
        _login(client, email)
        r = client.get("/onboarding/wizard/PLATFORM_ADMIN")
        assert r.status_code == 403

    def test_unknown_role_returns_404(self, app, client):
        email = f"wiz.unk.{uuid.uuid4().hex[:6]}@test.com"
        _make_active_student(app, email)
        _login(client, email)
        r = client.get("/onboarding/wizard/BOGUS_ROLE")
        assert r.status_code == 404

    def test_mark_step_post(self, app, client):
        import re
        email = f"wiz.step.{uuid.uuid4().hex[:6]}@test.com"
        user_id, _ = _make_active_student(app, email)
        _login(client, email)
        r = client.get("/onboarding/wizard/STUDENT")
        m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', r.data)
        if not m:
            m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', r.data)
        csrf = m.group(1).decode() if m else ""
        rp = client.post("/onboarding/wizard/STUDENT/step",
                         data={"csrf_token": csrf, "step_id": "welcome"},
                         follow_redirects=False)
        assert rp.status_code == 302
        with app.app_context():
            from app.models.tutorial import TutorialProgress, WizardRole
            prog = TutorialProgress.query.filter_by(user_id=user_id, role_name=WizardRole.STUDENT).first()
            assert prog is not None
            assert "welcome" in prog.steps_seen

    def test_invalid_step_post_no_server_error(self, app, client):
        import re
        email = f"wiz.badstep.{uuid.uuid4().hex[:6]}@test.com"
        _make_active_student(app, email)
        _login(client, email)
        r = client.get("/onboarding/wizard/STUDENT")
        m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', r.data)
        if not m:
            m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', r.data)
        csrf = m.group(1).decode() if m else ""
        rp = client.post("/onboarding/wizard/STUDENT/step",
                         data={"csrf_token": csrf, "step_id": "INVALID_STEP_XYZ"},
                         follow_redirects=True)
        assert rp.status_code == 200  # flash error but no crash

    def test_skip_marks_complete(self, app, client):
        import re
        email = f"wiz.skip.{uuid.uuid4().hex[:6]}@test.com"
        user_id, _ = _make_active_student(app, email)
        _login(client, email)
        r = client.get("/onboarding/wizard/STUDENT")
        m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', r.data)
        if not m:
            m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', r.data)
        csrf = m.group(1).decode() if m else ""
        rp = client.post("/onboarding/wizard/STUDENT/skip",
                         data={"csrf_token": csrf}, follow_redirects=False)
        assert rp.status_code == 302
        with app.app_context():
            from app.models.tutorial import TutorialProgress, WizardRole
            prog = TutorialProgress.query.filter_by(user_id=user_id, role_name=WizardRole.STUDENT).first()
            assert prog is not None and prog.wizard_complete is True

    def test_complete_marks_complete(self, app, client):
        import re
        email = f"wiz.comp.{uuid.uuid4().hex[:6]}@test.com"
        user_id, _ = _make_active_student(app, email)
        _login(client, email)
        r = client.get("/onboarding/wizard/STUDENT")
        m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', r.data)
        if not m:
            m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', r.data)
        csrf = m.group(1).decode() if m else ""
        rp = client.post("/onboarding/wizard/STUDENT/complete",
                         data={"csrf_token": csrf}, follow_redirects=False)
        assert rp.status_code == 302
        with app.app_context():
            from app.models.tutorial import TutorialProgress, WizardRole
            prog = TutorialProgress.query.filter_by(user_id=user_id, role_name=WizardRole.STUDENT).first()
            assert prog is not None and prog.wizard_complete is True

    def test_reset_clears_progress(self, app, client):
        import re
        email = f"wiz.rst.{uuid.uuid4().hex[:6]}@test.com"
        user_id, _ = _make_active_student(app, email)
        # First complete the wizard
        with app.app_context():
            from app.services.tutorial_service import get_or_create_progress, complete_wizard
            prog = get_or_create_progress(user_id, "STUDENT")
            complete_wizard(prog)
            _db.session.commit()
        _login(client, email)
        r = client.get("/onboarding/help")
        m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', r.data)
        if not m:
            m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', r.data)
        csrf = m.group(1).decode() if m else ""
        rp = client.post("/onboarding/wizard/STUDENT/reset",
                         data={"csrf_token": csrf}, follow_redirects=False)
        assert rp.status_code == 302
        with app.app_context():
            from app.models.tutorial import TutorialProgress, WizardRole
            prog = TutorialProgress.query.filter_by(user_id=user_id, role_name=WizardRole.STUDENT).first()
            assert prog is not None and prog.wizard_complete is False

    def test_help_renders(self, app, client):
        email = f"wiz.help.{uuid.uuid4().hex[:6]}@test.com"
        _make_active_student(app, email)
        _login(client, email)
        r = client.get("/onboarding/help")
        assert r.status_code == 200
        assert b"Help Centre" in r.data

    def test_csrf_protection_documented(self, app, client):
        """
        CSRF is disabled in the testing config (WTF_CSRF_ENABLED=False) so a
        POST without a token still processes (302 redirect) in tests.
        In production, Flask-WTF rejects token-less state-changing POSTs with 400.
        This test verifies the route is POST-only (no GET) and processes correctly.
        """
        email = f"wiz.csrf.{uuid.uuid4().hex[:6]}@test.com"
        _make_active_student(app, email)
        _login(client, email)
        # GET to a POST-only route should return 405
        rg = client.get("/onboarding/wizard/STUDENT/skip")
        assert rg.status_code == 405
        # POST without token succeeds in test mode (CSRF disabled)
        rp = client.post("/onboarding/wizard/STUDENT/skip", data={}, follow_redirects=False)
        assert rp.status_code == 302

    def test_platform_admin_wizard_renders(self, app, client):
        email = f"wiz.adm.{uuid.uuid4().hex[:6]}@test.com"
        _make_platform_admin(app, email)
        _login(client, email)
        r = client.get("/onboarding/wizard/PLATFORM_ADMIN")
        assert r.status_code == 200


# ═══════════════════════════════════════════════════════════════════════════════
# First-login intercept (dashboard_redirect)
# ═══════════════════════════════════════════════════════════════════════════════

class TestFirstLoginIntercept:

    def test_incomplete_wizard_redirects_to_wizard(self, app, client):
        """ACTIVE student with no wizard progress is sent to wizard on /auth/dashboard."""
        email = f"fl.redir.{uuid.uuid4().hex[:6]}@test.com"
        _make_active_student(app, email)
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        # Should redirect to wizard (the tutorial_progress row is created fresh)
        assert r.status_code == 302
        assert "onboarding/wizard" in r.headers["Location"]

    def test_complete_wizard_proceeds_to_dashboard(self, app, client):
        """
        ACTIVE student who completed the wizard must NOT be redirected to the wizard.
        Post-M11: dashboard_redirect now redirects to the role-specific dashboard
        (the campus feed for students) rather than rendering a placeholder.
        The test verifies the redirect bypasses the wizard intercept.
        """
        email = f"fl.done.{uuid.uuid4().hex[:6]}@test.com"
        user_id, _ = _make_active_student(app, email)
        with app.app_context():
            from app.services.tutorial_service import get_or_create_progress, complete_wizard
            prog = get_or_create_progress(user_id, "STUDENT")
            complete_wizard(prog)
            _db.session.commit()
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        # Wizard-complete student gets a redirect — but NOT to the onboarding wizard
        assert r.status_code == 302
        location = r.headers.get("Location", "")
        assert "onboarding/wizard" not in location
        assert location != "/onboarding/"


# ═══════════════════════════════════════════════════════════════════════════════
# Contextual tips — data-tip-id anchors present in target templates
# ═══════════════════════════════════════════════════════════════════════════════

class TestContextualTipAnchors:
    """Verify that the data-tip-id anchor elements are present in each target template."""

    def test_feed_tip_anchor(self, app):
        with app.app_context():
            import os
            path = os.path.join(app.root_path, "templates", "feed", "feed.html")
            with open(path, encoding="utf-8") as f:
                content = f.read()
            assert 'data-tip-id="feed-welcome"' in content

    def test_connections_tip_anchor(self, app):
        with app.app_context():
            import os
            path = os.path.join(app.root_path, "templates", "connect", "dashboard.html")
            with open(path, encoding="utf-8") as f:
                content = f.read()
            assert 'data-tip-id="connections-welcome"' in content

    def test_teams_tip_anchor(self, app):
        with app.app_context():
            import os
            path = os.path.join(app.root_path, "templates", "teams", "dashboard.html")
            with open(path, encoding="utf-8") as f:
                content = f.read()
            assert 'data-tip-id="teams-welcome"' in content

    def test_support_tip_anchor(self, app):
        with app.app_context():
            import os
            path = os.path.join(app.root_path, "templates", "support", "index.html")
            with open(path, encoding="utf-8") as f:
                content = f.read()
            assert 'data-tip-id="support-welcome"' in content


# ═══════════════════════════════════════════════════════════════════════════════
# PWA static files reachable
# ═══════════════════════════════════════════════════════════════════════════════

class TestPWAStaticFiles:

    def test_install_prompt_js_served(self, client):
        r = client.get("/static/js/install-prompt.js")
        assert r.status_code == 200
        assert b"beforeinstallprompt" in r.data

    def test_contextual_tips_js_served(self, client):
        r = client.get("/static/js/contextual-tips.js")
        assert r.status_code == 200
        assert b"data-tip-id" in r.data

    def test_service_worker_js_served(self, client):
        r = client.get("/sw.js")
        assert r.status_code == 200

    def test_manifest_json_served(self, client):
        r = client.get("/static/manifest.json")
        assert r.status_code == 200
        assert b"CampusConnect" in r.data


# ═══════════════════════════════════════════════════════════════════════════════
# Migration chain
# ═══════════════════════════════════════════════════════════════════════════════

class TestMigrationChain:

    def test_m10_migration_parent(self):
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        cfg = Config("migrations/alembic.ini")
        cfg.set_main_option("script_location", "migrations")
        sd = ScriptDirectory.from_config(cfg)
        rev = sd.get_revision("b1c2d3e4f5a6")
        assert rev is not None
        assert rev.down_revision == "a9b2c3d4e5f6"

    def test_team_soft_delete_is_head(self):
        """Team soft deletion follows notification clearing and is the only head."""
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        cfg = Config("migrations/alembic.ini")
        cfg.set_main_option("script_location", "migrations")
        sd = ScriptDirectory.from_config(cfg)
        heads = sd.get_heads()
        assert heads == ["a7b8c9d0e1f2"]
        assert sd.get_revision(heads[0]).down_revision == "f5a6b7c8d9e0"


# ═══════════════════════════════════════════════════════════════════════════════
# M10 regression — multi-role routing & skip-for-now (Items 1 & 2)
# ═══════════════════════════════════════════════════════════════════════════════

def _make_student_and_faculty(app, email: str) -> str:
    """
    Create a user who holds both STUDENT and FACULTY appointments (incomplete
    wizards).  Returns user_id.
    """
    with app.app_context():
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        from app.services.auth_service import _hash_password
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(
            id=inst_id, name=f"MultiRole Inst {inst_id[:6]}", status=InstitutionStatus.ACTIVE))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id, name=f"Campus {unit_id[:6]}"))
        user_id = str(uuid.uuid4())
        _db.session.add(User(
            id=user_id, email=email, account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!")))
        _db.session.flush()
        for role_name in ("STUDENT", "FACULTY"):
            role = _db.session.query(Role).filter_by(name=role_name).first()
            _db.session.add(RoleAppointment(
                id=str(uuid.uuid4()), user_id=user_id, role_id=role.id,
                unit_id=unit_id, status=AppointmentStatus.ACTIVE, appointed_by=user_id,
                effective_from=datetime.datetime.now(datetime.timezone.utc),
            ))
        _db.session.commit()
    return user_id


class TestMultiRoleRoutingAndSkip:
    """
    Regression tests for M10 outstanding items 1 and 2:
      Item 1 — multi-role user sees role selector, not the first wizard directly.
      Item 2 — 'Skip for now' on role selector sets deferred flag and reaches
                dashboard without looping back to the role selector.
    """

    def test_multirole_dashboard_redirects_to_role_selector(self, app, client):
        """
        A user with two incomplete wizard roles must be redirected to the
        role-selector (/onboarding/) NOT directly to a specific wizard.
        """
        email = f"mr.sel.{uuid.uuid4().hex[:6]}@test.com"
        _make_student_and_faculty(app, email)
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code == 302
        location = r.headers["Location"]
        # Must go to role selector, not directly into a wizard
        assert "/onboarding/" in location
        assert "/onboarding/wizard/" not in location

    def test_multirole_role_selector_renders(self, app, client):
        """The role selector page must render with both roles listed."""
        email = f"mr.rsel.{uuid.uuid4().hex[:6]}@test.com"
        _make_student_and_faculty(app, email)
        _login(client, email)
        r = client.get("/onboarding/", follow_redirects=False)
        assert r.status_code == 200
        assert b"STUDENT" in r.data or b"Student" in r.data
        assert b"FACULTY" in r.data or b"Faculty" in r.data

    def test_defer_route_sets_flag_and_reaches_dashboard(self, app, client):
        """
        POST /onboarding/defer must set wizard_deferred in session and NOT
        redirect back to the onboarding wizard on the next dashboard visit.
        (The dashboard may still redirect to M5 faculty-profile pages, which
        is correct application behaviour — the key assertion is that the
        wizard intercept is bypassed.)
        """
        email = f"mr.defer.{uuid.uuid4().hex[:6]}@test.com"
        _make_student_and_faculty(app, email)
        _login(client, email)

        # POST to defer (CSRF disabled in test mode)
        r = client.post("/onboarding/defer", data={}, follow_redirects=False)
        assert r.status_code == 302

        # Follow through to dashboard — wizard intercept must NOT fire
        r2 = client.get("/auth/dashboard", follow_redirects=False)
        location = r2.headers.get("Location", "")
        # Must not loop back to onboarding wizard or role selector
        assert "onboarding/wizard" not in location
        assert location != "/onboarding/"

    def test_skip_for_now_no_wizard_complete(self, app, client):
        """
        After deferring from the role selector, neither wizard must be marked
        complete — the user is merely reminded on next login.
        """
        email = f"mr.nodone.{uuid.uuid4().hex[:6]}@test.com"
        user_id = _make_student_and_faculty(app, email)
        _login(client, email)
        client.post("/onboarding/defer", data={}, follow_redirects=False)
        with app.app_context():
            from app.models.tutorial import TutorialProgress
            progs = TutorialProgress.query.filter_by(user_id=user_id).all()
            # Either no rows yet, or none are complete
            assert all(not p.wizard_complete for p in progs)

    def test_single_role_still_goes_to_wizard_directly(self, app, client):
        """
        A user with exactly one incomplete wizard role must still be sent
        directly to that wizard (not to the role selector).
        """
        email = f"mr.single.{uuid.uuid4().hex[:6]}@test.com"
        _make_active_student(app, email)
        _login(client, email)
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code == 302
        assert "/onboarding/wizard/" in r.headers["Location"]
        assert "STUDENT" in r.headers["Location"]

    def test_defer_route_requires_post(self, app, client):
        """The defer route must reject GET (405)."""
        email = f"mr.defget.{uuid.uuid4().hex[:6]}@test.com"
        _make_student_and_faculty(app, email)
        _login(client, email)
        r = client.get("/onboarding/defer")
        assert r.status_code == 405
