"""
CampusConnect — tests/test_datetime_fix.py

Regression tests for the naive/aware datetime comparison bug:
  TypeError: can't compare offset-naive and offset-aware datetimes

Root cause:
  - SQLite stores DateTime(timezone=True) columns as naive UTC strings.
  - SQLAlchemy returns them as naive datetime objects (no tzinfo).
  - The opportunity and event detail routes previously passed
    `now = datetime.now(timezone.utc)` (aware) to templates.
  - Jinja2 template comparisons `opp.deadline < now` and
    `event.registration_deadline < now` raised TypeError at render time.

Fix:
  - Both detail routes now pass `now = datetime.utcnow()` (naive UTC).
  - Comparisons are between two naive UTC datetimes — consistent and correct.

Tests cover:
  - Opportunity detail renders 200 when deadline is in the past (expired).
  - Opportunity detail renders 200 when deadline is in the future (open).
  - Opportunity detail renders 200 when no deadline is set.
  - Event detail renders 200 when registration_deadline is in the past.
  - Event detail renders 200 when registration_deadline is in the future.
  - Event detail renders 200 when no registration_deadline is set.
"""

from __future__ import annotations

import os
import uuid
import datetime
import pytest

from app.extensions import db as _db


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    os.environ["SECRET_KEY"] = "test-secret-dtfix"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-dtfix"
    from app import create_app
    application = create_app("testing")
    application.config["MAIL_SUPPRESS_SEND"] = True
    with application.app_context():
        _db.create_all()
    yield application


@pytest.fixture(scope="module")
def tc(app):
    with app.test_client() as c:
        yield c


# ── Helpers ───────────────────────────────────────────────────────────────────

def _ensure_roles(app):
    with app.app_context():
        from app.models.rbac import Role
        for name in ("STUDENT", "FACULTY", "HOD", "PRINCIPAL", "PLATFORM_ADMIN"):
            if not Role.query.filter_by(name=name).first():
                _db.session.add(Role(id=str(uuid.uuid4()), name=name))
        _db.session.commit()


def _make_institution(app, label="") -> tuple:
    with app.app_context():
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(
            id=inst_id, name=f"DT College {label} {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id, name=f"DT Unit {unit_id[:6]}",
        ))
        _db.session.commit()
        return unit_id, inst_id


def _make_active_student(app, unit_id: str, email: str) -> str:
    _ensure_roles(app)
    with app.app_context():
        _db.session.close()
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.services.auth_service import _hash_password
        now = datetime.datetime.now(datetime.timezone.utc)
        uid = str(uuid.uuid4())
        _db.session.add(User(
            id=uid, email=email, account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!"),
        ))
        _db.session.flush()
        role = _db.session.query(Role).filter_by(name="STUDENT").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()), user_id=uid, role_id=role.id,
            unit_id=unit_id, status=AppointmentStatus.ACTIVE,
            appointed_by=uid, effective_from=now,
        ))
        _db.session.commit()
        return uid


def _make_opportunity(app, author_id: str, unit_id: str,
                      deadline: datetime.datetime | None = None,
                      naive: bool = True) -> str:
    """
    Create an opportunity with an optional deadline.

    ``naive=True`` stores a naive UTC datetime (simulating what SQLite returns).
    ``naive=False`` stores an aware UTC datetime (to test robustness when
    the application stores aware datetimes despite SQLite stripping tzinfo).
    """
    with app.app_context():
        from app.models.activity import Opportunity, OpportunityType, OpportunityStatus
        dl = deadline
        if dl is not None and not naive:
            # Store aware — SQLite will strip tz on retrieval; this tests the
            # write path works without error even with aware datetimes.
            pass
        opp = Opportunity(
            id=str(uuid.uuid4()),
            unit_id=unit_id,
            author_id=author_id,
            title="DT Test Opportunity",
            description="Datetime fix regression test.",
            opp_type=OpportunityType.INTERNSHIP,
            status=OpportunityStatus.OPEN,
            deadline=dl,
        )
        _db.session.add(opp)
        _db.session.commit()
        return opp.id


def _make_event(app, organiser_id: str, unit_id: str,
                reg_deadline: datetime.datetime | None = None) -> str:
    with app.app_context():
        from app.models.activity import Event, EventStatus, RegistrationMode
        now = datetime.datetime.now(datetime.timezone.utc)
        ev = Event(
            id=str(uuid.uuid4()),
            unit_id=unit_id,
            organiser_id=organiser_id,
            title="DT Test Event",
            event_date=now + datetime.timedelta(days=7),
            status=EventStatus.PUBLISHED,
            registration_mode=RegistrationMode.DIRECT,
            registration_deadline=reg_deadline,
        )
        _db.session.add(ev)
        _db.session.commit()
        return ev.id


def _get_csrf(html: bytes) -> str:
    import re
    m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', html)
    if m:
        return m.group(1).decode()
    m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', html)
    if m:
        return m.group(1).decode()
    return ""


def _login(tc, email: str):
    tc.delete_cookie("session")
    r = tc.get("/auth/login")
    csrf = _get_csrf(r.data)
    assert csrf, f"No CSRF for {email}"
    tc.post("/auth/login", data={
        "email": email, "password": "TestPassword1!", "csrf_token": csrf,
    }, follow_redirects=True)


# ── Opportunity datetime tests ─────────────────────────────────────────────────

class TestOpportunityDetailDatetime:

    def test_detail_with_past_naive_deadline_renders_200(self, tc, app):
        """
        Opportunity with a past naive-UTC deadline must render 200.

        This reproduces the original bug: SQLite stores the deadline as a
        naive datetime. The template compares `opp.deadline < now`. With a
        naive deadline and an aware `now`, this raised TypeError. The fix
        makes `now` naive UTC.
        """
        unit_id, _ = _make_institution(app, "OPP_PAST")
        email = "opp_past@dt.test"
        author_id = _make_active_student(app, unit_id, email)
        # Naive UTC datetime in the past — mirrors what SQLite returns
        past = datetime.datetime(2020, 1, 1, 12, 0, 0)  # explicit naive
        opp_id = _make_opportunity(app, author_id, unit_id, deadline=past)
        _login(tc, email)

        r = tc.get(f"/opportunities/{unit_id}/{opp_id}", follow_redirects=True)
        assert r.status_code == 200, (
            f"Expected 200 for expired opportunity, got {r.status_code}. "
            f"Body: {r.data[:300]}"
        )
        # Template should mark it as closed
        assert b"Closed" in r.data

    def test_detail_with_future_naive_deadline_renders_200(self, tc, app):
        """Opportunity with a future naive-UTC deadline renders 200 without error."""
        unit_id, _ = _make_institution(app, "OPP_FUTURE")
        email = "opp_future@dt.test"
        author_id = _make_active_student(app, unit_id, email)
        future = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(days=30)
        opp_id = _make_opportunity(app, author_id, unit_id, deadline=future)
        _login(tc, email)

        r = tc.get(f"/opportunities/{unit_id}/{opp_id}", follow_redirects=True)
        assert r.status_code == 200
        # Must NOT show "(Closed)" for a future deadline
        assert b"(Closed)" not in r.data

    def test_detail_with_no_deadline_renders_200(self, tc, app):
        """Opportunity without a deadline renders 200 (deadline section not shown)."""
        unit_id, _ = _make_institution(app, "OPP_NODEL")
        email = "opp_nodel@dt.test"
        author_id = _make_active_student(app, unit_id, email)
        opp_id = _make_opportunity(app, author_id, unit_id, deadline=None)
        _login(tc, email)

        r = tc.get(f"/opportunities/{unit_id}/{opp_id}", follow_redirects=True)
        assert r.status_code == 200

    def test_detail_with_past_aware_deadline_renders_200(self, tc, app):
        """
        Opportunity whose deadline was stored as aware UTC (tzinfo=UTC) also
        renders correctly. SQLAlchemy/SQLite strips tzinfo on round-trip, so
        this effectively tests the same naive path, but confirms no crash on
        the write path either.
        """
        unit_id, _ = _make_institution(app, "OPP_AWARE")
        email = "opp_aware@dt.test"
        author_id = _make_active_student(app, unit_id, email)
        past_aware = datetime.datetime(2020, 6, 15, 10, 0, 0,
                                       tzinfo=datetime.timezone.utc)
        opp_id = _make_opportunity(app, author_id, unit_id,
                                   deadline=past_aware, naive=False)
        _login(tc, email)

        r = tc.get(f"/opportunities/{unit_id}/{opp_id}", follow_redirects=True)
        assert r.status_code == 200


# ── Event datetime tests ───────────────────────────────────────────────────────

class TestEventDetailDatetime:

    def test_detail_with_past_registration_deadline_renders_200(self, tc, app):
        """
        Event with a past registration deadline renders 200.
        Same naive/aware bug applies to `event.registration_deadline < now`.
        """
        unit_id, _ = _make_institution(app, "EV_PAST")
        email = "ev_past@dt.test"
        author_id = _make_active_student(app, unit_id, email)
        past = datetime.datetime(2020, 3, 1, 9, 0, 0)  # naive UTC, in the past
        ev_id = _make_event(app, author_id, unit_id, reg_deadline=past)
        _login(tc, email)

        r = tc.get(f"/events/{unit_id}/{ev_id}", follow_redirects=True)
        assert r.status_code == 200, (
            f"Expected 200 for event with past deadline, got {r.status_code}."
        )
        assert b"closed" in r.data.lower() or b"Registration has closed" in r.data

    def test_detail_with_future_registration_deadline_renders_200(self, tc, app):
        """Event with a future registration deadline renders 200."""
        unit_id, _ = _make_institution(app, "EV_FUTURE")
        email = "ev_future@dt.test"
        author_id = _make_active_student(app, unit_id, email)
        future = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(days=14)
        ev_id = _make_event(app, author_id, unit_id, reg_deadline=future)
        _login(tc, email)

        r = tc.get(f"/events/{unit_id}/{ev_id}", follow_redirects=True)
        assert r.status_code == 200

    def test_detail_with_no_registration_deadline_renders_200(self, tc, app):
        """Event without a registration deadline renders 200."""
        unit_id, _ = _make_institution(app, "EV_NODEL")
        email = "ev_nodel@dt.test"
        author_id = _make_active_student(app, unit_id, email)
        ev_id = _make_event(app, author_id, unit_id, reg_deadline=None)
        _login(tc, email)

        r = tc.get(f"/events/{unit_id}/{ev_id}", follow_redirects=True)
        assert r.status_code == 200
