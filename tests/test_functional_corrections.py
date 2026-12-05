"""
CampusConnect — tests/test_functional_corrections.py

Focused regression tests for three functional corrections:

  Task 1 — Notification destinations for all supported NotifType values
    - NEW_ANNOUNCEMENT → announcements.detail
    - NEW_EVENT        → events.detail
    - NEW_OPPORTUNITY  → opportunities.detail
    - MENTORSHIP_*     → mentorship.dashboard
    - Deleted target   → graceful fallback (None or list page, not an error)

  Task 2 — Bookmark AJAX: no raw JSON shown to browser
    - POST without X-Requested-With header → redirect (not JSON)
    - POST with X-Requested-With: XMLHttpRequest → JSON response
    - JSON response includes ok and bookmarked keys

  Task 3 — Card clickability (template-level, verified via route 200 responses)
    - Announcement detail page renders 200
    - Event detail page renders 200
    - Opportunity detail page renders 200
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
    os.environ["SECRET_KEY"] = "test-secret-funcorr"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-funcorr"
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
            id=inst_id, name=f"FC College {label} {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id, name=f"FC Unit {unit_id[:6]}",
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


def _make_post(app, author_id: str, unit_id: str) -> str:
    with app.app_context():
        from app.services.feed_service import create_post
        from app.models.activity import PostVisibility
        post = create_post(author_id=author_id, unit_id=unit_id,
                           body="Functional corrections test post",
                           visibility=PostVisibility.PUBLIC_CAMPUS)
        return post.id


def _make_announcement(app, author_id: str, unit_id: str) -> str:
    with app.app_context():
        from app.models.activity import Announcement, AnnouncementVisibility
        ann = Announcement(
            id=str(uuid.uuid4()), unit_id=unit_id, author_id=author_id,
            title="FC Test Announcement", body="Body.",
            visibility=AnnouncementVisibility.UNIT_WIDE,
            published_at=datetime.datetime.now(datetime.timezone.utc),
        )
        _db.session.add(ann)
        _db.session.commit()
        return ann.id


def _make_event(app, organiser_id: str, unit_id: str) -> str:
    with app.app_context():
        from app.models.activity import Event, EventStatus, RegistrationMode
        now = datetime.datetime.now(datetime.timezone.utc)
        ev = Event(
            id=str(uuid.uuid4()), unit_id=unit_id, organiser_id=organiser_id,
            title="FC Test Event", event_date=now + datetime.timedelta(days=5),
            status=EventStatus.PUBLISHED,
            registration_mode=RegistrationMode.DIRECT,
        )
        _db.session.add(ev)
        _db.session.commit()
        return ev.id


def _make_opportunity(app, author_id: str, unit_id: str) -> str:
    with app.app_context():
        from app.models.activity import Opportunity, OpportunityType, OpportunityStatus
        opp = Opportunity(
            id=str(uuid.uuid4()), unit_id=unit_id, author_id=author_id,
            title="FC Test Opportunity", description="Desc.",
            opp_type=OpportunityType.INTERNSHIP, status=OpportunityStatus.OPEN,
        )
        _db.session.add(opp)
        _db.session.commit()
        return opp.id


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


# ── Task 1: Notification destinations ─────────────────────────────────────────

class TestNotificationDestinations:

    def _make_notif(self, notif_type, target_id=None):
        """Build a plain namespace object that mimics a Notification row."""
        from types import SimpleNamespace
        return SimpleNamespace(
            id=str(uuid.uuid4()),
            notif_type=notif_type,
            target_id=target_id,
        )

    def test_new_announcement_resolves_to_detail(self, app):
        unit_id, _ = _make_institution(app, "NTF_ANN")
        user_id = _make_active_student(app, unit_id, "ntf_ann@fc.test")
        ann_id = _make_announcement(app, user_id, unit_id)

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            with app.app_context():
                login_user(_db.session.get(User, user_id))
                from app.models.social import NotifType
                from app.blueprints.notifications.routes import _resolve_notification_url
                dest = _resolve_notification_url(self._make_notif(NotifType.NEW_ANNOUNCEMENT, ann_id))
                assert dest is not None
                assert "announcements" in dest
                assert ann_id in dest

    def test_new_event_resolves_to_detail(self, app):
        unit_id, _ = _make_institution(app, "NTF_EV")
        user_id = _make_active_student(app, unit_id, "ntf_ev@fc.test")
        ev_id = _make_event(app, user_id, unit_id)

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            with app.app_context():
                login_user(_db.session.get(User, user_id))
                from app.models.social import NotifType
                from app.blueprints.notifications.routes import _resolve_notification_url
                dest = _resolve_notification_url(self._make_notif(NotifType.NEW_EVENT, ev_id))
                assert dest is not None
                assert "events" in dest
                assert ev_id in dest

    def test_new_opportunity_resolves_to_detail(self, app):
        unit_id, _ = _make_institution(app, "NTF_OPP")
        user_id = _make_active_student(app, unit_id, "ntf_opp@fc.test")
        opp_id = _make_opportunity(app, user_id, unit_id)

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            with app.app_context():
                login_user(_db.session.get(User, user_id))
                from app.models.social import NotifType
                from app.blueprints.notifications.routes import _resolve_notification_url
                dest = _resolve_notification_url(self._make_notif(NotifType.NEW_OPPORTUNITY, opp_id))
                assert dest is not None
                assert "opportunities" in dest
                assert opp_id in dest

    def test_mentorship_request_resolves_to_mentorship_dashboard(self, app):
        unit_id, _ = _make_institution(app, "NTF_MNT")
        user_id = _make_active_student(app, unit_id, "ntf_mnt@fc.test")

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            with app.app_context():
                login_user(_db.session.get(User, user_id))
                from app.models.social import NotifType
                from app.blueprints.notifications.routes import _resolve_notification_url
                dest = _resolve_notification_url(self._make_notif(NotifType.MENTORSHIP_REQUEST))
                assert dest is not None
                assert "mentorship" in dest

    def test_deleted_announcement_target_returns_fallback_or_none(self, app):
        """When the target resource is gone, return a list fallback or None."""
        unit_id, _ = _make_institution(app, "NTF_DEL")
        user_id = _make_active_student(app, unit_id, "ntf_del@fc.test")

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            with app.app_context():
                login_user(_db.session.get(User, user_id))
                from app.models.social import NotifType
                from app.blueprints.notifications.routes import _resolve_notification_url
                # Non-existent announcement ID
                dest = _resolve_notification_url(
                    self._make_notif(NotifType.NEW_ANNOUNCEMENT, str(uuid.uuid4()))
                )
                # Must be None OR a valid list fallback — must not raise
                assert dest is None or "announcements" in dest


# ── Task 2: Bookmark response — no raw JSON on browser POSTs ──────────────────

class TestBookmarkResponseHandling:

    def test_bookmark_post_without_xhr_header_redirects(self, tc, app):
        """Normal browser POST (no XHR header) must redirect, not return JSON."""
        unit_id, _ = _make_institution(app, "BK_REDIR")
        email = "bk_redir@fc.test"
        author_id = _make_active_student(app, unit_id, email)
        post_id = _make_post(app, author_id, unit_id)
        _login(tc, email)

        # Get CSRF from the feed page
        r = tc.get(f"/feed/{unit_id}/", follow_redirects=True)
        csrf = _get_csrf(r.data)

        resp = tc.post(
            f"/feed/{unit_id}/post/{post_id}/bookmark",
            data={"csrf_token": csrf},
            # Deliberately NOT sending X-Requested-With header
            follow_redirects=False,
        )
        # Must redirect, not return JSON
        assert resp.status_code in (302, 303), (
            f"Expected redirect, got {resp.status_code}"
        )
        assert b"bookmarked" not in resp.data

    def test_bookmark_post_with_xhr_header_returns_json(self, tc, app):
        """XHR POST (with X-Requested-With header) must return JSON."""
        import json
        unit_id, _ = _make_institution(app, "BK_JSON")
        email = "bk_json@fc.test"
        author_id = _make_active_student(app, unit_id, email)
        post_id = _make_post(app, author_id, unit_id)
        _login(tc, email)

        r = tc.get(f"/feed/{unit_id}/", follow_redirects=True)
        csrf = _get_csrf(r.data)

        resp = tc.post(
            f"/feed/{unit_id}/post/{post_id}/bookmark",
            data={"csrf_token": csrf},
            headers={
                "Accept": "application/json",
                "X-Requested-With": "XMLHttpRequest",
            },
            follow_redirects=False,
        )
        assert resp.status_code == 200
        data = json.loads(resp.data)
        assert data["ok"] is True
        assert "bookmarked" in data

    def test_bookmark_toggle_via_xhr(self, tc, app):
        """Bookmark then unbookmark via XHR — bookmarked flag toggles correctly."""
        import json
        unit_id, _ = _make_institution(app, "BK_TOGGLE")
        email = "bk_toggle@fc.test"
        author_id = _make_active_student(app, unit_id, email)
        post_id = _make_post(app, author_id, unit_id)
        _login(tc, email)

        r = tc.get(f"/feed/{unit_id}/", follow_redirects=True)
        csrf = _get_csrf(r.data)

        def _bk():
            return json.loads(tc.post(
                f"/feed/{unit_id}/post/{post_id}/bookmark",
                data={"csrf_token": csrf},
                headers={"Accept": "application/json",
                         "X-Requested-With": "XMLHttpRequest"},
                follow_redirects=False,
            ).data)

        r1 = _bk()
        assert r1["ok"] is True
        assert r1["bookmarked"] is True

        r2 = _bk()
        assert r2["ok"] is True
        assert r2["bookmarked"] is False


# ── Task 3: Card detail pages render 200 ──────────────────────────────────────

class TestCardDetailPages:

    def test_announcement_list_all_cards_link_to_detail(self, tc, app):
        """Announcement list page contains links to each announcement detail."""
        unit_id, _ = _make_institution(app, "CARD_ANN")
        email = "card_ann@fc.test"
        author_id = _make_active_student(app, unit_id, email)
        ann_id = _make_announcement(app, author_id, unit_id)
        _login(tc, email)

        r = tc.get(f"/announcements/{unit_id}/", follow_redirects=True)
        assert r.status_code == 200
        # The card href must be present in the rendered HTML
        assert ann_id.encode() in r.data

    def test_event_list_all_cards_link_to_detail(self, tc, app):
        """Event list page contains links to each event detail."""
        unit_id, _ = _make_institution(app, "CARD_EV")
        email = "card_ev@fc.test"
        author_id = _make_active_student(app, unit_id, email)
        ev_id = _make_event(app, author_id, unit_id)
        _login(tc, email)

        r = tc.get(f"/events/{unit_id}/", follow_redirects=True)
        assert r.status_code == 200
        assert ev_id.encode() in r.data

    def test_opportunity_list_all_cards_link_to_detail(self, tc, app):
        """Opportunity list page contains links to each opportunity detail."""
        unit_id, _ = _make_institution(app, "CARD_OPP")
        email = "card_opp@fc.test"
        author_id = _make_active_student(app, unit_id, email)
        opp_id = _make_opportunity(app, author_id, unit_id)
        _login(tc, email)

        r = tc.get(f"/opportunities/{unit_id}/", follow_redirects=True)
        assert r.status_code == 200
        assert opp_id.encode() in r.data

    def test_announcement_detail_renders_200(self, tc, app):
        unit_id, _ = _make_institution(app, "DET_ANN")
        email = "det_ann@fc.test"
        author_id = _make_active_student(app, unit_id, email)
        ann_id = _make_announcement(app, author_id, unit_id)
        _login(tc, email)
        r = tc.get(f"/announcements/{unit_id}/{ann_id}", follow_redirects=True)
        assert r.status_code == 200

    def test_event_detail_renders_200(self, tc, app):
        unit_id, _ = _make_institution(app, "DET_EV")
        email = "det_ev@fc.test"
        author_id = _make_active_student(app, unit_id, email)
        ev_id = _make_event(app, author_id, unit_id)
        _login(tc, email)
        r = tc.get(f"/events/{unit_id}/{ev_id}", follow_redirects=True)
        assert r.status_code == 200

    def test_opportunity_detail_renders_200(self, tc, app):
        unit_id, _ = _make_institution(app, "DET_OPP")
        email = "det_opp@fc.test"
        author_id = _make_active_student(app, unit_id, email)
        opp_id = _make_opportunity(app, author_id, unit_id)
        _login(tc, email)
        r = tc.get(f"/opportunities/{unit_id}/{opp_id}", follow_redirects=True)
        assert r.status_code == 200
