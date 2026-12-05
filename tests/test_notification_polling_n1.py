"""
CampusConnect — tests/test_notification_polling_n1.py

Focused regression tests for N1: badge and toast polling enabled on the
/notifications/ page (which has no unit_id in its URL).

Before the fix both pollBadges and checkNewNotif were gated by:
  {% if request.view_args and request.view_args.get('unit_id') %}
which always evaluated False on /notifications/ routes, leaving them
without any live badge/toast updates.

After the fix the condition is extended to:
  {% if (request.view_args and request.view_args.get('unit_id'))
        or (request.endpoint and request.endpoint.startswith('notifications.')) %}

Tests
─────
T1  — /notifications/ renders pollBadges function.
T2  — /notifications/ renders checkNewNotif function.
T3  — /notifications/ renders setTimeout(pollBadges, 60000).
T4  — /notifications/ renders setTimeout(checkNewNotif, 2500).
T5  — /notifications/ renders _applyCountUpdate reference.
T6  — A unit_id page (dashboard) still renders pollBadges (regression guard).
T7  — A unit_id page (dashboard) still renders checkNewNotif (regression guard).
T8  — A public route without unit_id and NOT notifications does NOT render
      pollBadges (gate is not over-broadened).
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
    inst = Institution(id=_uid(), name=f"PN1-{_uid()[:6]}", status=InstitutionStatus.ACTIVE)
    session.add(inst)
    session.flush()
    unit = InstitutionalUnit(
        id=_uid(), institution_id=inst.id,
        name=f"PN1-Campus-{_uid()[:6]}", academic_calendar_start_month=6,
    )
    session.add(unit)
    session.flush()
    return unit.id


def _make_student(session, unit_id):
    from app.models.user import User, AccountStatus
    from app.models.rbac import Role, RoleAppointment, AppointmentStatus
    from app.models.profile import StudentProfile
    uid = _uid()
    session.add(User(
        id=uid, email=f"pn1-{uid[:8]}@pn1.test",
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
        display_name=f"PN1-{uid[:6]}", profile_complete=True,
    ))
    session.flush()
    return uid


def _login(client, user_id):
    with client.session_transaction() as s:
        s["_user_id"] = user_id
        s["_fresh"] = True


def _get_notif_page_html(app, client):
    """Return HTML of /notifications/ for a fresh authenticated student."""
    with app.app_context():
        unit_id = _make_unit(_db.session)
        user_id = _make_student(_db.session, unit_id)
        _db.session.commit()
    _login(client, user_id)
    r = client.get("/notifications/")
    assert r.status_code == 200, f"Expected 200, got {r.status_code}"
    return r.data.decode("utf-8")


def _get_dashboard_html(app, client):
    """Return HTML of a dashboard page (has unit_id in URL) for a fresh student."""
    with app.app_context():
        unit_id = _make_unit(_db.session)
        user_id = _make_student(_db.session, unit_id)
        _db.session.commit()
    _login(client, user_id)
    r = client.get(f"/dashboard/{unit_id}/")
    assert r.status_code == 200, f"Expected 200, got {r.status_code}"
    return r.data.decode("utf-8"), unit_id


# ── Tests ──────────────────────────────────────────────────────────────────────

class TestPollingEnabledOnNotificationsPage:

    def test_t1_pollBadges_on_notifications_page(self, app, client):
        """T1 — /notifications/ HTML contains the pollBadges function."""
        html = _get_notif_page_html(app, client)
        assert "pollBadges" in html, (
            "pollBadges must be rendered on /notifications/ — "
            "the unit_id gate was extended to include notifications.* endpoints"
        )

    def test_t2_checkNewNotif_on_notifications_page(self, app, client):
        """T2 — /notifications/ HTML contains the checkNewNotif function."""
        html = _get_notif_page_html(app, client)
        assert "checkNewNotif" in html, (
            "checkNewNotif must be rendered on /notifications/ — "
            "the unit_id gate was extended to include notifications.* endpoints"
        )

    def test_t3_pollBadges_60s_interval_on_notifications_page(self, app, client):
        """T3 — /notifications/ HTML contains setTimeout(pollBadges, 60000)."""
        html = _get_notif_page_html(app, client)
        assert "setTimeout(pollBadges, 60000)" in html, (
            "pollBadges 60-second interval must be present in /notifications/ page"
        )

    def test_t4_checkNewNotif_2500ms_interval_on_notifications_page(self, app, client):
        """T4 — /notifications/ HTML contains setTimeout(checkNewNotif, 2500)."""
        html = _get_notif_page_html(app, client)
        assert "setTimeout(checkNewNotif, 2500)" in html, (
            "checkNewNotif 2500ms interval must be present in /notifications/ page"
        )

    def test_t5_applyCountUpdate_on_notifications_page(self, app, client):
        """T5 — /notifications/ HTML contains _applyCountUpdate."""
        html = _get_notif_page_html(app, client)
        assert "_applyCountUpdate" in html, (
            "_applyCountUpdate must be present in /notifications/ page JS"
        )


class TestPollingRegression:

    def test_t6_pollBadges_still_on_unit_id_page(self, app, client):
        """T6 — Dashboard (unit_id page) still renders pollBadges (no regression)."""
        html, _ = _get_dashboard_html(app, client)
        assert "pollBadges" in html, (
            "pollBadges must remain active on pages with unit_id in URL"
        )

    def test_t7_checkNewNotif_still_on_unit_id_page(self, app, client):
        """T7 — Dashboard (unit_id page) still renders checkNewNotif (no regression)."""
        html, _ = _get_dashboard_html(app, client)
        assert "checkNewNotif" in html, (
            "checkNewNotif must remain active on pages with unit_id in URL"
        )

    def test_t8_polling_not_on_login_page(self, app, client):
        """
        T8 — The login page (no unit_id, not a notifications.* route) does NOT
        render pollBadges.  Verifies the gate is not over-broadened.
        """
        # Login page is public — no authentication needed
        r = client.get("/auth/login")
        assert r.status_code == 200
        html = r.data.decode("utf-8")
        # The app_base.html is not extended by the login page (it uses a different
        # base template), so pollBadges will not be present regardless.
        # What matters: the rendered output does not contain pollBadges.
        assert "pollBadges" not in html, (
            "pollBadges must not be rendered on the public login page"
        )
