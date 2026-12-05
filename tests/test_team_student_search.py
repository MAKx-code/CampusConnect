"""
CampusConnect — tests/test_team_student_search.py

Focused regression suite for the Teams student search/autocomplete endpoint.

GET /teams/<unit_id>/search-students?q=<query>

T1  — Returns matching students by display_name substring (case-insensitive).
T2  — Returns matching students by email substring (case-insensitive).
T3  — Returns empty list when query is shorter than 2 characters.
T4  — Excludes the current (requesting) user from results.
T5  — Excludes students from a different unit (cross-unit isolation).
T6  — Returns at most 10 results.
T7  — Returns 401/redirect for unauthenticated requests.
T8  — Returns 403 for a user not in the unit.
T9  — Returns empty list when no students match the query.
T10 — Returns JSON (Content-Type application/json).
"""

from __future__ import annotations

import datetime
import json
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
        _seed_roles(_db.session)
    yield application
    with application.app_context():
        _db.drop_all()


@pytest.fixture
def client(app):
    with app.test_client() as c:
        yield c


# ── Helpers ────────────────────────────────────────────────────────────────────

def _uid():
    return str(uuid.uuid4())


def _seed_roles(session):
    from app.models.rbac import Role
    for name in ("STUDENT", "FACULTY", "PLATFORM_ADMIN", "PRINCIPAL", "HOD"):
        if not session.query(Role).filter_by(name=name).first():
            session.add(Role(id=_uid(), name=name, description=name))
    session.commit()


def _make_unit(session):
    from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
    inst = Institution(id=_uid(), name=f"SS-{_uid()[:6]}", status=InstitutionStatus.ACTIVE)
    session.add(inst)
    session.flush()
    unit = InstitutionalUnit(
        id=_uid(), institution_id=inst.id,
        name=f"SS-Campus-{_uid()[:6]}", academic_calendar_start_month=6,
    )
    session.add(unit)
    session.flush()
    return unit.id


def _make_student(session, unit_id, display_name=None, email=None):
    from app.models.user import User, AccountStatus
    from app.models.rbac import Role, RoleAppointment, AppointmentStatus
    from app.models.profile import StudentProfile
    uid = _uid()
    email = email or f"ss-{uid[:8]}@ss.test"
    display_name = display_name or f"SS-{uid[:6]}"
    session.add(User(
        id=uid, email=email,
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
        display_name=display_name, profile_complete=True,
    ))
    session.flush()
    return uid


def _login(client, user_id):
    with client.session_transaction() as s:
        s["_user_id"] = user_id
        s["_fresh"] = True


# ── Tests ──────────────────────────────────────────────────────────────────────

class TestStudentSearchEndpoint:

    def test_t1_match_by_display_name(self, app, client):
        """T1 — Matching by display_name substring (case-insensitive)."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid, display_name="Alice Leader")
            _make_student(_db.session, uid, display_name="Bob Teammate")
            _make_student(_db.session, uid, display_name="Charlie Teammate")
            _db.session.commit()

        _login(client, leader)
        r = client.get(f"/teams/{uid}/search-students?q=teammate")
        assert r.status_code == 200
        data = json.loads(r.data)
        names = [d["display_name"] for d in data]
        assert "Bob Teammate" in names
        assert "Charlie Teammate" in names
        assert "Alice Leader" not in names  # current user excluded

    def test_t2_match_by_email(self, app, client):
        """T2 — Matching by email substring."""
        with app.app_context():
            uid = _make_unit(_db.session)
            searcher = _make_student(_db.session, uid, display_name="Searcher")
            target_id = _make_student(
                _db.session, uid,
                display_name="Email Target",
                email="unique-email-xyz@testdomain.test",
            )
            _db.session.commit()

        _login(client, searcher)
        r = client.get(f"/teams/{uid}/search-students?q=unique-email-xyz")
        assert r.status_code == 200
        data = json.loads(r.data)
        assert any(d["user_id"] == target_id for d in data), (
            "Student should be found by email substring"
        )

    def test_t3_short_query_returns_empty(self, app, client):
        """T3 — Query shorter than 2 characters returns empty list."""
        with app.app_context():
            uid = _make_unit(_db.session)
            searcher = _make_student(_db.session, uid)
            _db.session.commit()

        _login(client, searcher)
        for q in ("", "a"):
            r = client.get(f"/teams/{uid}/search-students?q={q}")
            assert r.status_code == 200
            assert json.loads(r.data) == [], f"q={q!r} must return empty list"

    def test_t4_excludes_current_user(self, app, client):
        """T4 — The requesting user is never included in results."""
        with app.app_context():
            uid = _make_unit(_db.session)
            searcher = _make_student(_db.session, uid, display_name="SelfSearch User")
            _db.session.commit()

        _login(client, searcher)
        r = client.get(f"/teams/{uid}/search-students?q=SelfSearch")
        assert r.status_code == 200
        data = json.loads(r.data)
        assert all(d["user_id"] != searcher for d in data), (
            "Current user must not appear in search results"
        )

    def test_t5_cross_unit_isolation(self, app, client):
        """T5 — Students from a different unit are not returned."""
        with app.app_context():
            uid_a = _make_unit(_db.session)
            uid_b = _make_unit(_db.session)
            searcher = _make_student(_db.session, uid_a, display_name="Unit A Searcher")
            other_unit_student = _make_student(
                _db.session, uid_b, display_name="Unit B Outsider"
            )
            _db.session.commit()

        _login(client, searcher)
        r = client.get(f"/teams/{uid_a}/search-students?q=Outsider")
        assert r.status_code == 200
        data = json.loads(r.data)
        assert not any(d["user_id"] == other_unit_student for d in data), (
            "Students from a different unit must not appear in results"
        )

    def test_t6_max_ten_results(self, app, client):
        """T6 — At most 10 results are returned."""
        with app.app_context():
            uid = _make_unit(_db.session)
            searcher = _make_student(_db.session, uid, display_name="Searcher MaxTen")
            for i in range(15):
                _make_student(_db.session, uid, display_name=f"MaxTen Student {i:02d}")
            _db.session.commit()

        _login(client, searcher)
        r = client.get(f"/teams/{uid}/search-students?q=MaxTen Student")
        assert r.status_code == 200
        data = json.loads(r.data)
        assert len(data) <= 10, f"Must not return more than 10 results, got {len(data)}"

    def test_t7_unauthenticated_redirected(self, app, client):
        """T7 — Unauthenticated request gets redirected (not 200)."""
        with app.app_context():
            uid = _make_unit(_db.session)
            _db.session.commit()

        # No login — fresh client session
        with app.test_client() as anon:
            r = anon.get(f"/teams/{uid}/search-students?q=test")
            assert r.status_code in (302, 401), (
                f"Unauthenticated request must redirect or return 401, got {r.status_code}"
            )

    def test_t8_non_unit_member_gets_403(self, app, client):
        """T8 — A user not in the unit gets 403."""
        with app.app_context():
            uid_a = _make_unit(_db.session)
            uid_b = _make_unit(_db.session)
            outsider = _make_student(_db.session, uid_b)  # only in uid_b
            _db.session.commit()

        _login(client, outsider)
        r = client.get(f"/teams/{uid_a}/search-students?q=test")
        assert r.status_code == 403, (
            f"User not in unit must get 403, got {r.status_code}"
        )

    def test_t9_no_match_returns_empty_list(self, app, client):
        """T9 — Query with no matches returns an empty JSON array."""
        with app.app_context():
            uid = _make_unit(_db.session)
            searcher = _make_student(_db.session, uid)
            _db.session.commit()

        _login(client, searcher)
        r = client.get(f"/teams/{uid}/search-students?q=zzzzznotexist")
        assert r.status_code == 200
        assert json.loads(r.data) == []

    def test_t10_response_is_json(self, app, client):
        """T10 — Response Content-Type is application/json."""
        with app.app_context():
            uid = _make_unit(_db.session)
            searcher = _make_student(_db.session, uid)
            _db.session.commit()

        _login(client, searcher)
        r = client.get(f"/teams/{uid}/search-students?q=test")
        assert "application/json" in r.content_type, (
            f"Expected JSON content type, got {r.content_type!r}"
        )
