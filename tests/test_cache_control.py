"""
CampusConnect — tests/test_cache_control.py

Focused regression: Cache-Control: no-store on authenticated message routes.

The messages blueprint renders HTML that embeds session-specific identity
(CURRENT_USER_ID, MY_NAME) directly in the page as JS variables.  Without
Cache-Control: no-store, a browser's bfcache or HTTP disk cache can serve
stale HTML from a previous session, causing the wrong user identity to appear
in the UI — the exact symptom reported in the two-browser bug investigation.

Three routes are covered:
  GET /messages/<unit_id>/                       — conversation_list
  GET /messages/<unit_id>/with/<peer_id>         — conversation_with
  GET /messages/<unit_id>/thread/<conv_id>       — thread_by_id

Non-HTML routes (JSON /since, POST /mark-read, DELETE /msg/<id>) are excluded
because they carry no rendered identity and are not cacheable by browsers.
"""

from __future__ import annotations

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
        _ensure_roles(_db.session)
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


def _ensure_roles(session):
    from app.models.rbac import Role
    for name in ("STUDENT", "FACULTY", "PLATFORM_ADMIN", "PRINCIPAL", "HOD"):
        if not session.query(Role).filter_by(name=name).first():
            session.add(Role(id=_uid(), name=name, description=name))
    session.commit()


def _make_user(session, status="ACTIVE"):
    from app.models.user import User, AccountStatus
    u = User(
        id=_uid(),
        email=f"cc-{_uid()}@test.invalid",
        account_status=AccountStatus[status],
        password_hash="x",
    )
    session.add(u)
    session.flush()
    return u


def _appoint(session, user_id, unit_id, role_name="STUDENT"):
    from app.models.rbac import Role, RoleAppointment, AppointmentStatus
    import datetime
    role = session.query(Role).filter_by(name=role_name).first()
    a = RoleAppointment(
        id=_uid(), user_id=user_id, role_id=role.id,
        unit_id=unit_id, status=AppointmentStatus.ACTIVE,
        appointed_by=user_id,
        effective_from=datetime.datetime.now(datetime.timezone.utc),
    )
    session.add(a)
    session.flush()
    return a


def _make_unit(session):
    from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
    inst = Institution(id=_uid(), name=f"Inst-{_uid()[:8]}", status=InstitutionStatus.ACTIVE)
    session.add(inst)
    session.flush()
    unit = InstitutionalUnit(
        id=_uid(), institution_id=inst.id,
        name=f"Unit-{_uid()[:8]}", academic_calendar_start_month=6,
    )
    session.add(unit)
    session.flush()
    return unit


def _login(client, user_id):
    with client.session_transaction() as s:
        s["_user_id"] = user_id
        s["_fresh"] = True


def _make_conversation(session, uid_a, uid_b, unit_id):
    from app.models.social import Conversation, ConversationMember
    conv = Conversation(id=_uid(), unit_id=unit_id, is_active=True)
    session.add(conv)
    session.flush()
    session.add(ConversationMember(conversation_id=conv.id, user_id=uid_a))
    session.add(ConversationMember(conversation_id=conv.id, user_id=uid_b))
    session.flush()
    return conv


# ── Tests ──────────────────────────────────────────────────────────────────────

class TestCacheControlHeaders:
    """Cache-Control: no-store is set on all three authenticated HTML routes."""

    def test_conversation_list_no_store(self, app, client):
        with app.app_context():
            unit = _make_unit(_db.session)
            user = _make_user(_db.session)
            _appoint(_db.session, user.id, unit.id)
            _db.session.commit()
            unit_id = unit.id
            user_id = user.id

        _login(client, user_id)
        r = client.get(f"/messages/{unit_id}/")
        assert r.status_code == 200
        assert r.headers.get("Cache-Control") == "no-store", (
            "conversation_list must set Cache-Control: no-store to prevent bfcache "
            "from serving a stale page with a previous user's identity"
        )

    def test_conversation_with_no_store(self, app, client):
        with app.app_context():
            unit = _make_unit(_db.session)
            user_a = _make_user(_db.session)
            user_b = _make_user(_db.session)
            _appoint(_db.session, user_a.id, unit.id)
            _appoint(_db.session, user_b.id, unit.id)
            from app.models.social import Connection, ConnectionStatus
            _db.session.add(Connection(
                id=_uid(),
                user_a_id=min(user_a.id, user_b.id),
                user_b_id=max(user_a.id, user_b.id),
                initiator_id=user_a.id,
                unit_id=unit.id,
                status=ConnectionStatus.ACCEPTED,
            ))
            _db.session.commit()
            unit_id = unit.id
            a_id = user_a.id
            b_id = user_b.id

        _login(client, a_id)
        r = client.get(f"/messages/{unit_id}/with/{b_id}")
        assert r.status_code == 200
        assert r.headers.get("Cache-Control") == "no-store", (
            "conversation_with must set Cache-Control: no-store"
        )

    def test_thread_by_id_no_store(self, app, client):
        with app.app_context():
            unit = _make_unit(_db.session)
            user_a = _make_user(_db.session)
            user_b = _make_user(_db.session)
            _appoint(_db.session, user_a.id, unit.id)
            _appoint(_db.session, user_b.id, unit.id)
            conv = _make_conversation(_db.session, user_a.id, user_b.id, unit.id)
            _db.session.commit()
            unit_id = unit.id
            a_id = user_a.id
            conv_id = conv.id

        _login(client, a_id)
        r = client.get(f"/messages/{unit_id}/thread/{conv_id}")
        assert r.status_code == 200
        assert r.headers.get("Cache-Control") == "no-store", (
            "thread_by_id must set Cache-Control: no-store"
        )

    def test_non_member_still_gets_403_not_cached(self, app, client):
        """Non-member gets 403; membership check is unaffected by the header change."""
        with app.app_context():
            unit = _make_unit(_db.session)
            user_a = _make_user(_db.session)
            user_b = _make_user(_db.session)
            outsider = _make_user(_db.session)
            _appoint(_db.session, user_a.id, unit.id)
            _appoint(_db.session, user_b.id, unit.id)
            _appoint(_db.session, outsider.id, unit.id)
            conv = _make_conversation(_db.session, user_a.id, user_b.id, unit.id)
            _db.session.commit()
            unit_id = unit.id
            outsider_id = outsider.id
            conv_id = conv.id

        _login(client, outsider_id)
        r = client.get(f"/messages/{unit_id}/thread/{conv_id}")
        assert r.status_code == 403


class TestNotificationCountCacheControl:
    """
    /notifications/count must carry Cache-Control: no-store so browsers
    never serve a stale unread count from their HTTP or in-memory cache.
    Without this header the toast and badge polls can silently receive a
    cached zero-count response even after a new notification is created,
    preventing the live badge and toast from updating.
    """

    def test_unread_count_endpoint_no_store(self, app, client):
        with app.app_context():
            unit = _make_unit(_db.session)
            user = _make_user(_db.session)
            _appoint(_db.session, user.id, unit.id)
            _db.session.commit()
            user_id = user.id

        _login(client, user_id)
        r = client.get("/notifications/count")
        assert r.status_code == 200
        assert r.headers.get("Cache-Control") == "no-store", (
            "/notifications/count must set Cache-Control: no-store to prevent "
            "browsers from caching the count between polling cycles"
        )

    def test_unread_count_response_format(self, app, client):
        """Response still contains the expected JSON keys after the header change."""
        with app.app_context():
            unit = _make_unit(_db.session)
            user = _make_user(_db.session)
            _appoint(_db.session, user.id, unit.id)
            _db.session.commit()
            user_id = user.id

        _login(client, user_id)
        r = client.get("/notifications/count")
        assert r.status_code == 200
        data = r.get_json()
        assert "unread" in data, "Response must contain 'unread' key"
        assert "messages" in data, "Response must contain 'messages' key"
        assert isinstance(data["unread"], int)
        assert isinstance(data["messages"], int)

    def test_unauthenticated_count_redirects_not_leaked(self, app, client):
        """Unauthenticated requests must not receive count data."""
        r = client.get("/notifications/count")
        # @require_active_user redirects to login — 302 or 401, never 200
        assert r.status_code != 200, (
            "Unauthenticated request must not return 200 from /notifications/count"
        )
