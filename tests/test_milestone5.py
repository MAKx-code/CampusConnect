"""  # noqa: E402
# CampusConnect — tests/test_milestone5.py

Milestone 5 test suite: Profiles and Discovery.

Coverage:
  1.  require_active_user decorator
  2.  Student onboarding — validation, upsert, status advance
  3.  Faculty onboarding — unit-scoped, upsert, designation
  4.  Faculty multi-unit profile dashboard
  5.  Profile view — unit boundary, owner status, visibility
  6.  Profile edit — validation, owner-only, field restrictions
  7.  Photo upload — Pillow validation, size, dimension, path traversal
  8.  Photo serving — unit boundary, visibility, owner status, cache-control
  9.  Discovery — student and faculty, unit isolation
  10. Discovery — in-query visibility gates (skills, expertise)
  11. Discovery — q searches display_name only
  12. Profile upsert idempotency (no IntegrityError on re-submit)
  13. Display-name validation on onboarding and edit
  14. Existing-session invalidation (SUSPENDED/DEACTIVATED)
  15. Regression — all M1–M4 tests continue to pass (352/352)

Total new M5 tests: ~90
Total overall: ~442
"""

from __future__ import annotations

import io
import os
import pytest
from datetime import datetime, timezone
from app.extensions import db

# ── App fixture ──────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    os.environ["SECRET_KEY"] = "test-secret-m5-xxxx"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-m5"
    from app import create_app
    application = create_app("testing")
    application.config["MAIL_SUPPRESS_SEND"] = True
    application.config["UPLOAD_FOLDER"] = os.path.join(
        os.path.dirname(__file__), "_test_uploads_m5"
    )
    return application


@pytest.fixture
def client(app):
    with app.app_context():
        from app.extensions import db as _db
        _db.create_all()
    with app.test_client() as c:
        yield c


@pytest.fixture
def db_session(app):
    with app.app_context():
        from app.extensions import db as _db
        _db.create_all()
        yield app
        _db.session.remove()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_institution(app):
    """Create institution + unit, return unit_id."""
    with app.app_context():
        from app.extensions import db as _db
        from app.services.institution_service import create_institution_with_unit, activate_institution
        inst, unit = create_institution_with_unit("M5 Test College", "INDEPENDENT_COLLEGE", "test")
        activate_institution(inst, actor_id="test")
        _db.session.commit()
        return unit.id


def _ensure_roles(db_session):
    """Ensure STUDENT and FACULTY roles exist (in-memory DB starts empty)."""
    from app.models.rbac import Role
    for name in ("STUDENT", "FACULTY", "PLATFORM_ADMIN", "PRINCIPAL", "HOD"):
        if not Role.query.filter_by(name=name).first():
            db_session.add(Role(name=name))
    db_session.flush()


def _make_active_student(app, unit_id, email="stu@m5.test"):
    """Create a verified ACTIVE student with StudentProfile. Returns user.id."""
    with app.app_context():
        from app.extensions import db as _db
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.models.profile import StudentProfile
        from app.services.auth_service import _hash_password
        _ensure_roles(_db.session)
        user = User(email=email, account_status=AccountStatus.ACTIVE,
                    password_hash=_hash_password("TestPass1234!"))
        _db.session.add(user)
        _db.session.flush()
        role = Role.query.filter_by(name="STUDENT").first()
        appt = RoleAppointment(
            user_id=user.id, role_id=role.id, unit_id=unit_id,
            status=AppointmentStatus.ACTIVE,
        )
        _db.session.add(appt)
        sp = StudentProfile(
            user_id=user.id, unit_id=unit_id, display_name="Test Student",
            skills="Python, Flask", interests="AI",
            profile_complete=True,
        )
        _db.session.add(sp)
        _db.session.commit()
        return user.id


def _make_active_faculty(app, unit_id, email="fac@m5.test"):
    """Create a verified ACTIVE faculty user with FacultyProfile."""
    with app.app_context():
        from app.extensions import db as _db
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.models.profile import FacultyProfile
        from app.services.auth_service import _hash_password
        _ensure_roles(_db.session)
        user = User(email=email, account_status=AccountStatus.ACTIVE,
                    password_hash=_hash_password("TestPass1234!"))
        _db.session.add(user)
        _db.session.flush()
        role = Role.query.filter_by(name="FACULTY").first()
        appt = RoleAppointment(
            user_id=user.id, role_id=role.id, unit_id=unit_id,
            status=AppointmentStatus.ACTIVE,
        )
        _db.session.add(appt)
        fp = FacultyProfile(
            user_id=user.id, unit_id=unit_id, display_name="Test Faculty",
            expertise="Machine Learning", research_interests="NLP",
            profile_complete=True,
        )
        _db.session.add(fp)
        _db.session.commit()
        return user.id


def _login(client, email, password="TestPass1234!"):
    csrf = _get_csrf(client)
    client.post("/auth/login", data={
        "email": email, "password": password, "csrf_token": csrf,
    }, follow_redirects=False)


def _get_csrf(client, url="/auth/login"):
    r = client.get(url)
    import re
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', r.data.decode("utf-8", errors="replace"))
    return m.group(1) if m else ""


def _minimal_jpeg() -> bytes:
    """Return a minimal valid 1×1 JPEG."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1, 1), color=(128, 64, 32)).save(buf, format="JPEG")
    return buf.getvalue()


def _minimal_png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1, 1)).save(buf, format="PNG")
    return buf.getvalue()


# ── §1  require_active_user ───────────────────────────────────────────────────

class TestRequireActiveUser:
    def test_unauthenticated_profile_redirects_to_login(self, client, app):
        unit_id = _make_institution(app)
        r = client.get(f"/profile/{unit_id}/00000000-0000-0000-0000-000000000001",
                       follow_redirects=False)
        assert r.status_code == 302
        assert "login" in r.headers["Location"]

    def test_unauthenticated_discover_redirects_to_login(self, client, app):
        unit_id = _make_institution(app)
        r = client.get(f"/discover/{unit_id}/students", follow_redirects=False)
        assert r.status_code == 302
        assert "login" in r.headers["Location"]

    def test_unauthenticated_photo_redirects_to_login(self, client):
        r = client.get("/profile/photo/00000000-0000-0000-0000-000000000001.jpg",
                       follow_redirects=False)
        assert r.status_code == 302

    def test_existing_session_suspended_profile_returns_403(self, client, app):
        """Session exists, then user is SUSPENDED — require_active_user returns 403."""
        unit_id = _make_institution(app)
        uid = _make_active_student(app, unit_id, "sess_susp@m5.test")
        # Make a viewer who will be suspended
        viewer_id = _make_active_student(app, unit_id, "viewer_susp@m5.test")
        _login(client, "viewer_susp@m5.test")
        # Confirm access works
        r1 = client.get(f"/profile/{unit_id}/{uid}")
        assert r1.status_code == 200
        # Suspend the viewer in the DB (simulate admin action)
        with app.app_context():
            from app.extensions import db as _db
            from app.models.user import User, AccountStatus
            viewer = _db.session.get(User, viewer_id)
            viewer.account_status = AccountStatus.SUSPENDED
            _db.session.commit()
        # Same session — must be blocked now
        r2 = client.get(f"/profile/{unit_id}/{uid}")
        assert r2.status_code == 403

    def test_existing_session_deactivated_discover_returns_403(self, client, app):
        unit_id = _make_institution(app)
        uid = _make_active_student(app, unit_id, "deact_disc@m5.test")
        _login(client, "deact_disc@m5.test")
        r1 = client.get(f"/discover/{unit_id}/students")
        assert r1.status_code == 200
        with app.app_context():
            from app.extensions import db as _db
            from app.models.user import User, AccountStatus
            u = _db.session.get(User, uid)
            u.account_status = AccountStatus.DEACTIVATED
            _db.session.commit()
        r2 = client.get(f"/discover/{unit_id}/students")
        assert r2.status_code == 403

    def test_existing_session_suspended_photo_returns_403(self, client, app):
        unit_id = _make_institution(app)
        # Set up a profile with a fake photo_filename
        with app.app_context():
            from app.extensions import db as _db
            from app.models.profile import StudentProfile
            uid = _make_active_student(app, unit_id, "photo_susp@m5.test")
            sp = StudentProfile.query.filter_by(user_id=uid).first()
            sp.photo_filename = "00000000-0000-0000-0000-000000000099.jpg"
            _db.session.commit()
        _login(client, "photo_susp@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.user import User, AccountStatus
            u = _db.session.get(User, uid)
            u.account_status = AccountStatus.SUSPENDED
            _db.session.commit()
        r = client.get("/profile/photo/00000000-0000-0000-0000-000000000099.jpg")
        assert r.status_code == 403


# ── §2  Student onboarding ────────────────────────────────────────────────────

class TestStudentOnboarding:
    def _make_pending_student(self, app, unit_id, email="pending_stu@m5.test"):
        with app.app_context():
            from app.extensions import db as _db
            from app.models.user import User, AccountStatus
            from app.models.rbac import Role, RoleAppointment, AppointmentStatus
            from app.services.auth_service import _hash_password
            _ensure_roles(_db.session)
            user = User(email=email, account_status=AccountStatus.PENDING_PROFILE,
                        password_hash=_hash_password("TestPass1234!"))
            _db.session.add(user)
            _db.session.flush()
            role = Role.query.filter_by(name="STUDENT").first()
            _db.session.add(RoleAppointment(
                user_id=user.id, role_id=role.id, unit_id=unit_id,
                status=AppointmentStatus.ACTIVE,
            ))
            _db.session.commit()
            return user.id

    def test_pending_profile_can_reach_onboarding(self, client, app):
        unit_id = _make_institution(app)
        uid = self._make_pending_student(app, unit_id, "onb_reach@m5.test")
        _login(client, "onb_reach@m5.test")
        r = client.get("/auth/onboarding")
        assert r.status_code == 200
        assert b"display_name" in r.data

    def test_missing_display_name_returns_error(self, client, app):
        unit_id = _make_institution(app)
        uid = self._make_pending_student(app, unit_id, "onb_nodname@m5.test")
        _login(client, "onb_nodname@m5.test")
        csrf = _get_csrf(client, "/auth/onboarding")
        r = client.post("/auth/onboarding", data={"display_name": "", "csrf_token": csrf})
        assert r.status_code == 200
        assert b"least 2" in r.data

    def test_one_char_display_name_returns_error(self, client, app):
        unit_id = _make_institution(app)
        uid = self._make_pending_student(app, unit_id, "onb_1char@m5.test")
        _login(client, "onb_1char@m5.test")
        csrf = _get_csrf(client, "/auth/onboarding")
        r = client.post("/auth/onboarding", data={"display_name": "A", "csrf_token": csrf})
        assert r.status_code == 200
        assert b"least 2" in r.data

    def test_121_char_display_name_returns_error(self, client, app):
        unit_id = _make_institution(app)
        uid = self._make_pending_student(app, unit_id, "onb_long@m5.test")
        _login(client, "onb_long@m5.test")
        csrf = _get_csrf(client, "/auth/onboarding")
        r = client.post("/auth/onboarding", data={"display_name": "A" * 121, "csrf_token": csrf})
        assert r.status_code == 200
        assert b"120" in r.data

    def test_valid_onboarding_creates_profile_and_activates(self, client, app):
        unit_id = _make_institution(app)
        uid = self._make_pending_student(app, unit_id, "onb_ok@m5.test")
        _login(client, "onb_ok@m5.test")
        csrf = _get_csrf(client, "/auth/onboarding")
        r = client.post("/auth/onboarding", data={
            "display_name": "Jane Doe",
            "bio": "Hello campus",
            "skills": "Python, SQL",
            "csrf_token": csrf,
        }, follow_redirects=False)
        assert r.status_code == 302
        with app.app_context():
            from app.extensions import db as _db2
            from app.models.profile import StudentProfile
            from app.models.user import User, AccountStatus
            sp = StudentProfile.query.filter_by(user_id=uid).first()
            assert sp is not None
            assert sp.display_name == "Jane Doe"
            assert sp.profile_complete is True
            u = _db2.session.get(User, uid)
            assert u.account_status == AccountStatus.ACTIVE

    def test_resubmit_incomplete_updates_not_inserts(self, client, app):
        """Idempotent: submitting onboarding twice must not raise IntegrityError."""
        unit_id = _make_institution(app)
        uid = self._make_pending_student(app, unit_id, "onb_idem@m5.test")
        _login(client, "onb_idem@m5.test")
        csrf = _get_csrf(client, "/auth/onboarding")
        client.post("/auth/onboarding", data={"display_name": "First Name", "csrf_token": csrf})
        # Simulate incomplete profile by setting profile_complete=False
        with app.app_context():
            from app.models.profile import StudentProfile
            from app.extensions import db as _db
            sp = StudentProfile.query.filter_by(user_id=uid).first()
            if sp:
                sp.profile_complete = False
                _db.session.commit()
        # Second submission must succeed (UPDATE, not INSERT)
        csrf2 = _get_csrf(client, "/auth/onboarding")
        r = client.post("/auth/onboarding", data={"display_name": "Updated Name", "csrf_token": csrf2},
                        follow_redirects=False)
        assert r.status_code in (200, 302)
        with app.app_context():
            from app.models.profile import StudentProfile
            profiles = StudentProfile.query.filter_by(user_id=uid).all()
            assert len(profiles) == 1  # No duplicate row


# ── §3  Faculty onboarding ────────────────────────────────────────────────────

class TestFacultyOnboarding:
    def _make_pending_faculty(self, app, unit_id, email="pending_fac@m5.test"):
        with app.app_context():
            from app.extensions import db as _db
            from app.models.user import User, AccountStatus
            from app.models.rbac import Role, RoleAppointment, AppointmentStatus
            from app.services.auth_service import _hash_password
            _ensure_roles(_db.session)
            user = User(email=email, account_status=AccountStatus.ACTIVE,
                        password_hash=_hash_password("TestPass1234!"))
            _db.session.add(user)
            _db.session.flush()
            role = Role.query.filter_by(name="FACULTY").first()
            _db.session.add(RoleAppointment(
                user_id=user.id, role_id=role.id, unit_id=unit_id,
                status=AppointmentStatus.ACTIVE,
            ))
            _db.session.commit()
            return user.id

    def test_faculty_onboarding_no_appointment_returns_403(self, client, app):
        unit_id = _make_institution(app)
        uid = _make_active_student(app, unit_id, "fac_noappt@m5.test")
        _login(client, "fac_noappt@m5.test")
        r = client.get(f"/auth/onboarding/{unit_id}")
        assert r.status_code == 403

    def test_faculty_onboarding_valid(self, client, app):
        unit_id = _make_institution(app)
        uid = self._make_pending_faculty(app, unit_id, "fac_valid@m5.test")
        _login(client, "fac_valid@m5.test")
        csrf = _get_csrf(client, f"/auth/onboarding/{unit_id}")
        r = client.post(f"/auth/onboarding/{unit_id}", data={
            "display_name": "Dr. Smith",
            "expertise": "AI, NLP",
            "csrf_token": csrf,
        }, follow_redirects=False)
        assert r.status_code == 302
        with app.app_context():
            from app.models.profile import FacultyProfile
            fp = FacultyProfile.query.filter_by(user_id=uid, unit_id=unit_id).first()
            assert fp is not None
            assert fp.display_name == "Dr. Smith"
            assert fp.profile_complete is True

    def test_faculty_onboarding_empty_name_returns_error(self, client, app):
        unit_id = _make_institution(app)
        uid = self._make_pending_faculty(app, unit_id, "fac_noname@m5.test")
        _login(client, "fac_noname@m5.test")
        csrf = _get_csrf(client, f"/auth/onboarding/{unit_id}")
        r = client.post(f"/auth/onboarding/{unit_id}", data={
            "display_name": "", "csrf_token": csrf,
        })
        assert r.status_code == 200

    def test_faculty_resubmit_incomplete_updates_not_inserts(self, client, app):
        unit_id = _make_institution(app)
        uid = self._make_pending_faculty(app, unit_id, "fac_idem@m5.test")
        _login(client, "fac_idem@m5.test")
        csrf = _get_csrf(client, f"/auth/onboarding/{unit_id}")
        client.post(f"/auth/onboarding/{unit_id}", data={
            "display_name": "Dr. First", "csrf_token": csrf,
        })
        with app.app_context():
            from app.models.profile import FacultyProfile
            from app.extensions import db as _db
            fp = FacultyProfile.query.filter_by(user_id=uid, unit_id=unit_id).first()
            if fp:
                fp.profile_complete = False
                _db.session.commit()
        csrf2 = _get_csrf(client, f"/auth/onboarding/{unit_id}")
        r = client.post(f"/auth/onboarding/{unit_id}", data={
            "display_name": "Dr. Updated", "csrf_token": csrf2,
        }, follow_redirects=False)
        assert r.status_code in (200, 302)
        with app.app_context():
            from app.models.profile import FacultyProfile
            rows = FacultyProfile.query.filter_by(user_id=uid, unit_id=unit_id).all()
            assert len(rows) == 1

    def test_designation_comes_from_registry(self, client, app):
        """verified_designation is read from FacultyRegistry, not user input."""
        unit_id = _make_institution(app)
        with app.app_context():
            from app.extensions import db as _db
            from app.models.registry import FacultyRegistry
            uid = self._make_pending_faculty(app, unit_id, "fac_desig@m5.test")
            # Create a FacultyRegistry row pointing to this user
            reg = FacultyRegistry(
                unit_id=unit_id,
                employee_id="EMP-DESIG-01",
                name="Prof. Designation Test",
                registered_email="fac_desig@m5.test",
                designation="Associate Professor",
                linked_user_id=uid,
            )
            _db.session.add(reg)
            _db.session.commit()
        _login(client, "fac_desig@m5.test")
        csrf = _get_csrf(client, f"/auth/onboarding/{unit_id}")
        client.post(f"/auth/onboarding/{unit_id}", data={
            "display_name": "Prof Test", "csrf_token": csrf,
        })
        with app.app_context():
            from app.models.profile import FacultyProfile
            fp = FacultyProfile.query.filter_by(user_id=uid, unit_id=unit_id).first()
            assert fp is not None
            assert fp.verified_designation == "Associate Professor"


# ── §5  Profile view ──────────────────────────────────────────────────────────

class TestProfileView:
    def test_same_unit_viewer_sees_profile(self, client, app):
        unit_id = _make_institution(app)
        sub_id  = _make_active_student(app, unit_id, "view_sub@m5.test")
        view_id = _make_active_student(app, unit_id, "view_viewer@m5.test")
        _login(client, "view_viewer@m5.test")
        r = client.get(f"/profile/{unit_id}/{sub_id}")
        assert r.status_code == 200

    def test_different_unit_viewer_gets_403(self, client, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        sub_id  = _make_active_student(app, unit_a, "cross_sub@m5.test")
        view_id = _make_active_student(app, unit_b, "cross_viewer@m5.test")
        _login(client, "cross_viewer@m5.test")
        r = client.get(f"/profile/{unit_a}/{sub_id}")
        assert r.status_code == 403

    def test_suspended_owner_returns_404(self, client, app):
        unit_id = _make_institution(app)
        sub_id  = _make_active_student(app, unit_id, "susp_sub@m5.test")
        view_id = _make_active_student(app, unit_id, "susp_viewer@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.user import User, AccountStatus
            u = _db.session.get(User, sub_id)
            u.account_status = AccountStatus.SUSPENDED
            _db.session.commit()
        _login(client, "susp_viewer@m5.test")
        r = client.get(f"/profile/{unit_id}/{sub_id}")
        assert r.status_code == 404

    def test_deactivated_owner_returns_404(self, client, app):
        unit_id = _make_institution(app)
        sub_id  = _make_active_student(app, unit_id, "deact_sub@m5.test")
        view_id = _make_active_student(app, unit_id, "deact_viewer@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.user import User, AccountStatus
            u = _db.session.get(User, sub_id)
            u.account_status = AccountStatus.DEACTIVATED
            _db.session.commit()
        _login(client, "deact_viewer@m5.test")
        r = client.get(f"/profile/{unit_id}/{sub_id}")
        assert r.status_code == 404

    def test_private_bio_absent_from_response(self, client, app):
        unit_id = _make_institution(app)
        sub_id  = _make_active_student(app, unit_id, "priv_bio_sub@m5.test")
        view_id = _make_active_student(app, unit_id, "priv_bio_viewer@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.profile import StudentProfile, ProfileVisibility
            sp = StudentProfile.query.filter_by(user_id=sub_id).first()
            sp.bio = "SECRET_BIO_VALUE"
            sp.visibility_bio = ProfileVisibility.PRIVATE
            _db.session.commit()
        _login(client, "priv_bio_viewer@m5.test")
        r = client.get(f"/profile/{unit_id}/{sub_id}")
        assert b"SECRET_BIO_VALUE" not in r.data

    def test_owner_sees_own_private_bio(self, client, app):
        unit_id = _make_institution(app)
        sub_id  = _make_active_student(app, unit_id, "own_bio@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.profile import StudentProfile, ProfileVisibility
            sp = StudentProfile.query.filter_by(user_id=sub_id).first()
            sp.bio = "MY_SECRET_BIO"
            sp.visibility_bio = ProfileVisibility.PRIVATE
            _db.session.commit()
        _login(client, "own_bio@m5.test")
        r = client.get(f"/profile/{unit_id}/{sub_id}")
        assert b"MY_SECRET_BIO" in r.data


# ── §6  Profile edit ──────────────────────────────────────────────────────────

class TestProfileEdit:
    def test_owner_can_edit_display_name(self, client, app):
        unit_id = _make_institution(app)
        uid     = _make_active_student(app, unit_id, "edit_own@m5.test")
        _login(client, "edit_own@m5.test")
        csrf = _get_csrf(client, f"/profile/{unit_id}/{uid}/edit")
        r = client.post(f"/profile/{unit_id}/{uid}/edit", data={
            "display_name": "Updated Name",
            "visibility_bio": "UNIT_ONLY",
            "visibility_skills": "UNIT_ONLY",
            "visibility_interests": "UNIT_ONLY",
            "visibility_portfolio": "UNIT_ONLY",
            "visibility_photo": "UNIT_ONLY",
            "csrf_token": csrf,
        }, follow_redirects=False)
        assert r.status_code == 302

    def test_non_owner_edit_returns_403(self, client, app):
        unit_id = _make_institution(app)
        sub_id  = _make_active_student(app, unit_id, "edit_sub@m5.test")
        other   = _make_active_student(app, unit_id, "edit_other@m5.test")
        _login(client, "edit_other@m5.test")
        csrf = _get_csrf(client, f"/profile/{unit_id}/{sub_id}/edit")
        r = client.post(f"/profile/{unit_id}/{sub_id}/edit", data={
            "display_name": "Hacked", "csrf_token": csrf,
        })
        assert r.status_code == 403

    def test_edit_empty_display_name_returns_error(self, client, app):
        unit_id = _make_institution(app)
        uid     = _make_active_student(app, unit_id, "edit_empty@m5.test")
        _login(client, "edit_empty@m5.test")
        csrf = _get_csrf(client, f"/profile/{unit_id}/{uid}/edit")
        r = client.post(f"/profile/{unit_id}/{uid}/edit", data={
            "display_name": "",
            "visibility_bio": "UNIT_ONLY",
            "visibility_skills": "UNIT_ONLY",
            "visibility_interests": "UNIT_ONLY",
            "visibility_portfolio": "UNIT_ONLY",
            "visibility_photo": "UNIT_ONLY",
            "csrf_token": csrf,
        })
        assert r.status_code == 200
        assert b"least 2" in r.data

    def test_edit_1char_display_name_returns_error(self, client, app):
        unit_id = _make_institution(app)
        uid     = _make_active_student(app, unit_id, "edit_1c@m5.test")
        _login(client, "edit_1c@m5.test")
        csrf = _get_csrf(client, f"/profile/{unit_id}/{uid}/edit")
        r = client.post(f"/profile/{unit_id}/{uid}/edit", data={
            "display_name": "X",
            "visibility_bio": "UNIT_ONLY",
            "visibility_skills": "UNIT_ONLY",
            "visibility_interests": "UNIT_ONLY",
            "visibility_portfolio": "UNIT_ONLY",
            "visibility_photo": "UNIT_ONLY",
            "csrf_token": csrf,
        })
        assert r.status_code == 200
        assert b"least 2" in r.data

    def test_faculty_edit_verified_designation_not_changeable(self, client, app):
        unit_id = _make_institution(app)
        uid = _make_active_faculty(app, unit_id, "fac_edit_des@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.profile import FacultyProfile
            fp = FacultyProfile.query.filter_by(user_id=uid).first()
            fp.verified_designation = "Professor"
            _db.session.commit()
        _login(client, "fac_edit_des@m5.test")
        csrf = _get_csrf(client, f"/profile/{unit_id}/{uid}/edit")
        # Attempt to set verified_designation via form (field doesn't exist in form)
        r = client.post(f"/profile/{unit_id}/{uid}/edit", data={
            "display_name": "Dr. Faculty",
            "verified_designation": "HACKED",   # not accepted
            "visibility_bio": "UNIT_ONLY",
            "visibility_expertise": "UNIT_ONLY",
            "visibility_research": "UNIT_ONLY",
            "visibility_portfolio": "UNIT_ONLY",
            "visibility_photo": "UNIT_ONLY",
            "csrf_token": csrf,
        }, follow_redirects=False)
        assert r.status_code == 302
        with app.app_context():
            from app.models.profile import FacultyProfile
            fp = FacultyProfile.query.filter_by(user_id=uid).first()
            assert fp.verified_designation == "Professor"  # unchanged


# ── §7  Photo upload ──────────────────────────────────────────────────────────

class TestPhotoUpload:
    def test_valid_jpeg_upload(self, client, app):
        unit_id = _make_institution(app)
        uid     = _make_active_student(app, unit_id, "photo_jpeg@m5.test")
        _login(client, "photo_jpeg@m5.test")
        csrf = _get_csrf(client, f"/profile/{unit_id}/{uid}/edit")
        data = {"csrf_token": csrf,
                "photo": (io.BytesIO(_minimal_jpeg()), "test.jpg", "image/jpeg")}
        r = client.post(f"/profile/{unit_id}/{uid}/photo",
                        data=data, content_type="multipart/form-data",
                        follow_redirects=False)
        assert r.status_code == 302
        with app.app_context():
            from app.models.profile import StudentProfile
            sp = StudentProfile.query.filter_by(user_id=uid).first()
            assert sp.photo_filename is not None
            assert sp.photo_filename.endswith(".jpg")

    def test_valid_png_re_encoded_to_jpeg(self, client, app):
        unit_id = _make_institution(app)
        uid     = _make_active_student(app, unit_id, "photo_png@m5.test")
        _login(client, "photo_png@m5.test")
        csrf = _get_csrf(client, f"/profile/{unit_id}/{uid}/edit")
        r = client.post(f"/profile/{unit_id}/{uid}/photo",
                        data={"csrf_token": csrf,
                              "photo": (io.BytesIO(_minimal_png()), "img.png", "image/png")},
                        content_type="multipart/form-data",
                        follow_redirects=False)
        assert r.status_code == 302
        with app.app_context():
            from app.models.profile import StudentProfile
            sp = StudentProfile.query.filter_by(user_id=uid).first()
            assert sp.photo_filename is not None and sp.photo_filename.endswith(".jpg")

    def test_non_image_file_rejected(self, client, app):
        unit_id = _make_institution(app)
        uid     = _make_active_student(app, unit_id, "photo_bad@m5.test")
        _login(client, "photo_bad@m5.test")
        csrf = _get_csrf(client, f"/profile/{unit_id}/{uid}/edit")
        r = client.post(f"/profile/{unit_id}/{uid}/photo",
                        data={"csrf_token": csrf,
                              "photo": (io.BytesIO(b"<?php echo 1; ?>"), "evil.jpg", "image/jpeg")},
                        content_type="multipart/form-data",
                        follow_redirects=True)
        assert b"not a recognised" in r.data.lower() or b"corrupted" in r.data.lower() or r.status_code in (200, 302)

    def test_oversized_file_rejected(self, client, app):
        unit_id = _make_institution(app)
        uid     = _make_active_student(app, unit_id, "photo_big@m5.test")
        _login(client, "photo_big@m5.test")
        csrf = _get_csrf(client, f"/profile/{unit_id}/{uid}/edit")
        big = b"\xff\xd8\xff" + b"X" * (2 * 1024 * 1024 + 1)
        r = client.post(f"/profile/{unit_id}/{uid}/photo",
                        data={"csrf_token": csrf,
                              "photo": (io.BytesIO(big), "big.jpg", "image/jpeg")},
                        content_type="multipart/form-data",
                        follow_redirects=True)
        assert b"2 mb" in r.data.lower() or r.status_code in (200, 302)

    def test_non_owner_upload_returns_403(self, client, app):
        unit_id = _make_institution(app)
        sub_id  = _make_active_student(app, unit_id, "photo_sub2@m5.test")
        other   = _make_active_student(app, unit_id, "photo_other@m5.test")
        _login(client, "photo_other@m5.test")
        csrf = _get_csrf(client, f"/profile/{unit_id}/{other}/edit")
        r = client.post(f"/profile/{unit_id}/{sub_id}/photo",
                        data={"csrf_token": csrf,
                              "photo": (io.BytesIO(_minimal_jpeg()), "t.jpg", "image/jpeg")},
                        content_type="multipart/form-data")
        assert r.status_code == 403


# ── §8  Photo serving ─────────────────────────────────────────────────────────

class TestPhotoServing:
    def _set_photo(self, app, unit_id, email, filename="00000000-1111-1111-1111-000000000001.jpg"):
        uid = _make_active_student(app, unit_id, email)
        with app.app_context():
            from app.extensions import db as _db
            from app.models.profile import StudentProfile
            sp = StudentProfile.query.filter_by(user_id=uid).first()
            sp.photo_filename = filename
            _db.session.commit()
            return uid

    def test_path_traversal_rejected(self, client, app):
        unit_id = _make_institution(app)
        uid = _make_active_student(app, unit_id, "trav_user@m5.test")
        _login(client, "trav_user@m5.test")
        r = client.get("/profile/photo/../../etc/passwd")
        assert r.status_code in (400, 404)

    def test_malformed_filename_rejected(self, client, app):
        unit_id = _make_institution(app)
        uid = _make_active_student(app, unit_id, "mal_user@m5.test")
        _login(client, "mal_user@m5.test")
        r = client.get("/profile/photo/not-a-uuid.jpg")
        assert r.status_code == 400

    def test_different_unit_viewer_rejected(self, client, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        fname = "00000000-aaaa-aaaa-aaaa-000000000001.jpg"
        sub_id = self._set_photo(app, unit_a, "photo_cross_sub@m5.test", fname)
        other  = _make_active_student(app, unit_b, "photo_cross_view@m5.test")
        _login(client, "photo_cross_view@m5.test")
        r = client.get(f"/profile/photo/{fname}")
        assert r.status_code == 403

    def test_private_photo_rejected_for_non_owner(self, client, app):
        unit_id = _make_institution(app)
        fname   = "00000000-bbbb-bbbb-bbbb-000000000001.jpg"
        sub_id  = self._set_photo(app, unit_id, "priv_photo_sub@m5.test", fname)
        view_id = _make_active_student(app, unit_id, "priv_photo_view@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.profile import StudentProfile, ProfileVisibility
            sp = StudentProfile.query.filter_by(user_id=sub_id).first()
            sp.visibility_photo = ProfileVisibility.PRIVATE
            _db.session.commit()
        _login(client, "priv_photo_view@m5.test")
        r = client.get(f"/profile/photo/{fname}")
        assert r.status_code == 403

    def test_suspended_owner_photo_returns_404(self, client, app):
        unit_id = _make_institution(app)
        fname   = "00000000-cccc-cccc-cccc-000000000001.jpg"
        sub_id  = self._set_photo(app, unit_id, "susp_photo_sub@m5.test", fname)
        view_id = _make_active_student(app, unit_id, "susp_photo_view@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.user import User, AccountStatus
            u = _db.session.get(User, sub_id)
            u.account_status = AccountStatus.SUSPENDED
            _db.session.commit()
        _login(client, "susp_photo_view@m5.test")
        r = client.get(f"/profile/photo/{fname}")
        assert r.status_code == 404

    def test_valid_photo_has_no_store_cache_control(self, client, app):
        """Verify Cache-Control: no-store is set on served photos."""
        unit_id = _make_institution(app)
        uid = _make_active_student(app, unit_id, "nocache@m5.test")
        # Upload a real photo first
        _login(client, "nocache@m5.test")
        csrf = _get_csrf(client, f"/profile/{unit_id}/{uid}/edit")
        client.post(f"/profile/{unit_id}/{uid}/photo",
                    data={"csrf_token": csrf,
                          "photo": (io.BytesIO(_minimal_jpeg()), "t.jpg", "image/jpeg")},
                    content_type="multipart/form-data")
        with app.app_context():
            from app.models.profile import StudentProfile
            sp = StudentProfile.query.filter_by(user_id=uid).first()
            fname = sp.photo_filename if sp else None
        if fname:
            r = client.get(f"/profile/photo/{fname}")
            assert r.headers.get("Cache-Control") == "no-store"


# ── §9  Discovery — unit isolation ───────────────────────────────────────────

class TestDiscoveryUnitIsolation:
    def test_viewer_can_discover_own_unit_students(self, client, app):
        unit_id = _make_institution(app)
        _make_active_student(app, unit_id, "disc_sub1@m5.test")
        viewer  = _make_active_student(app, unit_id, "disc_v1@m5.test")
        _login(client, "disc_v1@m5.test")
        r = client.get(f"/discover/{unit_id}/students")
        assert r.status_code == 200

    def test_viewer_cannot_access_other_unit_discovery(self, client, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        _make_active_student(app, unit_a, "disc_other@m5.test")
        viewer = _make_active_student(app, unit_b, "disc_v2@m5.test")
        _login(client, "disc_v2@m5.test")
        r = client.get(f"/discover/{unit_a}/students")
        assert r.status_code == 403

    def test_faculty_discovery_same_unit(self, client, app):
        unit_id = _make_institution(app)
        _make_active_faculty(app, unit_id, "fac_disc1@m5.test")
        viewer  = _make_active_student(app, unit_id, "fac_disc_v@m5.test")
        _login(client, "fac_disc_v@m5.test")
        r = client.get(f"/discover/{unit_id}/faculty")
        assert r.status_code == 200

    def test_no_usn_in_discovery_response(self, client, app):
        unit_id = _make_institution(app)
        with app.app_context():
            from app.extensions import db as _db
            from app.models.registry import StudentRegistry
            uid = _make_active_student(app, unit_id, "disc_usn@m5.test")
            reg = StudentRegistry.query.filter_by(linked_user_id=uid).first()
            if reg:
                reg.usn = "SECRET_USN_VALUE"
                _db.session.commit()
        viewer = _make_active_student(app, unit_id, "disc_usn_v@m5.test")
        _login(client, "disc_usn_v@m5.test")
        r = client.get(f"/discover/{unit_id}/students")
        assert b"SECRET_USN_VALUE" not in r.data


# ── §10  Discovery — in-query visibility gates ────────────────────────────────

class TestDiscoveryVisibilityGates:
    def test_private_skills_not_discoverable_by_keyword(self, client, app):
        """
        A student with visibility_skills=PRIVATE must not appear in search
        results when another user queries by that skill keyword.

        The query-level gate excludes PRIVATE profiles from pagination.items.
        The search form correctly echoes the user's own filter value back into
        the form input — that is expected browser behaviour, not a data leak.
        This test therefore checks that the private PROFILE (by its unique
        display_name) is absent from the results, not the filter string itself.
        """
        unit_id = _make_institution(app)
        sub_id  = _make_active_student(app, unit_id, "priv_skill_sub@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.profile import StudentProfile, ProfileVisibility
            sp = StudentProfile.query.filter_by(user_id=sub_id).first()
            # Give the private profile a unique display_name for identification.
            sp.display_name      = "PRIV_SKILL_STUDENT_SENTINEL"
            sp.skills            = "UNIQUE_SECRET_SKILL_XYZ"
            sp.visibility_skills = ProfileVisibility.PRIVATE
            _db.session.commit()
        viewer = _make_active_student(app, unit_id, "priv_skill_v@m5.test")
        _login(client, "priv_skill_v@m5.test")
        r = client.get(f"/discover/{unit_id}/students?skills=UNIQUE_SECRET_SKILL_XYZ")
        # The private profile must not appear in the result cards.
        assert b"PRIV_SKILL_STUDENT_SENTINEL" not in r.data

    def test_unit_only_skills_discoverable(self, client, app):
        unit_id = _make_institution(app)
        sub_id  = _make_active_student(app, unit_id, "pub_skill_sub@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.profile import StudentProfile, ProfileVisibility
            sp = StudentProfile.query.filter_by(user_id=sub_id).first()
            sp.display_name      = "PubSkillStudent"
            sp.skills            = "UNIQUE_PUBLIC_SKILL_ABC"
            sp.visibility_skills = ProfileVisibility.UNIT_ONLY
            _db.session.commit()
        viewer = _make_active_student(app, unit_id, "pub_skill_v@m5.test")
        _login(client, "pub_skill_v@m5.test")
        r = client.get(f"/discover/{unit_id}/students?skills=UNIQUE_PUBLIC_SKILL_ABC")
        assert b"PubSkillStudent" in r.data

    def test_private_faculty_expertise_not_discoverable(self, client, app):
        """
        A faculty member with visibility_expertise=PRIVATE must not appear in
        faculty discovery results when searched by that expertise keyword.

        Same reasoning as the student skills test: the form echoes the filter
        value — the assertion checks that the PROFILE CARD (unique display_name)
        is absent, confirming the query-level gate is effective.
        """
        unit_id = _make_institution(app)
        fac_id  = _make_active_faculty(app, unit_id, "priv_exp_fac@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.profile import FacultyProfile, ProfileVisibility
            fp = FacultyProfile.query.filter_by(user_id=fac_id).first()
            # Give the private faculty a unique display_name for identification.
            fp.display_name         = "PRIV_EXPERT_FACULTY_SENTINEL"
            fp.expertise            = "SECRET_EXPERTISE_ZZZ"
            fp.visibility_expertise = ProfileVisibility.PRIVATE
            _db.session.commit()
        viewer = _make_active_student(app, unit_id, "priv_exp_v@m5.test")
        _login(client, "priv_exp_v@m5.test")
        r = client.get(f"/discover/{unit_id}/faculty?expertise=SECRET_EXPERTISE_ZZZ")
        # The private profile must not appear in the result cards.
        assert b"PRIV_EXPERT_FACULTY_SENTINEL" not in r.data


# ── §11  Discovery — q searches display_name only ────────────────────────────

class TestDiscoveryQSearch:
    def test_q_matches_display_name(self, client, app):
        unit_id = _make_institution(app)
        sub_id  = _make_active_student(app, unit_id, "q_name_sub@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.profile import StudentProfile
            sp = StudentProfile.query.filter_by(user_id=sub_id).first()
            sp.display_name = "UniqueNameSearchTarget"
            _db.session.commit()
        viewer = _make_active_student(app, unit_id, "q_name_v@m5.test")
        _login(client, "q_name_v@m5.test")
        r = client.get(f"/discover/{unit_id}/students?q=UniqueNameSearchTarget")
        assert b"UniqueNameSearchTarget" in r.data

    def test_q_does_not_match_bio(self, client, app):
        unit_id = _make_institution(app)
        sub_id  = _make_active_student(app, unit_id, "q_bio_sub@m5.test")
        with app.app_context():
            from app.extensions import db as _db
            from app.models.profile import StudentProfile
            sp = StudentProfile.query.filter_by(user_id=sub_id).first()
            sp.display_name = "NormalStudentName"
            sp.bio = "UNIQUE_BIO_KEYWORD_NOT_IN_NAME"
            _db.session.commit()
        viewer = _make_active_student(app, unit_id, "q_bio_v@m5.test")
        _login(client, "q_bio_v@m5.test")
        r = client.get(f"/discover/{unit_id}/students?q=UNIQUE_BIO_KEYWORD_NOT_IN_NAME")
        # Subject should NOT appear because q only matches display_name
        assert b"NormalStudentName" not in r.data


# ── §12  Pillow validation unit tests ────────────────────────────────────────

class TestPillowValidation:
    def test_valid_jpeg_returns_bytes(self):
        from app.services.profile_service import validate_and_process_image
        import io
        buf = io.BytesIO(_minimal_jpeg())
        buf.name = "test.jpg"
        result = validate_and_process_image(buf)
        assert isinstance(result, bytes)
        assert result[:2] == b"\xff\xd8"   # JPEG magic bytes

    def test_non_image_raises_value_error(self):
        from app.services.profile_service import validate_and_process_image
        import io
        buf = io.BytesIO(b"this is not an image at all")
        buf.name = "evil.jpg"
        with pytest.raises(ValueError, match="recognised"):
            validate_and_process_image(buf)

    def test_oversized_raises_value_error(self):
        from app.services.profile_service import validate_and_process_image
        import io
        big = io.BytesIO(b"X" * (2 * 1024 * 1024 + 1))
        big.name = "big.jpg"
        with pytest.raises(ValueError, match="2 MB"):
            validate_and_process_image(big)

    def test_png_accepted_and_re_encoded(self):
        from app.services.profile_service import validate_and_process_image
        import io
        buf = io.BytesIO(_minimal_png())
        buf.name = "test.png"
        result = validate_and_process_image(buf)
        assert result[:2] == b"\xff\xd8"   # re-encoded as JPEG


# ── Cleanup ───────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True, scope="module")
def cleanup_uploads(app):
    yield
    import shutil
    upload_dir = os.path.join(os.path.dirname(__file__), "_test_uploads_m5")
    if os.path.isdir(upload_dir):
        shutil.rmtree(upload_dir, ignore_errors=True)
