"""
CampusConnect — tests/test_notification_live_update_n2.py

Focused regression tests for N2: live notification list updates via
GET /notifications/since?after_id=<uuid>&filter=<filter>.

Tests
─────
T1  — /notifications/since without after_id returns empty list [].
T2  — /notifications/since with unknown after_id returns empty list [].
T3  — /notifications/since with another user's after_id returns empty list
      (ownership check).
T4  — /notifications/since returns notifications newer than the reference row.
T5  — /notifications/since does not return the reference row itself.
T6  — /notifications/since excludes cleared notifications.
T7  — /notifications/since with filter=unread excludes read notifications.
T8  — /notifications/since with filter=activity excludes NEW_MESSAGE type.
T9  — /notifications/since response includes required JSON fields:
      id, message, is_read, created_at_iso, url, read_url, clear_url.
T10 — /notifications/since returns Cache-Control: no-store.
T11 — /notifications/since requires authentication (redirects if not logged in).
T12 — /notifications/ HTML contains data-since-url attribute.
T13 — /notifications/ HTML contains data-latest-id attribute pointing to the
      most recent notification's ID.
T14 — /notifications/ HTML contains the notifications_since polling script.
T15 — /notifications/ HTML contains id="notif-list".
"""

from __future__ import annotations

import datetime
import json
import time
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
    inst = Institution(id=_uid(), name=f"N2-{_uid()[:6]}", status=InstitutionStatus.ACTIVE)
    session.add(inst)
    session.flush()
    unit = InstitutionalUnit(
        id=_uid(), institution_id=inst.id,
        name=f"N2-Campus-{_uid()[:6]}", academic_calendar_start_month=6,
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
        id=uid, email=f"n2-{uid[:8]}@n2.test",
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
        display_name=f"N2-{uid[:6]}", profile_complete=True,
    ))
    session.flush()
    return uid


def _make_notif(session, recipient_id, notif_type=None, is_read=False, is_cleared=False,
                created_at=None):
    from app.models.social import Notification, NotifType
    nid = _uid()
    kwargs = dict(
        id=nid,
        recipient_id=recipient_id,
        actor_id=recipient_id,
        notif_type=notif_type or NotifType.CONNECTION_ACCEPTED,
        target_id=recipient_id,
        target_type="USER",
        message=f"Test notification {nid[:8]}",
        is_read=is_read,
        is_cleared=is_cleared,
    )
    if created_at is not None:
        kwargs["created_at"] = created_at
    n = Notification(**kwargs)
    session.add(n)
    session.flush()
    return nid


def _login(client, user_id):
    with client.session_transaction() as s:
        s["_user_id"] = user_id
        s["_fresh"] = True


def _ts(offset_seconds=0):
    """Return a timezone-aware UTC datetime offset by seconds from now."""
    return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=offset_seconds)


# ── Tests: /notifications/since endpoint ──────────────────────────────────────

class TestNotificationsSinceEndpoint:

    def test_t1_no_after_id_returns_empty(self, app, client):
        """T1 — Request without after_id returns []."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            _db.session.commit()
        _login(client, user)
        r = client.get("/notifications/since")
        assert r.status_code == 200
        assert json.loads(r.data) == []

    def test_t2_unknown_after_id_returns_empty(self, app, client):
        """T2 — Unknown after_id returns []."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            _db.session.commit()
        _login(client, user)
        r = client.get(f"/notifications/since?after_id={_uid()}")
        assert r.status_code == 200
        assert json.loads(r.data) == []

    def test_t3_other_users_notification_returns_empty(self, app, client):
        """T3 — after_id belonging to another user returns [] (ownership check)."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user_a = _make_student(_db.session, uid)
            user_b = _make_student(_db.session, uid)
            # Create a notification for user_a
            ref_id = _make_notif(_db.session, user_a, created_at=_ts(-10))
            _db.session.commit()
        # Log in as user_b and try to use user_a's notification as anchor
        _login(client, user_b)
        r = client.get(f"/notifications/since?after_id={ref_id}")
        assert r.status_code == 200
        assert json.loads(r.data) == [], "Should not access another user's notifications"

    def test_t4_returns_newer_notifications(self, app, client):
        """T4 — Returns notifications with created_at > reference notification."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            # Reference notification (older)
            ref_id = _make_notif(_db.session, user, created_at=_ts(-60))
            # Newer notification
            new_id = _make_notif(_db.session, user, created_at=_ts(-5))
            _db.session.commit()
        _login(client, user)
        r = client.get(f"/notifications/since?after_id={ref_id}")
        assert r.status_code == 200
        data = json.loads(r.data)
        ids = [d["id"] for d in data]
        assert new_id in ids, "Newer notification must appear in since response"

    def test_t5_does_not_return_reference_itself(self, app, client):
        """T5 — The reference notification is not included in results."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            ref_id = _make_notif(_db.session, user, created_at=_ts(-30))
            _make_notif(_db.session, user, created_at=_ts(-5))
            _db.session.commit()
        _login(client, user)
        r = client.get(f"/notifications/since?after_id={ref_id}")
        data = json.loads(r.data)
        ids = [d["id"] for d in data]
        assert ref_id not in ids, "Reference notification must not appear in results"

    def test_t6_excludes_cleared_notifications(self, app, client):
        """T6 — Cleared notifications are excluded from /since results."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            ref_id = _make_notif(_db.session, user, created_at=_ts(-60))
            cleared_id = _make_notif(
                _db.session, user, created_at=_ts(-5), is_cleared=True
            )
            visible_id = _make_notif(_db.session, user, created_at=_ts(-3))
            _db.session.commit()
        _login(client, user)
        r = client.get(f"/notifications/since?after_id={ref_id}")
        data = json.loads(r.data)
        ids = [d["id"] for d in data]
        assert cleared_id not in ids, "Cleared notification must not appear"
        assert visible_id in ids, "Non-cleared notification must appear"

    def test_t7_filter_unread_excludes_read_notifications(self, app, client):
        """T7 — filter=unread excludes already-read notifications."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            ref_id = _make_notif(_db.session, user, created_at=_ts(-60))
            read_id    = _make_notif(_db.session, user, created_at=_ts(-5), is_read=True)
            unread_id  = _make_notif(_db.session, user, created_at=_ts(-4), is_read=False)
            _db.session.commit()
        _login(client, user)
        r = client.get(f"/notifications/since?after_id={ref_id}&filter=unread")
        data = json.loads(r.data)
        ids = [d["id"] for d in data]
        assert read_id not in ids, "Read notification must not appear with filter=unread"
        assert unread_id in ids, "Unread notification must appear with filter=unread"

    def test_t8_filter_activity_excludes_new_message(self, app, client):
        """T8 — filter=activity excludes NEW_MESSAGE type notifications."""
        with app.app_context():
            from app.models.social import NotifType
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            ref_id = _make_notif(_db.session, user, created_at=_ts(-60))
            msg_id = _make_notif(
                _db.session, user, created_at=_ts(-5),
                notif_type=NotifType.NEW_MESSAGE,
            )
            conn_id = _make_notif(
                _db.session, user, created_at=_ts(-4),
                notif_type=NotifType.CONNECTION_ACCEPTED,
            )
            _db.session.commit()
        _login(client, user)
        r = client.get(f"/notifications/since?after_id={ref_id}&filter=activity")
        data = json.loads(r.data)
        ids = [d["id"] for d in data]
        assert msg_id not in ids, "NEW_MESSAGE must not appear with filter=activity"
        assert conn_id in ids, "Non-message notification must appear with filter=activity"

    def test_t9_response_has_required_fields(self, app, client):
        """T9 — Each response item contains required fields."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            ref_id = _make_notif(_db.session, user, created_at=_ts(-60))
            _make_notif(_db.session, user, created_at=_ts(-5))
            _db.session.commit()
        _login(client, user)
        r = client.get(f"/notifications/since?after_id={ref_id}")
        data = json.loads(r.data)
        assert data, "Expected at least one item"
        item = data[0]
        for field in ("id", "message", "is_read", "created_at_iso", "url", "read_url", "clear_url"):
            assert field in item, f"Required field '{field}' missing from response item"

    def test_t10_cache_control_no_store(self, app, client):
        """T10 — /notifications/since sets Cache-Control: no-store."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            _db.session.commit()
        _login(client, user)
        r = client.get("/notifications/since")
        assert "no-store" in r.headers.get("Cache-Control", ""), (
            "/notifications/since must set Cache-Control: no-store"
        )

    def test_t11_unauthenticated_redirected(self, app):
        """T11 — Unauthenticated request is redirected (not 200)."""
        with app.test_client() as anon:
            r = anon.get("/notifications/since?after_id=test")
            assert r.status_code in (302, 401), (
                f"Expected 302 or 401, got {r.status_code}"
            )


# ── Tests: /notifications/ template structure ──────────────────────────────────

class TestNotificationsListTemplate:

    def _make_user_with_notif(self, app):
        """Create a user with one notification. Returns (user_id, notif_id)."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            nid = _make_notif(_db.session, user)
            _db.session.commit()
            return user, nid

    def test_t12_data_since_url_attribute(self, app, client):
        """T12 — /notifications/ HTML contains data-since-url attribute."""
        user, _ = self._make_user_with_notif(app)
        _login(client, user)
        r = client.get("/notifications/")
        assert r.status_code == 200
        assert b"data-since-url" in r.data, (
            "/notifications/ must render data-since-url for the polling script"
        )
        assert b"/notifications/since" in r.data, (
            "data-since-url must point to /notifications/since"
        )

    def test_t13_data_latest_id_attribute(self, app, client):
        """T13 — /notifications/ renders data-latest-id containing the most recent notification ID."""
        user, nid = self._make_user_with_notif(app)
        _login(client, user)
        r = client.get("/notifications/")
        assert r.status_code == 200
        html = r.data.decode("utf-8")
        assert "data-latest-id" in html, (
            "/notifications/ must render data-latest-id"
        )
        assert nid in html, (
            "data-latest-id must contain the most recent notification's ID"
        )

    def test_t14_since_polling_script_present(self, app, client):
        """T14 — /notifications/ HTML contains the notifications_since polling script."""
        user, _ = self._make_user_with_notif(app)
        _login(client, user)
        r = client.get("/notifications/")
        assert r.status_code == 200
        html = r.data.decode("utf-8")
        assert "notifications/since" in html, (
            "The polling script must reference /notifications/since"
        )
        assert "setInterval" in html, (
            "The polling script must use setInterval"
        )

    def test_t15_notif_list_id_present(self, app, client):
        """T15 — /notifications/ HTML contains id='notif-list'."""
        user, _ = self._make_user_with_notif(app)
        _login(client, user)
        r = client.get("/notifications/")
        assert r.status_code == 200
        assert b'id="notif-list"' in r.data, (
            "/notifications/ must render id=\"notif-list\" for the polling script"
        )
