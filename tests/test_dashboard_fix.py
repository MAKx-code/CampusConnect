"""
CampusConnect — tests/test_dashboard_fix.py

Focused regression test: campus dashboard renders without HTTP 500 when
upcoming events are present (the url_for 'events.event_detail' → 'events.detail' fix).
"""

from __future__ import annotations

import uuid
import datetime
import pytest
import os

from app.extensions import db as _db


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    os.environ["SECRET_KEY"] = "test-secret-dashfix"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-dashfix"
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


def _make_institution(app):
    with app.app_context():
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(
            id=inst_id, name=f"DashFix College {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id, name=f"DashFix Unit {unit_id[:6]}",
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


def _make_published_future_event(app, unit_id: str, publisher_id: str) -> str:
    """Create a PUBLISHED event with a future date so it appears on the dashboard."""
    with app.app_context():
        from app.models.activity import Event, EventStatus, RegistrationMode
        now = datetime.datetime.now(datetime.timezone.utc)
        event = Event(
            id=str(uuid.uuid4()),
            unit_id=unit_id,
            organiser_id=publisher_id,
            title="Test Dashboard Event",
            description="Created for dashboard regression test.",
            venue="Room 101",
            event_date=now + datetime.timedelta(days=7),
            registration_deadline=now + datetime.timedelta(days=5),
            status=EventStatus.PUBLISHED,
            registration_mode=RegistrationMode.DIRECT,
            capacity=50,
        )
        _db.session.add(event)
        _db.session.commit()
        return event.id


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
    assert csrf, f"No CSRF token on login page for {email}"
    tc.post("/auth/login", data={
        "email": email, "password": "TestPassword1!", "csrf_token": csrf,
    }, follow_redirects=True)


# ── Test ──────────────────────────────────────────────────────────────────────

class TestDashboardRendersWithEvents:

    def test_campus_dashboard_renders_200_with_upcoming_event(self, tc, app):
        """
        The campus dashboard must return HTTP 200 when upcoming events are present.

        Regression: previously crashed with HTTP 500 because the template called
        url_for('events.event_detail', ...) which does not exist.
        The correct endpoint is 'events.detail'.
        """
        unit_id, _ = _make_institution(app)
        email = "dashfix_student@test.test"
        user_id = _make_active_student(app, unit_id, email)
        _make_published_future_event(app, unit_id, user_id)

        _login(tc, email)
        r = tc.get(f"/dashboard/{unit_id}/", follow_redirects=False)

        assert r.status_code == 200, (
            f"Dashboard returned {r.status_code}; "
            f"expected 200. Body excerpt: {r.data[:500]}"
        )
        # Confirm the events section is rendered (not silently empty)
        assert b"Test Dashboard Event" in r.data, (
            "Dashboard response did not include the upcoming event title."
        )

    def test_campus_dashboard_renders_200_without_events(self, tc, app):
        """Dashboard must also render cleanly when there are no upcoming events."""
        unit_id, _ = _make_institution(app)
        email = "dashfix_no_events@test.test"
        _make_active_student(app, unit_id, email)

        _login(tc, email)
        r = tc.get(f"/dashboard/{unit_id}/", follow_redirects=False)
        assert r.status_code == 200, (
            f"Dashboard (no events) returned {r.status_code}; expected 200."
        )
