"""
CampusConnect — tests/test_notification_read_state.py

Focused regression: mark_conversation_read() now clears NEW_MESSAGE
notifications for the conversation atomically in one commit.

Coverage
────────
1.  Opening a conversation marks all its unread NEW_MESSAGE notifications read.
2.  Notifications for another conversation remain unread.
3.  Non-message notifications (e.g. CONNECTION_REQUEST) remain unread.
4.  Already-cleared notifications retain their is_cleared state.
5.  A non-member call to mark_conversation_read does not alter any notification.
6.  get_unread_notification_count() decreases correctly after the call.
7.  HTTP /mark-read endpoint drives the same service path end-to-end.
"""

from __future__ import annotations

import datetime
import uuid

import pytest

from app import create_app
from app.extensions import db as _db


# ── App / client fixtures ──────────────────────────────────────────────────────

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


def _make_institution(session):
    from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
    inst = Institution(id=_uid(), name=f"NRS-{_uid()[:6]}", status=InstitutionStatus.ACTIVE)
    session.add(inst)
    session.flush()
    unit = InstitutionalUnit(
        id=_uid(), institution_id=inst.id,
        name=f"NRS-Campus-{_uid()[:6]}", academic_calendar_start_month=6,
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
        id=uid, email=f"nrs-{uid[:8]}@nrs.test",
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
        display_name=f"NRS-{uid[:6]}", profile_complete=True,
    ))
    session.flush()
    return uid


def _make_conversation(session, uid_a, uid_b, unit_id):
    from app.models.social import Conversation, ConversationMember
    conv = Conversation(id=_uid(), unit_id=unit_id, is_active=True)
    session.add(conv)
    session.flush()
    session.add(ConversationMember(conversation_id=conv.id, user_id=uid_a))
    session.add(ConversationMember(conversation_id=conv.id, user_id=uid_b))
    session.flush()
    return conv.id


def _make_message(session, conv_id, sender_id):
    from app.models.social import Message
    msg = Message(id=_uid(), conversation_id=conv_id, sender_id=sender_id, body="hello")
    session.add(msg)
    session.flush()
    return msg.id


def _make_message_notification(session, recipient_id, actor_id, conv_id,
                                is_read=False, is_cleared=False):
    from app.models.social import Notification, NotifType
    n = Notification(
        id=_uid(),
        recipient_id=recipient_id,
        actor_id=actor_id,
        notif_type=NotifType.NEW_MESSAGE,
        target_type="Conversation",
        target_id=conv_id,
        message="sent you a message.",
        is_read=is_read,
        is_cleared=is_cleared,
    )
    _db.session.add(n)
    _db.session.flush()
    return n.id


def _make_connection_notification(session, recipient_id, actor_id, conn_id):
    from app.models.social import Notification, NotifType
    n = Notification(
        id=_uid(),
        recipient_id=recipient_id,
        actor_id=actor_id,
        notif_type=NotifType.CONNECTION_REQUEST,
        target_type="Connection",
        target_id=conn_id,
        message="sent you a connection request.",
        is_read=False,
    )
    session.add(n)
    session.flush()
    return n.id


def _set_session(client, user_id):
    with client.session_transaction() as s:
        s["_user_id"] = user_id
        s["_fresh"] = True


# ══════════════════════════════════════════════════════════════════════════════
# Service-layer tests  (1–6)
# ══════════════════════════════════════════════════════════════════════════════

class TestMarkConversationReadNotifications:

    # ── Test 1 ─────────────────────────────────────────────────────────────────

    def test_opening_conversation_marks_message_notifications_read(self, app):
        """
        mark_conversation_read() sets is_read=True on every unread NEW_MESSAGE
        notification whose target_id matches the conversation.
        """
        with app.app_context():
            unit_id = _make_institution(_db.session)
            a_id = _make_user(_db.session, unit_id)
            b_id = _make_user(_db.session, unit_id)
            conv_id = _make_conversation(_db.session, a_id, b_id, unit_id)

            # Three messages from A → three NEW_MESSAGE notifications for B
            msg1 = _make_message(_db.session, conv_id, a_id)
            msg2 = _make_message(_db.session, conv_id, a_id)
            msg3 = _make_message(_db.session, conv_id, a_id)
            n1 = _make_message_notification(_db.session, b_id, a_id, conv_id)
            n2 = _make_message_notification(_db.session, b_id, a_id, conv_id)
            n3 = _make_message_notification(_db.session, b_id, a_id, conv_id)
            _db.session.commit()

            from app.services.connection_service import mark_conversation_read
            mark_conversation_read(b_id, conv_id, msg3)

            from app.models.social import Notification
            for nid in (n1, n2, n3):
                n = _db.session.get(Notification, nid)
                assert n.is_read is True, (
                    f"Notification {nid} should be read after mark_conversation_read"
                )

    # ── Test 2 ─────────────────────────────────────────────────────────────────

    def test_notifications_for_other_conversation_unaffected(self, app):
        """
        Notifications for a different conversation must remain unread.
        """
        with app.app_context():
            unit_id = _make_institution(_db.session)
            a_id = _make_user(_db.session, unit_id)
            b_id = _make_user(_db.session, unit_id)
            c_id = _make_user(_db.session, unit_id)

            conv1_id = _make_conversation(_db.session, a_id, b_id, unit_id)
            conv2_id = _make_conversation(_db.session, a_id, c_id, unit_id)

            msg1 = _make_message(_db.session, conv1_id, a_id)
            msg2 = _make_message(_db.session, conv2_id, a_id)
            n_conv1 = _make_message_notification(_db.session, b_id, a_id, conv1_id)
            n_conv2 = _make_message_notification(_db.session, c_id, a_id, conv2_id)
            _db.session.commit()

            from app.services.connection_service import mark_conversation_read
            # B reads conv1 — must NOT affect C's notification on conv2
            mark_conversation_read(b_id, conv1_id, msg1)

            from app.models.social import Notification
            assert _db.session.get(Notification, n_conv1).is_read is True
            assert _db.session.get(Notification, n_conv2).is_read is False, (
                "Notification for conv2 must stay unread when only conv1 is read"
            )

    # ── Test 3 ─────────────────────────────────────────────────────────────────

    def test_non_message_notifications_unaffected(self, app):
        """
        A CONNECTION_REQUEST notification for the same user must remain unread.
        """
        with app.app_context():
            unit_id = _make_institution(_db.session)
            a_id = _make_user(_db.session, unit_id)
            b_id = _make_user(_db.session, unit_id)
            conv_id = _make_conversation(_db.session, a_id, b_id, unit_id)

            msg_id = _make_message(_db.session, conv_id, a_id)
            n_msg  = _make_message_notification(_db.session, b_id, a_id, conv_id)
            # A connection notification for B — unrelated to messages
            n_conn = _make_connection_notification(_db.session, b_id, a_id, _uid())
            _db.session.commit()

            from app.services.connection_service import mark_conversation_read
            mark_conversation_read(b_id, conv_id, msg_id)

            from app.models.social import Notification
            assert _db.session.get(Notification, n_msg).is_read is True
            assert _db.session.get(Notification, n_conn).is_read is False, (
                "CONNECTION_REQUEST notification must not be touched by message read"
            )

    # ── Test 4 ─────────────────────────────────────────────────────────────────

    def test_cleared_notifications_retain_is_cleared(self, app):
        """
        A notification that is already cleared (is_cleared=True, is_read=True)
        or cleared but unread (edge case) must retain its is_cleared state.
        The fix only sets is_read=True where is_read=False — it never modifies
        is_cleared.
        """
        with app.app_context():
            unit_id = _make_institution(_db.session)
            a_id = _make_user(_db.session, unit_id)
            b_id = _make_user(_db.session, unit_id)
            conv_id = _make_conversation(_db.session, a_id, b_id, unit_id)

            msg_id = _make_message(_db.session, conv_id, a_id)
            # Already cleared (normal flow: cleared implies read)
            n_cleared = _make_message_notification(
                _db.session, b_id, a_id, conv_id, is_read=True, is_cleared=True
            )
            # Unread but cleared (edge case)
            n_cleared_unread = _make_message_notification(
                _db.session, b_id, a_id, conv_id, is_read=False, is_cleared=True
            )
            _db.session.commit()

            from app.services.connection_service import mark_conversation_read
            mark_conversation_read(b_id, conv_id, msg_id)

            from app.models.social import Notification
            n1 = _db.session.get(Notification, n_cleared)
            n2 = _db.session.get(Notification, n_cleared_unread)
            assert n1.is_cleared is True, "is_cleared must not be changed"
            assert n2.is_cleared is True, "is_cleared must not be changed"
            # Both are now read (n2 was unread-but-cleared, now read)
            assert n1.is_read is True
            assert n2.is_read is True

    # ── Test 5 ─────────────────────────────────────────────────────────────────

    def test_non_member_does_not_alter_notifications(self, app):
        """
        mark_conversation_read() called with a non-member user_id must not
        touch any notification — the membership guard prevents both updates.
        """
        with app.app_context():
            unit_id = _make_institution(_db.session)
            a_id = _make_user(_db.session, unit_id)
            b_id = _make_user(_db.session, unit_id)
            outsider_id = _make_user(_db.session, unit_id)
            conv_id = _make_conversation(_db.session, a_id, b_id, unit_id)

            msg_id = _make_message(_db.session, conv_id, a_id)
            n_id   = _make_message_notification(_db.session, b_id, a_id, conv_id)
            _db.session.commit()

            from app.services.connection_service import mark_conversation_read
            # Outsider attempts to advance B's read pointer
            mark_conversation_read(outsider_id, conv_id, msg_id)

            from app.models.social import Notification
            assert _db.session.get(Notification, n_id).is_read is False, (
                "Non-member call must not mark B's notifications as read"
            )

    # ── Test 6 ─────────────────────────────────────────────────────────────────

    def test_unread_notification_count_decreases(self, app):
        """
        get_unread_notification_count() must return 0 after mark_conversation_read()
        clears all NEW_MESSAGE notifications for the conversation.
        """
        with app.app_context():
            unit_id = _make_institution(_db.session)
            a_id = _make_user(_db.session, unit_id)
            b_id = _make_user(_db.session, unit_id)
            conv_id = _make_conversation(_db.session, a_id, b_id, unit_id)

            msg1 = _make_message(_db.session, conv_id, a_id)
            msg2 = _make_message(_db.session, conv_id, a_id)
            _make_message_notification(_db.session, b_id, a_id, conv_id)
            _make_message_notification(_db.session, b_id, a_id, conv_id)
            _db.session.commit()

            from app.services.connection_service import (
                mark_conversation_read, get_unread_notification_count,
            )
            before = get_unread_notification_count(b_id)
            assert before >= 2, "Expected at least 2 unread notifications before read"

            mark_conversation_read(b_id, conv_id, msg2)

            after = get_unread_notification_count(b_id)
            assert after == 0, (
                f"Expected 0 unread notifications after mark_conversation_read, got {after}"
            )


# ══════════════════════════════════════════════════════════════════════════════
# HTTP integration test  (7)
# ══════════════════════════════════════════════════════════════════════════════

class TestMarkReadEndpointClearsNotifications:

    def test_http_mark_read_clears_message_notifications(self, app, client):
        """
        POST /messages/<unit_id>/thread/<conv_id>/mark-read with a valid
        last_msg_id drives mark_conversation_read(), which must clear
        NEW_MESSAGE notifications for the conversation.
        """
        with app.app_context():
            unit_id = _make_institution(_db.session)
            a_id = _make_user(_db.session, unit_id)
            b_id = _make_user(_db.session, unit_id)
            conv_id = _make_conversation(_db.session, a_id, b_id, unit_id)

            msg_id = _make_message(_db.session, conv_id, a_id)
            n_id   = _make_message_notification(_db.session, b_id, a_id, conv_id)
            _db.session.commit()
            # Capture plain IDs — no ORM objects cross the context boundary
            _unit_id  = unit_id
            _conv_id  = conv_id
            _msg_id   = msg_id
            _notif_id = n_id
            _b_id     = b_id

        _set_session(client, _b_id)
        r = client.post(
            f"/messages/{_unit_id}/thread/{_conv_id}/mark-read",
            data={"last_msg_id": _msg_id, "csrf_token": "ignored-csrf-disabled-in-testing"},
        )
        assert r.status_code == 200
        data = r.get_json()
        assert data.get("ok") is True

        with app.app_context():
            from app.models.social import Notification
            from app.services.connection_service import get_unread_notification_count
            n = _db.session.get(Notification, _notif_id)
            assert n.is_read is True, (
                "NEW_MESSAGE notification must be read after HTTP /mark-read"
            )
            assert get_unread_notification_count(_b_id) == 0
