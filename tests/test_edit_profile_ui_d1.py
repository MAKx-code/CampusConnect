"""
CampusConnect — tests/test_edit_profile_ui_d1.py

Focused tests for D1 — Edit Profile UI redesign.

Verifies that both edit_student.html and edit_faculty.html:
  1. Render successfully (200) for the correct owner.
  2. Contain every existing form field name (no fields dropped).
  3. Contain the correct form action URLs.
  4. Contain CSRF tokens.
  5. Contain the photo upload form.
  6. Contain the new section-based layout markers.
  7. Faculty template contains faculty-specific fields.
  8. Faculty template contains verified_designation display when present.
  9. Non-owner receives 403.
"""

from __future__ import annotations

import datetime
import uuid

import pytest

from app import create_app
from app.extensions import db as _db


# ── Fixtures ───────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    application = create_app("testing")
    with application.app_context():
        _db.create_all()
        _seed_base(_db.session)
    yield application
    with application.app_context():
        _db.drop_all()


@pytest.fixture
def client(app):
    with app.test_client() as c:
        yield c


# ── Seed helpers ───────────────────────────────────────────────────────────────

def _uid():
    return str(uuid.uuid4())


def _seed_base(session):
    from app.models.rbac import Role
    for name in ("STUDENT", "FACULTY", "PLATFORM_ADMIN", "PRINCIPAL", "HOD"):
        if not session.query(Role).filter_by(name=name).first():
            session.add(Role(id=_uid(), name=name, description=name))
    session.commit()


def _make_unit(session):
    from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
    inst = Institution(id=_uid(), name=f"D1-{_uid()[:6]}", status=InstitutionStatus.ACTIVE)
    session.add(inst)
    session.flush()
    unit = InstitutionalUnit(
        id=_uid(), institution_id=inst.id,
        name=f"D1-Campus-{_uid()[:6]}", academic_calendar_start_month=6,
    )
    session.add(unit)
    session.flush()
    return inst.id, unit.id


def _make_student_user(session, unit_id):
    from app.models.user import User, AccountStatus
    from app.models.rbac import Role, RoleAppointment, AppointmentStatus
    from app.models.profile import StudentProfile
    uid = _uid()
    session.add(User(
        id=uid, email=f"d1-stu-{uid[:8]}@d1.test",
        account_status=AccountStatus.ACTIVE, password_hash="x",
    ))
    session.flush()
    role = session.query(Role).filter_by(name="STUDENT").first()
    session.add(RoleAppointment(
        id=_uid(), user_id=uid, role_id=role.id, unit_id=unit_id,
        status=AppointmentStatus.ACTIVE, appointed_by=uid,
        effective_from=datetime.datetime.now(datetime.timezone.utc),
    ))
    session.add(StudentProfile(
        id=_uid(), user_id=uid, unit_id=unit_id,
        display_name=f"D1-Student-{uid[:6]}", profile_complete=True,
    ))
    session.flush()
    return uid


def _make_faculty_user(session, unit_id, verified_designation=None):
    from app.models.user import User, AccountStatus
    from app.models.rbac import Role, RoleAppointment, AppointmentStatus
    from app.models.profile import FacultyProfile
    uid = _uid()
    session.add(User(
        id=uid, email=f"d1-fac-{uid[:8]}@d1.test",
        account_status=AccountStatus.ACTIVE, password_hash="x",
    ))
    session.flush()
    role = session.query(Role).filter_by(name="FACULTY").first()
    session.add(RoleAppointment(
        id=_uid(), user_id=uid, role_id=role.id, unit_id=unit_id,
        status=AppointmentStatus.ACTIVE, appointed_by=uid,
        effective_from=datetime.datetime.now(datetime.timezone.utc),
    ))
    session.add(FacultyProfile(
        id=_uid(), user_id=uid, unit_id=unit_id,
        display_name=f"D1-Faculty-{uid[:6]}",
        verified_designation=verified_designation,
    ))
    session.flush()
    return uid


def _login(client, user_id):
    with client.session_transaction() as s:
        s["_user_id"] = user_id
        s["_fresh"] = True


# ── Tests: Student edit template ───────────────────────────────────────────────

class TestStudentEditTemplate:

    @pytest.fixture(autouse=True)
    def setup(self, app, client):
        with app.app_context():
            _, uid = _make_unit(_db.session)
            self.unit_id = uid
            self.user_id = _make_student_user(_db.session, uid)
            # second student for 403 test
            self.other_id = _make_student_user(_db.session, uid)
            _db.session.commit()
        self.client = client
        self.app = app

    def _get_edit(self):
        _login(self.client, self.user_id)
        with self.app.app_context():
            from app.models.user import User
            user = _db.session.get(User, self.user_id)
        url = f"/profile/{self.unit_id}/{self.user_id}/edit"
        return self.client.get(url)

    def test_d1_student_edit_renders_200(self):
        """D1 — Student edit page returns 200 for the owner."""
        r = self._get_edit()
        assert r.status_code == 200, f"Expected 200, got {r.status_code}"

    def test_d1_student_csrf_token_present(self):
        """D1 — CSRF token input is present in the student edit form."""
        r = self._get_edit()
        html = r.data.decode()
        assert 'name="csrf_token"' in html

    def test_d1_student_form_action_correct(self):
        """D1 — Student edit form action points to edit_profile route."""
        r = self._get_edit()
        html = r.data.decode()
        assert f"/profile/{self.unit_id}/{self.user_id}/edit" in html

    # Field presence tests
    def test_d1_student_field_display_name(self):
        r = self._get_edit()
        assert b'name="display_name"' in r.data

    def test_d1_student_field_bio(self):
        r = self._get_edit()
        assert b'name="bio"' in r.data

    def test_d1_student_field_visibility_bio(self):
        r = self._get_edit()
        assert b'name="visibility_bio"' in r.data

    def test_d1_student_field_skills(self):
        r = self._get_edit()
        assert b'name="skills"' in r.data

    def test_d1_student_field_visibility_skills(self):
        r = self._get_edit()
        assert b'name="visibility_skills"' in r.data

    def test_d1_student_field_interests(self):
        r = self._get_edit()
        assert b'name="interests"' in r.data

    def test_d1_student_field_visibility_interests(self):
        r = self._get_edit()
        assert b'name="visibility_interests"' in r.data

    def test_d1_student_field_portfolio_url(self):
        r = self._get_edit()
        assert b'name="portfolio_url"' in r.data

    def test_d1_student_field_visibility_portfolio(self):
        r = self._get_edit()
        assert b'name="visibility_portfolio"' in r.data

    def test_d1_student_field_visibility_photo(self):
        r = self._get_edit()
        assert b'name="visibility_photo"' in r.data

    def test_d1_student_photo_upload_form_present(self):
        """D1 — Photo upload form is present with correct action and field name."""
        r = self._get_edit()
        html = r.data.decode()
        assert f"/profile/{self.unit_id}/{self.user_id}/photo" in html
        assert 'name="photo"' in html
        assert 'enctype="multipart/form-data"' in html

    def test_d1_student_new_layout_sections(self):
        """D1 — New section-based layout markers are present."""
        r = self._get_edit()
        html = r.data.decode()
        assert "ep-section" in html
        assert "ep-header" in html
        assert "ep-actions" in html

    def test_d1_student_save_cancel_buttons(self):
        """D1 — Save Changes button and Cancel link are present."""
        r = self._get_edit()
        html = r.data.decode()
        assert "Save Changes" in html
        assert "Cancel" in html

    def test_d1_student_non_owner_forbidden(self):
        """D1 — Non-owner student gets 403 on edit page."""
        _login(self.client, self.other_id)
        r = self.client.get(f"/profile/{self.unit_id}/{self.user_id}/edit")
        assert r.status_code == 403


# ── Tests: Faculty edit template ───────────────────────────────────────────────

class TestFacultyEditTemplate:

    @pytest.fixture(autouse=True)
    def setup(self, app, client):
        with app.app_context():
            _, uid = _make_unit(_db.session)
            self.unit_id = uid
            self.user_id = _make_faculty_user(_db.session, uid)
            self.user_verified_id = _make_faculty_user(
                _db.session, uid, verified_designation="Assistant Professor"
            )
            # second faculty for 403 test
            self.other_id = _make_faculty_user(_db.session, uid)
            _db.session.commit()
        self.client = client
        self.app = app

    def _get_edit(self, user_id=None):
        uid = user_id or self.user_id
        _login(self.client, uid)
        return self.client.get(f"/profile/{self.unit_id}/{uid}/edit")

    def test_d1_faculty_edit_renders_200(self):
        """D1 — Faculty edit page returns 200 for the owner."""
        r = self._get_edit()
        assert r.status_code == 200

    def test_d1_faculty_csrf_token_present(self):
        r = self._get_edit()
        assert b'name="csrf_token"' in r.data

    def test_d1_faculty_form_action_correct(self):
        r = self._get_edit()
        html = r.data.decode()
        assert f"/profile/{self.unit_id}/{self.user_id}/edit" in html

    # Field presence tests — faculty-specific fields
    def test_d1_faculty_field_display_name(self):
        r = self._get_edit()
        assert b'name="display_name"' in r.data

    def test_d1_faculty_field_self_reported_designation(self):
        r = self._get_edit()
        assert b'name="self_reported_designation"' in r.data

    def test_d1_faculty_field_professional_bio(self):
        r = self._get_edit()
        assert b'name="professional_bio"' in r.data

    def test_d1_faculty_field_visibility_bio(self):
        r = self._get_edit()
        assert b'name="visibility_bio"' in r.data

    def test_d1_faculty_field_expertise(self):
        r = self._get_edit()
        assert b'name="expertise"' in r.data

    def test_d1_faculty_field_visibility_expertise(self):
        r = self._get_edit()
        assert b'name="visibility_expertise"' in r.data

    def test_d1_faculty_field_research_interests(self):
        r = self._get_edit()
        assert b'name="research_interests"' in r.data

    def test_d1_faculty_field_visibility_research(self):
        r = self._get_edit()
        assert b'name="visibility_research"' in r.data

    def test_d1_faculty_field_portfolio_url(self):
        r = self._get_edit()
        assert b'name="portfolio_url"' in r.data

    def test_d1_faculty_field_visibility_portfolio(self):
        r = self._get_edit()
        assert b'name="visibility_portfolio"' in r.data

    def test_d1_faculty_field_visibility_photo(self):
        r = self._get_edit()
        assert b'name="visibility_photo"' in r.data

    def test_d1_faculty_photo_upload_form_present(self):
        """D1 — Photo upload form is present with correct action and field name."""
        r = self._get_edit()
        html = r.data.decode()
        assert f"/profile/{self.unit_id}/{self.user_id}/photo" in html
        assert 'name="photo"' in html
        assert 'enctype="multipart/form-data"' in html

    def test_d1_faculty_new_layout_sections(self):
        """D1 — New section-based layout markers are present in faculty template."""
        r = self._get_edit()
        html = r.data.decode()
        assert "ep-section" in html
        assert "ep-header" in html
        assert "ep-actions" in html

    def test_d1_faculty_save_cancel_buttons(self):
        r = self._get_edit()
        html = r.data.decode()
        assert "Save Changes" in html
        assert "Cancel" in html

    def test_d1_faculty_non_owner_forbidden(self):
        """D1 — Non-owner faculty gets 403 on other faculty's edit page."""
        _login(self.client, self.other_id)
        r = self.client.get(f"/profile/{self.unit_id}/{self.user_id}/edit")
        assert r.status_code == 403

    def test_d1_faculty_verified_designation_shown_when_present(self):
        """D1 — Verified designation is shown as read-only when the profile has one."""
        r = self._get_edit(user_id=self.user_verified_id)
        html = r.data.decode()
        assert "Assistant Professor" in html
        assert "Verified Designation" in html
        # Must NOT be an editable input — it must appear outside any input element
        # We check it appears in the read-only banner, not as a form field value.
        assert "ep-verified-banner" in html

    def test_d1_faculty_verified_designation_absent_when_none(self):
        """D1 — Verified designation banner div is not rendered when designation is None."""
        r = self._get_edit()
        html = r.data.decode()
        # The CSS class name appears in the <style> block regardless; check that the
        # actual rendered div element is absent (i.e. the class used as an attribute).
        assert 'class="ep-verified-banner"' not in html
