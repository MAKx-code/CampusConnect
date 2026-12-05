"""
CampusConnect — tests/test_notification_ui_behaviour.py

Focused tests for two notification fixes:
  1. Navigation sidebar is fully visible on routes without unit_id in the URL
     (nav_unit_id context processor).
  2. mark_read POST correctly marks a notification as read (server-side state).
  3. Notification list page renders the data attributes and CSS classes required
     by the read-on-click JS interceptor.

Tests:
  T1  — GET /notifications/ with an authenticated user who has an active
         appointment renders Connect/Campus sidebar nav links.
  T2  — GET /notifications/ for a user with no appointments does not crash
         and renders the page correctly (graceful None fallback).
  T3  — POST /notifications/<id>/read marks the notification as is_read=True.
  T4  — POST /notifications/<id>/read by a different user is a no-op
         (ownership check — other user's notification is unaffected).
  T5  — Unread notification card renders data-notif-id attribute.
  T6  — Unread notification card renders data-is-read="0".
  T7  — Read notification card renders data-is-read="1".
  T8  — Unread notification with a destination URL renders a CSRF token input
         inside the card (required by the JS interceptor).
  T9  — Notification message link has class "notif-link".
  T10 — View button has class "notif-view-btn".
"""

from __future__ import annotations

import os
import uuid
import datetime
import re

import pytest

from app.extensions import db as _db


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    os.environ["SECRET_KEY"] = "test-secret-notifui"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-notifui"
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


def _make_institution(app, label: str = "") -> tuple[str, str]:
    """Return (unit_id, inst_id)."""
    with app.app_context():
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(
            id=inst_id,
            name=f"NUI College {label} {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id,
            institution_id=inst_id,
            name=f"NUI Unit {unit_id[:6]}",
        ))
        _db.session.commit()
        return unit_id, inst_id


def _make_active_student(app, unit_id: str, email: str,
                          display_name: str = "Test Student") -> str:
    _ensure_roles(app)
    with app.app_context():
        _db.session.close()
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.models.profile import StudentProfile
        from app.services.auth_service import _hash_password
        now = datetime.datetime.now(datetime.timezone.utc)
        uid = str(uuid.uuid4())
        _db.session.add(User(
            id=uid, email=email,
            account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!"),
        ))
        _db.session.flush()
        role = _db.session.query(Role).filter_by(name="STUDENT").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()), user_id=uid, role_id=role.id,
            unit_id=unit_id, status=AppointmentStatus.ACTIVE,
            appointed_by=uid,
            effective_from=now,
        ))
        _db.session.add(StudentProfile(
            user_id=uid, unit_id=unit_id,
            display_name=display_name,
            profile_complete=True,
        ))
        _db.session.commit()
        return uid


def _make_active_user_no_appointment(app, email: str) -> str:
    """ACTIVE User with NO unit appointment."""
    _ensure_roles(app)
    with app.app_context():
        _db.session.close()
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        uid = str(uuid.uuid4())
        _db.session.add(User(
            id=uid, email=email,
            account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!"),
        ))
        _db.session.commit()
        return uid


def _make_unread_notification(app, recipient_id: str, with_dest: bool = True) -> str:
    """Create an unread Notification for recipient_id. Returns notif_id."""
    with app.app_context():
        from app.models.social import Notification, NotifType
        # Use CONNECTION_REQUEST (no target_id needed for a simple unread test)
        # Use POST_COMMENT with a fake post_id if we need a destination URL.
        # For simplicity use CONNECTION_REQUEST which resolves to connections_dashboard.
        notif_type = NotifType.CONNECTION_REQUEST
        nid = str(uuid.uuid4())
        _db.session.add(Notification(
            id=nid,
            recipient_id=recipient_id,
            actor_id=recipient_id,
            notif_type=notif_type,
            target_id=recipient_id if with_dest else None,
            target_type="USER",
            message="Someone sent you a connection request.",
            is_read=False,
        ))
        _db.session.commit()
        return nid


def _make_read_notification(app, recipient_id: str) -> str:
    """Create an already-read Notification. Returns notif_id."""
    with app.app_context():
        from app.models.social import Notification, NotifType
        nid = str(uuid.uuid4())
        _db.session.add(Notification(
            id=nid,
            recipient_id=recipient_id,
            actor_id=recipient_id,
            notif_type=NotifType.CONNECTION_ACCEPTED,
            target_id=recipient_id,
            target_type="USER",
            message="Your connection request was accepted.",
            is_read=True,
        ))
        _db.session.commit()
        return nid


def _login(tc, email: str):
    tc.delete_cookie("session")
    r = tc.get("/auth/login")
    m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', r.data)
    if not m:
        m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', r.data)
    csrf = m.group(1).decode() if m else ""
    tc.post("/auth/login", data={
        "email": email, "password": "TestPassword1!", "csrf_token": csrf,
    }, follow_redirects=True)


# ── Tests — Navigation sidebar ────────────────────────────────────────────────

class TestNavUnitIdContextProcessor:

    def test_t1_notifications_page_renders_connect_campus_nav(self, app, tc):
        """
        T1 — GET /notifications/ for a user with an active appointment renders
        the Connect and Campus sidebar sections (Connections, Messages, Discover,
        Announcements, Events, Opportunities, Teams, Mentorship links).
        These require a valid unit_id which now comes from nav_unit_id.
        """
        unit_id, _ = _make_institution(app, "T1N")
        _make_active_student(app, unit_id, "nui_t1@notifui.test", "T1 Nav User")

        _login(tc, "nui_t1@notifui.test")
        r = tc.get("/notifications/")

        assert r.status_code == 200, f"Expected 200, got {r.status_code}"
        # Connect section links — these only appear when _unit_id is truthy
        assert b"Connections" in r.data, "Connect/Connections nav link must appear"
        assert b"Messages" in r.data, "Connect/Messages nav link must appear"
        assert b"Discover" in r.data, "Connect/Discover nav link must appear"
        # Campus section links
        assert b"Announcements" in r.data, "Campus/Announcements nav link must appear"
        assert b"Events" in r.data, "Campus/Events nav link must appear"
        assert b"Opportunities" in r.data, "Campus/Opportunities nav link must appear"
        assert b"Teams" in r.data, "Campus/Teams nav link must appear"

    def test_t2_notifications_page_no_appointment_no_crash(self, app, tc):
        """
        T2 — GET /notifications/ for a user with NO active appointment must not
        crash (graceful None fallback for nav_unit_id). The page renders 200.
        The Connect/Campus sections are absent since there is no valid unit_id.
        """
        _make_active_user_no_appointment(app, "nui_t2@notifui.test")

        _login(tc, "nui_t2@notifui.test")
        r = tc.get("/notifications/")

        # Must not crash
        assert r.status_code == 200, f"Expected 200, got {r.status_code}"
        # Must not contain broken URLs with literal 'None'
        assert b"/None/" not in r.data, "Response must not contain broken /None/ URLs"


# ── Tests — mark_read server-side state ───────────────────────────────────────

class TestMarkReadEndpoint:

    def test_t3_mark_read_sets_is_read_true(self, app, tc):
        """
        T3 — POST /notifications/<id>/read marks the notification as is_read=True.
        """
        unit_id, _ = _make_institution(app, "T3N")
        uid = _make_active_student(app, unit_id, "nui_t3@notifui.test", "T3 User")
        notif_id = _make_unread_notification(app, uid)

        # Confirm it starts unread
        with app.app_context():
            from app.models.social import Notification
            n = _db.session.get(Notification, notif_id)
            assert n is not None and n.is_read is False, "Notification must start unread"

        _login(tc, "nui_t3@notifui.test")
        # Get a CSRF token from the notifications page
        page = tc.get("/notifications/")
        m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', page.data)
        if not m:
            m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', page.data)
        csrf = m.group(1).decode() if m else ""

        r = tc.post(
            f"/notifications/{notif_id}/read",
            data={"csrf_token": csrf},
            follow_redirects=True,
        )
        assert r.status_code == 200, f"Expected 200 after redirect, got {r.status_code}"

        # Verify the state changed
        with app.app_context():
            from app.models.social import Notification
            n = _db.session.get(Notification, notif_id)
            assert n.is_read is True, "Notification must be is_read=True after mark_read POST"

    def test_t4_mark_read_other_user_is_noop(self, app, tc):
        """
        T4 — POST /notifications/<id>/read by a different user does not mark
        the notification as read (ownership check in mark_notification_read).
        """
        unit_id, _ = _make_institution(app, "T4N")
        owner_id = _make_active_student(app, unit_id, "nui_t4o@notifui.test", "T4 Owner")
        other_id = _make_active_student(app, unit_id, "nui_t4x@notifui.test", "T4 Other")
        notif_id = _make_unread_notification(app, owner_id)

        # Login as the OTHER user, not the owner
        _login(tc, "nui_t4x@notifui.test")
        page = tc.get("/notifications/")
        m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', page.data)
        if not m:
            m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', page.data)
        csrf = m.group(1).decode() if m else ""

        tc.post(
            f"/notifications/{notif_id}/read",
            data={"csrf_token": csrf},
            follow_redirects=True,
        )

        # Owner's notification must still be unread
        with app.app_context():
            from app.models.social import Notification
            n = _db.session.get(Notification, notif_id)
            assert n.is_read is False, (
                "Another user's mark_read POST must not change the owner's notification"
            )


# ── Tests — template data attributes and CSS classes ─────────────────────────

class TestNotificationTemplateAttributes:
    """
    Tests that the notification list HTML renders the data attributes and CSS
    classes required by the read-on-click JS interceptor.
    """

    def _get_notif_page(self, tc, app, uid, unit_id):
        """Login and fetch the notification list page."""
        # Find email for uid
        with app.app_context():
            from app.models.user import User
            u = _db.session.get(User, uid)
            email = u.email
        _login(tc, email)
        return tc.get("/notifications/")

    def test_t5_unread_card_has_data_notif_id(self, app, tc):
        """T5 — Unread notification card has data-notif-id attribute."""
        unit_id, _ = _make_institution(app, "T5N")
        uid = _make_active_student(app, unit_id, "nui_t5@notifui.test", "T5 User")
        notif_id = _make_unread_notification(app, uid)

        r = self._get_notif_page(tc, app, uid, unit_id)
        assert r.status_code == 200
        assert notif_id.encode() in r.data, (
            f"Notification card must have data-notif-id containing the notification UUID {notif_id}"
        )
        assert b'data-notif-id="' in r.data, "HTML must contain data-notif-id attribute"

    def test_t6_unread_card_has_data_is_read_zero(self, app, tc):
        """T6 — Unread notification card has data-is-read='0'."""
        unit_id, _ = _make_institution(app, "T6N")
        uid = _make_active_student(app, unit_id, "nui_t6@notifui.test", "T6 User")
        notif_id = _make_unread_notification(app, uid)

        r = self._get_notif_page(tc, app, uid, unit_id)
        assert r.status_code == 200
        # The card for this notification should have data-is-read="0"
        assert b'data-is-read="0"' in r.data, (
            "Unread notification card must have data-is-read=\"0\""
        )

    def test_t7_read_card_has_data_is_read_one(self, app, tc):
        """T7 — Read notification card has data-is-read='1'."""
        unit_id, _ = _make_institution(app, "T7N")
        uid = _make_active_student(app, unit_id, "nui_t7@notifui.test", "T7 User")
        _make_read_notification(app, uid)

        r = self._get_notif_page(tc, app, uid, unit_id)
        assert r.status_code == 200
        assert b'data-is-read="1"' in r.data, (
            "Read notification card must have data-is-read=\"1\""
        )

    def test_t8_unread_card_with_dest_has_csrf_token(self, app, tc):
        """
        T8 — Unread notification card (with a navigable destination URL) has a
        csrf_token hidden input inside the card, required by the JS interceptor.
        """
        unit_id, _ = _make_institution(app, "T8N")
        uid = _make_active_student(app, unit_id, "nui_t8@notifui.test", "T8 User")
        notif_id = _make_unread_notification(app, uid, with_dest=True)

        r = self._get_notif_page(tc, app, uid, unit_id)
        assert r.status_code == 200

        # The mark-read form with the CSRF token must exist within the page
        assert b'name="csrf_token"' in r.data, (
            "Page must contain a csrf_token hidden input inside the notification card"
        )
        # Specifically the mark-read-form class
        assert b'class="mark-read-form"' in r.data, (
            "mark-read-form must exist for unread notification with destination"
        )

    def test_t9_notif_message_link_has_notif_link_class(self, app, tc):
        """T9 — The notification message <a> link has class 'notif-link'."""
        unit_id, _ = _make_institution(app, "T9N")
        uid = _make_active_student(app, unit_id, "nui_t9@notifui.test", "T9 User")
        _make_unread_notification(app, uid, with_dest=True)

        r = self._get_notif_page(tc, app, uid, unit_id)
        assert r.status_code == 200
        assert b'class="notif-link"' in r.data, (
            "Notification message link must have class 'notif-link' for JS interceptor"
        )

    def test_t10_view_button_has_notif_view_btn_class(self, app, tc):
        """T10 — The View button <a> has class 'notif-view-btn'."""
        unit_id, _ = _make_institution(app, "T10N")
        uid = _make_active_student(app, unit_id, "nui_t10@notifui.test", "T10 User")
        _make_unread_notification(app, uid, with_dest=True)

        r = self._get_notif_page(tc, app, uid, unit_id)
        assert r.status_code == 200
        assert b"notif-view-btn" in r.data, (
            "View button must have class 'notif-view-btn' for JS interceptor"
        )
