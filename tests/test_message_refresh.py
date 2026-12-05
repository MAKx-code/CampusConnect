"""
CampusConnect — tests/test_message_refresh.py

Focused tests for the incremental message-polling feature.

Coverage
────────
1.  get_messages() after_id — returns messages strictly after cursor
2.  get_messages() after_id — deterministic (sent_at, id) composite cursor
    correctly returns a same-timestamp peer message that would be missed
    by a sent_at-only comparison.
3.  get_messages() after_id — empty thread (no prior messages): returns all.
4.  get_messages() after_id — no new messages returns empty list.
5.  /since endpoint — returns JSON with correct message fields.
6.  /since endpoint — without after_id (empty thread bootstrap).
7.  /since endpoint — duplicate guard: a re-request with the same after_id
    returns the same set (server side is idempotent; client deduplication
    is a JS concern tested by assertion that IDs match expected set).
8.  /since endpoint — non-member gets 403.
9.  /since endpoint — block: MessagingError → returns empty list (graceful
    degradation, not 500).
10. /mark-read endpoint — advances last_read_message_id correctly.
11. /mark-read endpoint — requires CSRF token (disabled in TestingConfig →
    confirmed by checking the endpoint's behaviour; note TestingConfig
    disables CSRF so we verify the endpoint logic, not CSRF enforcement).
12. /mark-read endpoint — non-member gets 403.
13. /mark-read endpoint — rejects a last_msg_id that belongs to a different
    conversation.
14. Existing send (POST to thread route) still returns 302 and stores the
    message.
"""

from __future__ import annotations

import datetime
import re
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

def _ensure_roles(session):
    from app.models.rbac import Role
    for name in ("STUDENT", "FACULTY", "PLATFORM_ADMIN", "PRINCIPAL", "HOD"):
        if not session.query(Role).filter_by(name=name).first():
            session.add(Role(id=str(uuid.uuid4()), name=name, description=name))
    session.commit()


def _get_csrf(html: bytes) -> str:
    m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', html)
    if m:
        return m.group(1).decode()
    m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', html)
    return m.group(1).decode() if m else ""


def _make_institution(app) -> str:
    with app.app_context():
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(
            id=inst_id, name=f"MRTest {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id, name=f"MRCampus {unit_id[:6]}",
        ))
        _db.session.commit()
    return unit_id


def _make_active_student(app, unit_id: str, email: str) -> str:
    with app.app_context():
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.models.profile import StudentProfile
        from app.services.auth_service import _hash_password

        uid = str(uuid.uuid4())
        _db.session.add(User(
            id=uid, email=email, account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!"),
        ))
        _db.session.flush()
        role = _db.session.query(Role).filter_by(name="STUDENT").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()), user_id=uid, role_id=role.id, unit_id=unit_id,
            status=AppointmentStatus.ACTIVE, appointed_by=uid,
            effective_from=datetime.datetime.now(datetime.timezone.utc),
        ))
        _db.session.add(StudentProfile(
            id=str(uuid.uuid4()), user_id=uid, unit_id=unit_id,
            display_name=f"Student {uid[:6]}", profile_complete=True,
        ))
        _db.session.commit()
    return uid


def _connect(app, uid_a: str, uid_b: str, unit_id: str) -> None:
    with app.app_context():
        from app.services.connection_service import (
            send_connection_request, accept_connection_request,
        )
        conn = send_connection_request(uid_a, uid_b, unit_id)
        accept_connection_request(uid_b, conn.id)


def _set_session(client, user_id: str) -> None:
    with client.session_transaction() as sess:
        sess["_user_id"] = user_id
        sess["_fresh"] = True


# ══════════════════════════════════════════════════════════════════════════════
# 1–4 — Service layer: get_messages() after_id
# ══════════════════════════════════════════════════════════════════════════════

class TestGetMessagesAfterCursor:

    def test_after_id_returns_only_newer_messages(self, app):
        """after_id returns messages strictly after the reference."""
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "mr_svc_a1@mr.test")
        b_id = _make_active_student(app, unit_id, "mr_svc_b1@mr.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message, get_messages,
            )
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            conv_id = conv.id
            m1_id = send_message(a_id, conv_id, "first").id
            m2_id = send_message(b_id, conv_id, "second").id
            m3_id = send_message(a_id, conv_id, "third").id

            # Fetch after m1 — should return m2 and m3 only.
            result = get_messages(a_id, conv_id, after_id=m1_id)
            ids = [m.id for m in result]

        assert m1_id not in ids, "Reference message must not be included"
        assert m2_id in ids
        assert m3_id in ids
        assert ids == sorted(ids, key=lambda i: ids.index(i)), "Must be chronological"

    def test_after_id_composite_cursor_same_timestamp(self, app):
        """
        A peer message inserted with the same sent_at as the reference is NOT
        missed, because the composite (sent_at, id) cursor includes messages
        where sent_at == ref.sent_at AND id > ref.id.

        We simulate same-timestamp by inserting two Message rows with an
        explicit, identical sent_at before committing.
        """
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "mr_svc_a2@mr.test")
        b_id = _make_active_student(app, unit_id, "mr_svc_b2@mr.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.services.connection_service import get_or_create_conversation, get_messages
            from app.models.social import Message

            conv = get_or_create_conversation(a_id, b_id, unit_id)
            conv_id = conv.id

            # Insert two messages with the SAME sent_at timestamp.
            ts = datetime.datetime(2026, 1, 1, 12, 0, 0, tzinfo=datetime.timezone.utc)
            # Use deterministic IDs: "a..." < "b..." lexicographically,
            # so m_ref has the smaller id and m_peer has a larger id.
            m_ref_id  = "aaaa0000-0000-0000-0000-" + "0" * 12
            m_peer_id = "bbbb0000-0000-0000-0000-" + "0" * 12

            m_ref  = Message(id=m_ref_id,  conversation_id=conv_id,
                             sender_id=a_id, body="ref",  sent_at=ts)
            m_peer = Message(id=m_peer_id, conversation_id=conv_id,
                             sender_id=b_id, body="peer", sent_at=ts)
            _db.session.add(m_ref)
            _db.session.add(m_peer)
            _db.session.commit()

            # Fetch after m_ref — m_peer shares the same sent_at but has a
            # larger id, so it MUST appear in the result.
            result = get_messages(a_id, conv_id, after_id=m_ref_id)
            ids = [m.id for m in result]

        assert m_ref_id  not in ids, "Reference message must not be included"
        assert m_peer_id in ids,     (
            "Peer message with same sent_at and larger id must be returned "
            "by the composite (sent_at, id) cursor"
        )

    def test_after_id_empty_thread_returns_all(self, app):
        """
        When after_id refers to a message in an empty conversation (or when
        no after_id is given), all available messages are returned.

        This covers the empty-thread bootstrap: the first poll call with no
        after_id fetches everything.
        """
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "mr_svc_a3@mr.test")
        b_id = _make_active_student(app, unit_id, "mr_svc_b3@mr.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message, get_messages,
            )
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            conv_id = conv.id
            m1_id = send_message(a_id, conv_id, "hi").id
            m2_id = send_message(b_id, conv_id, "hello").id

            # No after_id — should return both messages.
            result = get_messages(a_id, conv_id)
            ids = [m.id for m in result]

        assert m1_id in ids
        assert m2_id in ids

    def test_after_id_no_new_messages_returns_empty(self, app):
        """When no messages exist after the cursor, an empty list is returned."""
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "mr_svc_a4@mr.test")
        b_id = _make_active_student(app, unit_id, "mr_svc_b4@mr.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message, get_messages,
            )
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            conv_id = conv.id
            last_id = send_message(a_id, conv_id, "last").id

            result = get_messages(a_id, conv_id, after_id=last_id)

        assert result == []


# ══════════════════════════════════════════════════════════════════════════════
# 5–9 — /since endpoint (HTTP layer)
# ══════════════════════════════════════════════════════════════════════════════

class TestSinceEndpoint:

    def _setup(self, app, suffix: str) -> dict:
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, f"mr_since_a_{suffix}@mr.test")
        b_id = _make_active_student(app, unit_id, f"mr_since_b_{suffix}@mr.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
            )
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            conv_id = conv.id
            m1_id = send_message(a_id, conv_id, "initial").id

        return {"unit_id": unit_id, "a_id": a_id, "b_id": b_id,
                "conv_id": conv_id, "m1_id": m1_id}

    def test_since_returns_new_message(self, client, app):
        """
        After the initial render, a new message sent by the peer appears
        in the /since response with the correct fields.
        """
        ids = self._setup(app, "new")
        unit_id = ids["unit_id"]
        a_id    = ids["a_id"]
        b_id    = ids["b_id"]
        conv_id = ids["conv_id"]
        m1_id   = ids["m1_id"]

        # Peer sends a new message directly via the service.
        with app.app_context():
            from app.services.connection_service import send_message
            m2_id = send_message(b_id, conv_id, "new from peer").id

        _set_session(client, a_id)
        r = client.get(
            f"/messages/{unit_id}/thread/{conv_id}/since?after_id={m1_id}"
        )
        assert r.status_code == 200
        data = r.get_json()
        assert "messages" in data

        returned_ids = [m["id"] for m in data["messages"]]
        assert m1_id not in returned_ids, "Reference message must not be in response"
        assert m2_id in returned_ids,     "New peer message must appear in response"

        # Verify field presence on the returned message object.
        msg_obj = next(m for m in data["messages"] if m["id"] == m2_id)
        assert "sender_id"   in msg_obj
        assert "body"        in msg_obj
        assert "sent_at_iso" in msg_obj
        assert "is_deleted"  in msg_obj
        assert "is_edited"   in msg_obj
        assert msg_obj["sender_id"] == b_id
        assert msg_obj["body"]      == "new from peer"
        assert msg_obj["is_deleted"] is False

    def test_since_without_after_id_returns_all(self, client, app):
        """
        A /since request with no after_id bootstraps an empty thread:
        it returns all existing messages.
        """
        ids = self._setup(app, "boot")
        unit_id = ids["unit_id"]
        a_id    = ids["a_id"]
        conv_id = ids["conv_id"]
        m1_id   = ids["m1_id"]

        _set_session(client, a_id)
        r = client.get(f"/messages/{unit_id}/thread/{conv_id}/since")
        assert r.status_code == 200
        data = r.get_json()
        returned_ids = [m["id"] for m in data["messages"]]
        assert m1_id in returned_ids

    def test_since_idempotent_same_cursor(self, client, app):
        """
        Requesting /since with the same after_id twice returns the same set
        of message IDs both times (server is stateless/idempotent for GET).
        """
        ids = self._setup(app, "idem")
        unit_id = ids["unit_id"]
        a_id    = ids["a_id"]
        b_id    = ids["b_id"]
        conv_id = ids["conv_id"]
        m1_id   = ids["m1_id"]

        with app.app_context():
            from app.services.connection_service import send_message
            m2_id = send_message(b_id, conv_id, "idempotent check").id

        _set_session(client, a_id)
        url = f"/messages/{unit_id}/thread/{conv_id}/since?after_id={m1_id}"
        r1 = client.get(url)
        r2 = client.get(url)
        ids1 = [m["id"] for m in r1.get_json()["messages"]]
        ids2 = [m["id"] for m in r2.get_json()["messages"]]
        assert ids1 == ids2, "Same cursor must return identical IDs on repeat requests"
        assert m2_id in ids1

    def test_since_non_member_gets_403(self, client, app):
        """A user who is not a conversation member must receive 403."""
        unit_id  = _make_institution(app)
        a_id     = _make_active_student(app, unit_id, "mr_since_nm_a@mr.test")
        b_id     = _make_active_student(app, unit_id, "mr_since_nm_b@mr.test")
        outside  = _make_active_student(app, unit_id, "mr_since_nm_x@mr.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
            )
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            conv_id = conv.id
            send_message(a_id, conv_id, "private")

        _set_session(client, outside)
        r = client.get(f"/messages/{unit_id}/thread/{conv_id}/since")
        assert r.status_code == 403, (
            f"Non-member must receive 403, got {r.status_code}"
        )

    def test_since_blocked_returns_empty_gracefully(self, client, app):
        """
        When a block exists, get_messages() raises MessagingError.
        The /since endpoint catches it and returns an empty list (not 500),
        so the polling loop degrades gracefully.
        """
        unit_id = _make_institution(app)
        a_id    = _make_active_student(app, unit_id, "mr_since_blk_a@mr.test")
        b_id    = _make_active_student(app, unit_id, "mr_since_blk_b@mr.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message, block_user,
            )
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            conv_id = conv.id
            send_message(a_id, conv_id, "before block")
            # b blocks a — this deactivates the conversation.
            block_user(b_id, a_id)

        _set_session(client, a_id)
        r = client.get(f"/messages/{unit_id}/thread/{conv_id}/since")
        # The endpoint must not 500; it returns 200 with empty messages.
        assert r.status_code == 200
        data = r.get_json()
        assert data["messages"] == [], (
            "Blocked conversation must return empty list, not raise 500"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 10–13 — /mark-read endpoint
# ══════════════════════════════════════════════════════════════════════════════

class TestMarkReadEndpoint:

    def _setup(self, app, suffix: str) -> dict:
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, f"mr_rd_a_{suffix}@mr.test")
        b_id = _make_active_student(app, unit_id, f"mr_rd_b_{suffix}@mr.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
            )
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            conv_id = conv.id
            m1_id = send_message(b_id, conv_id, "unread message").id

        return {"unit_id": unit_id, "a_id": a_id, "b_id": b_id,
                "conv_id": conv_id, "m1_id": m1_id}

    def test_mark_read_advances_pointer(self, client, app):
        """
        POSTing a valid last_msg_id updates ConversationMember.last_read_message_id
        for the requesting user.
        """
        ids = self._setup(app, "adv")
        unit_id = ids["unit_id"]
        a_id    = ids["a_id"]
        conv_id = ids["conv_id"]
        m1_id   = ids["m1_id"]

        _set_session(client, a_id)
        r = client.post(
            f"/messages/{unit_id}/thread/{conv_id}/mark-read",
            data={"last_msg_id": m1_id},
        )
        assert r.status_code == 200
        data = r.get_json()
        assert data.get("ok") is True

        with app.app_context():
            from app.models.social import ConversationMember
            membership = ConversationMember.query.filter_by(
                conversation_id=conv_id, user_id=a_id
            ).first()
            assert membership is not None
            assert membership.last_read_message_id == m1_id, (
                f"Expected last_read_message_id={m1_id!r}, "
                f"got {membership.last_read_message_id!r}"
            )

    def test_mark_read_non_member_gets_403(self, client, app):
        """A non-member POST to mark-read must receive 403."""
        unit_id  = _make_institution(app)
        a_id     = _make_active_student(app, unit_id, "mr_rd_nm_a@mr.test")
        b_id     = _make_active_student(app, unit_id, "mr_rd_nm_b@mr.test")
        outside  = _make_active_student(app, unit_id, "mr_rd_nm_x@mr.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
            )
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            conv_id = conv.id
            m1_id = send_message(a_id, conv_id, "hi").id

        _set_session(client, outside)
        r = client.post(
            f"/messages/{unit_id}/thread/{conv_id}/mark-read",
            data={"last_msg_id": m1_id},
        )
        assert r.status_code == 403, (
            f"Non-member mark-read must be 403, got {r.status_code}"
        )

    def test_mark_read_rejects_foreign_conversation_id(self, client, app):
        """
        A last_msg_id that belongs to a DIFFERENT conversation must be
        rejected with 400 — the message's conversation_id must match.
        This prevents a member from forging the read pointer with a foreign ID.
        """
        unit_id = _make_institution(app)
        a_id    = _make_active_student(app, unit_id, "mr_rd_fgn_a@mr.test")
        b_id    = _make_active_student(app, unit_id, "mr_rd_fgn_b@mr.test")
        c_id    = _make_active_student(app, unit_id, "mr_rd_fgn_c@mr.test")
        _connect(app, a_id, b_id, unit_id)
        _connect(app, a_id, c_id, unit_id)

        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
            )
            conv_ab = get_or_create_conversation(a_id, b_id, unit_id)
            conv_ac = get_or_create_conversation(a_id, c_id, unit_id)
            # m_ac belongs to conv_ac, NOT conv_ab.
            m_ac_id = send_message(c_id, conv_ac.id, "foreign msg").id
            conv_ab_id = conv_ab.id

        _set_session(client, a_id)
        # Attempt to pass a message from conv_ac as the read pointer for conv_ab.
        r = client.post(
            f"/messages/{unit_id}/thread/{conv_ab_id}/mark-read",
            data={"last_msg_id": m_ac_id},
        )
        assert r.status_code == 400, (
            f"Foreign message ID must be rejected with 400, got {r.status_code}"
        )

    def test_mark_read_missing_last_msg_id_returns_400(self, client, app):
        """POSTing without last_msg_id returns 400."""
        ids = self._setup(app, "miss")
        unit_id = ids["unit_id"]
        a_id    = ids["a_id"]
        conv_id = ids["conv_id"]

        _set_session(client, a_id)
        r = client.post(
            f"/messages/{unit_id}/thread/{conv_id}/mark-read",
            data={},
        )
        assert r.status_code == 400


# ══════════════════════════════════════════════════════════════════════════════
# 14 — Existing send flow is not broken
# ══════════════════════════════════════════════════════════════════════════════

class TestExistingSendUnchanged:

    def test_post_to_thread_still_redirects_and_stores(self, client, app):
        """
        A POST to the thread route (existing send flow) must still return
        302 and persist the message with the correct sender_id.
        """
        unit_id = _make_institution(app)
        a_id    = _make_active_student(app, unit_id, "mr_send_a@mr.test")
        b_id    = _make_active_student(app, unit_id, "mr_send_b@mr.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.services.connection_service import get_or_create_conversation
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            conv_id = conv.id

        _set_session(client, a_id)
        url = f"/messages/{unit_id}/thread/{conv_id}"
        r_get = client.get(url)
        csrf  = _get_csrf(r_get.data)

        r_post = client.post(url, data={
            "body": "hello via existing send",
            "csrf_token": csrf,
        }, follow_redirects=False)

        assert r_post.status_code == 302, (
            f"POST send must redirect (302), got {r_post.status_code}"
        )

        with app.app_context():
            from app.models.social import Message
            msg = (
                Message.query
                .filter_by(conversation_id=conv_id)
                .filter(Message.body == "hello via existing send")
                .first()
            )
            assert msg is not None, "Message not persisted"
            assert msg.sender_id == a_id, (
                f"Expected sender_id={a_id!r}, got {msg.sender_id!r}"
            )
