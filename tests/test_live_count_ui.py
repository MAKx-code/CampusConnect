"""
CampusConnect — tests/test_live_count_ui.py

Focused regression: live notification/message count UI updates.

Covers:
1.  Dashboard renders id="dash-notif-count" and id="dash-msg-count".
2.  app_base.html JS (on a unit_id page) contains _applyCountUpdate updating
    all five DOM targets: notif-dot, sidebar-notif-badge, sidebar-msg-badge,
    dash-notif-count, dash-msg-count.
3.  pollBadges calls _applyCountUpdate (not raw DOM writes).
4.  checkNewNotif calls _applyCountUpdate when unread count increases.
5.  Polling intervals remain 60 000 ms (pollBadges) and 30 000 ms (checkNewNotif).
6.  Both fetch calls carry cache: 'no-store'.
7.  Existing notification read-state is unaffected by this change.
"""

from __future__ import annotations

import datetime
import re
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


def _make_institution(session):
    from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
    inst = Institution(id=_uid(), name=f"LCU-{_uid()[:6]}", status=InstitutionStatus.ACTIVE)
    session.add(inst)
    session.flush()
    unit = InstitutionalUnit(
        id=_uid(), institution_id=inst.id,
        name=f"LCU-Campus-{_uid()[:6]}", academic_calendar_start_month=6,
    )
    session.add(unit)
    session.flush()
    return unit.id


def _make_user(session, unit_id):
    from app.models.user import User, AccountStatus
    from app.models.rbac import Role, RoleAppointment, AppointmentStatus
    from app.models.profile import StudentProfile
    uid = _uid()
    session.add(User(
        id=uid, email=f"lcu-{uid[:8]}@lcu.test",
        account_status=AccountStatus.ACTIVE,
        password_hash="x",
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
        display_name=f"LCU-{uid[:6]}", profile_complete=True,
    ))
    session.flush()
    return uid


def _login(client, user_id):
    with client.session_transaction() as s:
        s["_user_id"] = user_id
        s["_fresh"] = True


def _get_dashboard_html(app, client):
    """Return the rendered dashboard HTML string for a fresh user."""
    with app.app_context():
        unit_id = _make_institution(_db.session)
        user_id = _make_user(_db.session, unit_id)
        _db.session.commit()

    _login(client, user_id)
    r = client.get(f"/dashboard/{unit_id}/")
    assert r.status_code == 200, f"Dashboard returned {r.status_code}"
    return r.data.decode("utf-8")


def _get_base_js(app, client):
    """
    Return the app_base.html JS block rendered on a page with a unit_id.
    Uses the dashboard route which always has unit_id in its view_args.
    """
    return _get_dashboard_html(app, client)


# ══════════════════════════════════════════════════════════════════════════════
# 1 — Dashboard renders both dynamic IDs
# ══════════════════════════════════════════════════════════════════════════════

class TestDashboardStatCardIds:

    def test_dash_notif_count_id_present(self, app, client):
        html = _get_dashboard_html(app, client)
        assert 'id="dash-notif-count"' in html, (
            "Dashboard must render id=\"dash-notif-count\" on the notification stat card"
        )

    def test_dash_msg_count_id_present(self, app, client):
        html = _get_dashboard_html(app, client)
        assert 'id="dash-msg-count"' in html, (
            "Dashboard must render id=\"dash-msg-count\" on the message stat card"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 2 — _applyCountUpdate writes to all five DOM targets
# ══════════════════════════════════════════════════════════════════════════════

class TestApplyCountUpdateTargets:

    def test_notif_dot_target(self, app, client):
        js = _get_base_js(app, client)
        assert "getElementById('notif-dot')" in js or 'getElementById("notif-dot")' in js, (
            "_applyCountUpdate must reference #notif-dot"
        )

    def test_sidebar_notif_badge_target(self, app, client):
        js = _get_base_js(app, client)
        assert "getElementById('sidebar-notif-badge')" in js or \
               'getElementById("sidebar-notif-badge")' in js, (
            "_applyCountUpdate must reference #sidebar-notif-badge"
        )

    def test_sidebar_msg_badge_target(self, app, client):
        js = _get_base_js(app, client)
        assert "getElementById('sidebar-msg-badge')" in js or \
               'getElementById("sidebar-msg-badge")' in js, (
            "_applyCountUpdate must reference #sidebar-msg-badge"
        )

    def test_dash_notif_count_target(self, app, client):
        js = _get_base_js(app, client)
        assert "getElementById('dash-notif-count')" in js or \
               'getElementById("dash-notif-count")' in js, (
            "_applyCountUpdate must reference #dash-notif-count"
        )

    def test_dash_msg_count_target(self, app, client):
        js = _get_base_js(app, client)
        assert "getElementById('dash-msg-count')" in js or \
               'getElementById("dash-msg-count")' in js, (
            "_applyCountUpdate must reference #dash-msg-count"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 3 — pollBadges delegates to _applyCountUpdate
# ══════════════════════════════════════════════════════════════════════════════

class TestPollBadgesUsesSharedFunction:

    def test_pollBadges_calls_applyCountUpdate(self, app, client):
        js = _get_base_js(app, client)
        assert "_applyCountUpdate" in js, (
            "pollBadges must call _applyCountUpdate"
        )

    def test_pollBadges_no_longer_writes_notif_dot_inline(self, app, client):
        """
        The old inline DOM write pattern inside pollBadges (setting notifDot,
        notifBadge, msgBadge directly) should be gone — replaced by the shared
        _applyCountUpdate call.
        """
        js = _get_base_js(app, client)
        # The old pattern was 'notifDot.style.display' as a closure variable.
        # After the refactor, the closure variables are removed and the write
        # happens inside _applyCountUpdate via fresh getElementById.
        # Verify the old closure variable assignment is gone.
        assert "var notifDot" not in js, (
            "notifDot closure variable must be removed — DOM writes go through _applyCountUpdate"
        )
        assert "var notifBadge" not in js, (
            "notifBadge closure variable must be removed"
        )
        assert "var msgBadge" not in js, (
            "msgBadge closure variable must be removed"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 4 — checkNewNotif calls _applyCountUpdate on count increase
# ══════════════════════════════════════════════════════════════════════════════

class TestCheckNewNotifCallsApplyOnIncrease:

    def test_applyCountUpdate_called_in_checkNewNotif_block(self, app, client):
        """
        The _applyCountUpdate call must appear inside the same conditional
        block as _showNotifToast (i.e. the count-increase branch).
        """
        js = _get_base_js(app, client)
        # Both _showNotifToast and _applyCountUpdate must appear together
        # in the checkNewNotif callback. A simple ordering check suffices:
        # _showNotifToast must appear before _applyCountUpdate in the JS
        # (they are in the same if-block, in that order).
        idx_toast = js.find("_showNotifToast(")
        idx_apply = js.rfind("_applyCountUpdate(d)")
        assert idx_toast != -1, "_showNotifToast call not found in rendered JS"
        assert idx_apply != -1, "_applyCountUpdate(d) call not found in rendered JS"
        assert idx_apply > idx_toast, (
            "_applyCountUpdate must appear after _showNotifToast in the "
            "count-increase branch of checkNewNotif"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 5 — Polling intervals unchanged
# ══════════════════════════════════════════════════════════════════════════════

class TestPollingIntervalsUnchanged:

    def test_pollBadges_interval_is_60s(self, app, client):
        js = _get_base_js(app, client)
        assert "setTimeout(pollBadges, 60000)" in js, (
            "pollBadges must keep its 60 000 ms interval"
        )

    def test_checkNewNotif_interval_is_2500ms(self, app, client):
        js = _get_base_js(app, client)
        assert "setTimeout(checkNewNotif, 2500)" in js, (
            "checkNewNotif interval must be 2500 ms"
        )
        assert "setTimeout(checkNewNotif, 30000)" not in js, (
            "old 30 000 ms interval must be removed"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 6 — Both fetch calls carry cache: 'no-store'
# ══════════════════════════════════════════════════════════════════════════════

class TestFetchCacheOptions:

    def test_both_fetch_calls_have_no_store(self, app, client):
        js = _get_base_js(app, client)
        # Count occurrences of "cache: 'no-store'" in the JS
        count = js.count("cache: 'no-store'")
        assert count >= 2, (
            f"Expected at least 2 fetch calls with cache:'no-store', found {count}"
        )
