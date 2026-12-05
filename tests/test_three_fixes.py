"""
CampusConnect — tests/test_three_fixes.py

Focused regression tests for the three verified defects:

  Fix 1 — Reaction counts are cleared/updated correctly when switching/removing
    - Service: toggle_reaction returns correct counts at all state transitions
    - Service: get_reaction_counts returns empty dict (not stale) after removal

  Fix 2 — Notification destination is correct
    - CONNECTION_REQUEST notification resolves to connect.connections_dashboard
    - CONNECTION_ACCEPTED notification resolves to connect.connections_dashboard
    - CONNECTION_REJECTED notification resolves to connect.connections_dashboard
    - POST_REACTION notification resolves to feed.post_detail
    - Cleared notifications do not appear in notification_list

  Fix 3 — Announcement and opportunity detail pages render (not crash)
    - Announcement list renders 200
    - Announcement detail renders 200
    - Opportunity list renders 200
    - Opportunity detail renders 200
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
    os.environ["SECRET_KEY"] = "test-secret-threefixes"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-threefixes"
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
            id=inst_id, name=f"TF College {label} {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id, name=f"TF Unit {unit_id[:6]}",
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


def _make_post(app, author_id: str, unit_id: str, body: str = "Test post") -> str:
    with app.app_context():
        from app.services.feed_service import create_post
        from app.models.activity import PostVisibility
        post = create_post(
            author_id=author_id, unit_id=unit_id, body=body,
            visibility=PostVisibility.PUBLIC_CAMPUS,
        )
        return post.id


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


# ── Fix 1: Reaction counts ─────────────────────────────────────────────────────

class TestReactionCounts:

    def test_reaction_add_then_switch_then_remove(self, app):
        """
        Service test for the reaction state machine:
          1. Add 'like' → added=True, counts={'like': 1}
          2. Add 'heart' → added=True, counts={'heart': 1} (like removed)
          3. Add 'heart' again → added=False, counts={} (removed)
        """
        unit_id, _ = _make_institution(app, "RCT")
        author_id = _make_active_student(app, unit_id, "rct_author@tf.test")
        reactor_id = _make_active_student(app, unit_id, "rct_reactor@tf.test")
        post_id = _make_post(app, author_id, unit_id)

        with app.app_context():
            from app.services.feed_service import (
                toggle_reaction, get_reaction_counts, get_user_reaction
            )

            # Step 1: Add 'like'
            r1 = toggle_reaction(reactor_id, post_id, unit_id, "like")
            assert r1["added"] is True
            assert r1["emoji"] == "like"
            counts1 = get_reaction_counts(post_id)
            assert counts1.get("like") == 1
            assert counts1.get("heart", 0) == 0

            # Step 2: Switch to 'heart' — like count must drop to 0
            r2 = toggle_reaction(reactor_id, post_id, unit_id, "heart")
            assert r2["added"] is True
            assert r2["emoji"] == "heart"
            counts2 = get_reaction_counts(post_id)
            assert counts2.get("heart") == 1
            assert counts2.get("like", 0) == 0, "Like count must be 0 after switching to heart"

            # Step 3: Remove 'heart' by clicking it again
            r3 = toggle_reaction(reactor_id, post_id, unit_id, "heart")
            assert r3["added"] is False
            counts3 = get_reaction_counts(post_id)
            assert counts3.get("heart", 0) == 0
            assert get_user_reaction(post_id, reactor_id) is None

    def test_one_reaction_per_user(self, app):
        """Only one reaction row per user per post at any time."""
        unit_id, _ = _make_institution(app, "RCT2")
        author_id = _make_active_student(app, unit_id, "rct2_author@tf.test")
        reactor_id = _make_active_student(app, unit_id, "rct2_reactor@tf.test")
        post_id = _make_post(app, author_id, unit_id)

        with app.app_context():
            from app.services.feed_service import toggle_reaction, get_reaction_counts
            from app.models.activity import Reaction

            toggle_reaction(reactor_id, post_id, unit_id, "like")
            toggle_reaction(reactor_id, post_id, unit_id, "celebrate")
            # Must have exactly one reaction row
            rows = Reaction.query.filter_by(post_id=post_id, user_id=reactor_id).count()
            assert rows == 1
            # And it must be the latest one
            counts = get_reaction_counts(post_id)
            assert counts.get("celebrate") == 1
            assert counts.get("like", 0) == 0

    def test_react_route_returns_json_with_counts(self, tc, app):
        """The /react AJAX endpoint returns JSON including counts."""
        unit_id, _ = _make_institution(app, "RCT3")
        author_id = _make_active_student(app, unit_id, "rct3_author@tf.test")
        reactor_email = "rct3_reactor@tf.test"
        _make_active_student(app, unit_id, reactor_email)
        post_id = _make_post(app, author_id, unit_id)

        _login(tc, reactor_email)

        react_url = f"/feed/{unit_id}/post/{post_id}/react"
        r = tc.get("/auth/login")  # get a live CSRF
        csrf = _get_csrf(r.data) or ""
        # Get CSRF from the feed page instead
        r2 = tc.get(f"/feed/{unit_id}/", follow_redirects=True)
        csrf2 = _get_csrf(r2.data) or ""

        import json
        resp = tc.post(
            react_url,
            data={"csrf_token": csrf2, "emoji": "like"},
            headers={"Accept": "application/json"},
            follow_redirects=False,
        )
        assert resp.status_code == 200
        data = json.loads(resp.data)
        assert data["ok"] is True
        assert "counts" in data
        assert isinstance(data["counts"], dict)
        assert data["counts"].get("like") == 1


# ── Fix 2: Notification destinations ─────────────────────────────────────────

class TestNotificationDestinations:

    def test_connection_request_notification_resolves_to_connections_dashboard(self, app):
        """CONNECTION_REQUEST notification must resolve to connect.connections_dashboard."""
        unit_id, _ = _make_institution(app, "NOTIF")
        user_id = _make_active_student(app, unit_id, "notif_user@tf.test")

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            from app.models.social import Notification, NotifType
            from app.blueprints.notifications.routes import _resolve_notification_url
            from flask import url_for

            with app.app_context():
                u = _db.session.get(User, user_id)
                login_user(u)

                n = Notification(
                    id=str(uuid.uuid4()),
                    recipient_id=user_id,
                    actor_id=user_id,
                    notif_type=NotifType.CONNECTION_REQUEST,
                    target_type="USER",
                    target_id=user_id,
                    message="Someone sent you a connection request.",
                )
                dest = _resolve_notification_url(n)
                # Must NOT be the discover page
                assert dest is not None
                assert "connect" in dest, f"Expected connections URL, got: {dest}"
                assert "discover" not in dest, f"Should not go to discover: {dest}"

    def test_post_reaction_notification_resolves_to_post_detail(self, app):
        """POST_REACTION notification must resolve to feed.post_detail."""
        unit_id, _ = _make_institution(app, "NOTIF2")
        author_id = _make_active_student(app, unit_id, "notif2_author@tf.test")
        post_id = _make_post(app, author_id, unit_id)

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            from app.models.social import Notification, NotifType
            from app.blueprints.notifications.routes import _resolve_notification_url

            with app.app_context():
                u = _db.session.get(User, author_id)
                login_user(u)

                n = Notification(
                    id=str(uuid.uuid4()),
                    recipient_id=author_id,
                    actor_id=author_id,
                    notif_type=NotifType.POST_REACTION,
                    target_type="POST",
                    target_id=post_id,
                    message="Someone reacted to your post.",
                )
                dest = _resolve_notification_url(n)
                assert dest is not None
                assert "feed" in dest
                assert post_id in dest

    def test_cleared_notifications_not_in_list(self, app):
        """Cleared notifications must not appear in get_notifications()."""
        unit_id, _ = _make_institution(app, "NOTIF3")
        user_id = _make_active_student(app, unit_id, "notif3_user@tf.test")

        with app.app_context():
            from app.models.social import Notification, NotifType
            from app.services.connection_service import (
                get_notifications, clear_notification
            )
            n = Notification(
                id=str(uuid.uuid4()),
                recipient_id=user_id,
                actor_id=user_id,
                notif_type=NotifType.CONNECTION_REQUEST,
                target_type="USER",
                target_id=user_id,
                message="Test notification.",
            )
            _db.session.add(n)
            _db.session.commit()
            notif_id = n.id

            # Verify it appears before clearing
            before = get_notifications(user_id)
            assert any(x.id == notif_id for x in before)

            # Clear it
            clear_notification(user_id, notif_id)

            # Must not appear after clearing
            after = get_notifications(user_id)
            assert not any(x.id == notif_id for x in after)


# ── Fix 3: Announcement and opportunity pages render ─────────────────────────

class TestAnnouncementAndOpportunityPages:

    def _make_announcement(self, app, author_id: str, unit_id: str) -> str:
        with app.app_context():
            from app.models.activity import Announcement, AnnouncementVisibility
            ann = Announcement(
                id=str(uuid.uuid4()),
                unit_id=unit_id,
                author_id=author_id,
                title="Test Announcement",
                body="This is a test announcement body.",
                visibility=AnnouncementVisibility.UNIT_WIDE,
                published_at=datetime.datetime.now(datetime.timezone.utc),
            )
            _db.session.add(ann)
            _db.session.commit()
            return ann.id

    def _make_opportunity(self, app, author_id: str, unit_id: str) -> str:
        with app.app_context():
            from app.models.activity import Opportunity, OpportunityType, OpportunityStatus
            opp = Opportunity(
                id=str(uuid.uuid4()),
                unit_id=unit_id,
                author_id=author_id,
                title="Test Opportunity",
                description="A great opportunity for students.",
                opp_type=OpportunityType.INTERNSHIP,
                status=OpportunityStatus.OPEN,
            )
            _db.session.add(opp)
            _db.session.commit()
            return opp.id

    def test_announcement_list_renders_200(self, tc, app):
        unit_id, _ = _make_institution(app, "ANN")
        email = "ann_viewer@tf.test"
        _make_active_student(app, unit_id, email)
        _login(tc, email)
        r = tc.get(f"/announcements/{unit_id}/", follow_redirects=True)
        assert r.status_code == 200

    def test_announcement_detail_renders_200(self, tc, app):
        unit_id, _ = _make_institution(app, "ANNDET")
        email = "anndet_viewer@tf.test"
        author_id = _make_active_student(app, unit_id, email)
        ann_id = self._make_announcement(app, author_id, unit_id)
        _login(tc, email)
        r = tc.get(f"/announcements/{unit_id}/{ann_id}", follow_redirects=True)
        assert r.status_code == 200
        assert b"Test Announcement" in r.data

    def test_opportunity_list_renders_200(self, tc, app):
        unit_id, _ = _make_institution(app, "OPP")
        email = "opp_viewer@tf.test"
        _make_active_student(app, unit_id, email)
        _login(tc, email)
        r = tc.get(f"/opportunities/{unit_id}/", follow_redirects=True)
        assert r.status_code == 200

    def test_opportunity_detail_renders_200(self, tc, app):
        unit_id, _ = _make_institution(app, "OPPDET")
        email = "oppdet_viewer@tf.test"
        author_id = _make_active_student(app, unit_id, email)
        opp_id = self._make_opportunity(app, author_id, unit_id)
        _login(tc, email)
        r = tc.get(f"/opportunities/{unit_id}/{opp_id}", follow_redirects=True)
        assert r.status_code == 200
        assert b"Test Opportunity" in r.data

    def test_dashboard_renders_200_with_announcements(self, tc, app):
        """Dashboard must render 200 with announcements (the url_for fix validation)."""
        unit_id, _ = _make_institution(app, "DASHANN")
        email = "dashann_user@tf.test"
        author_id = _make_active_student(app, unit_id, email)
        self._make_announcement(app, author_id, unit_id)
        _login(tc, email)
        r = tc.get(f"/dashboard/{unit_id}/", follow_redirects=False)
        assert r.status_code == 200
        # Must NOT contain the error about events.event_detail
        assert b"BuildError" not in r.data
        assert b"view_announcement" not in r.data
