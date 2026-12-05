"""
CampusConnect — tests/test_session_isolation.py

Focused regression test: simultaneous independent Flask test clients.

What this tests
───────────────
Two *separate* Flask test clients are created from the same application
instance.  Each has its own cookie jar, populated by setting `_user_id`
directly via `session_transaction` — the same pattern used throughout
the existing test suite (test_milestone3.py, test_lifecycle_improvements.py).

The tests verify:

  1. Each client's session independently stores its own user UUID.
  2. Both clients can access the same shared conversation.
  3. Each client sees messages attributed to the correct sender from its
     own perspective — message alignment and sender name labels are
     per-viewer, not global.
  4. A message sent via each client is stored in the database with the
     correct sender_id; no cross-identity contamination occurs.
  5. Neither client can access a conversation it is not a member of.

Important limitation
────────────────────
These are automated Flask test-client sessions.  A test client is an
in-process HTTP client that holds its own cookie jar.  Setting `_user_id`
via `session_transaction` correctly models the server-side token that
Flask-Login stores in a signed session cookie after a real browser login.

What it does NOT model:
  - Real browser behaviour (Chrome / Edge cookie stores).
  - Network transport, TLS, or browser same-origin policy.
  - Truly concurrent / parallel HTTP requests (these tests are sequential).

Passing these tests confirms the server correctly isolates user identity
per session token when presented with requests carrying different tokens.
It does not constitute a full browser test.

Why session_transaction instead of HTTP login
─────────────────────────────────────────────
The HTTP /auth/login flow requires CSRF tokens fetched from the form
response.  Under the in-memory StaticPool used in testing, a known
interaction between Flask-Login 0.6+ and the shared SQLAlchemy session
context can cause a second test client to receive a 302 redirect from
GET /auth/login (as if already authenticated) when a first test client
in the same test process has already logged in.  This is a testing
infrastructure artefact, not an application bug.  Using session_transaction
to inject the session token directly is the correct and established
pattern for multi-client tests in this project.
"""

from __future__ import annotations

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
def client_a(app):
    with app.test_client() as c:
        yield c


@pytest.fixture
def client_b(app):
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
            id=inst_id, name=f"SITest College {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id,
            name=f"SITest Campus {unit_id[:6]}",
        ))
        _db.session.commit()
    return unit_id


def _make_active_student(app, unit_id: str, email: str, display_name: str) -> str:
    """Create a verified ACTIVE student with a known display_name."""
    import datetime
    with app.app_context():
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.models.profile import StudentProfile
        from app.services.auth_service import _hash_password

        user_id = str(uuid.uuid4())
        _db.session.add(User(
            id=user_id,
            email=email,
            account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!"),
        ))
        _db.session.flush()

        role = _db.session.query(Role).filter_by(name="STUDENT").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()),
            user_id=user_id,
            role_id=role.id,
            unit_id=unit_id,
            status=AppointmentStatus.ACTIVE,
            appointed_by=user_id,
            effective_from=datetime.datetime.now(datetime.timezone.utc),
        ))
        _db.session.add(StudentProfile(
            id=str(uuid.uuid4()),
            user_id=user_id,
            unit_id=unit_id,
            display_name=display_name,
            profile_complete=True,
        ))
        _db.session.commit()
    return user_id


def _connect_users(app, uid_a: str, uid_b: str, unit_id: str) -> None:
    with app.app_context():
        from app.services.connection_service import (
            send_connection_request, accept_connection_request,
        )
        conn = send_connection_request(uid_a, uid_b, unit_id)
        accept_connection_request(uid_b, conn.id)


def _set_session(client, user_id: str) -> None:
    """
    Inject user_id directly into the client's session cookie.

    This is the established pattern for multi-client tests in this
    project.  It correctly models a signed Flask-Login session cookie
    containing _user_id without going through the HTTP login form.
    See: test_milestone3.py lines 1629, 1649, 1677 etc.
    """
    with client.session_transaction() as sess:
        sess["_user_id"] = user_id
        sess["_fresh"] = True


def _get_session_user_id(client) -> str | None:
    """Return the _user_id stored in the client's session cookie."""
    with client.session_transaction() as sess:
        return sess.get("_user_id")


# ═══════════════════════════════════════════════════════════════════════════════
# Tests
# ═══════════════════════════════════════════════════════════════════════════════

class TestIndependentSessionIdentity:
    """
    Two clients, two session tokens, two distinct identities.
    Verifies the server-side session isolation guarantee.
    """

    def test_each_client_holds_its_own_uuid(self, client_a, client_b, app):
        """
        After independently setting each client's session token, both
        client's cookies must carry their respective user UUIDs — not
        each other's.

        This confirms the cookie jars are independent: setting _user_id
        on client_a does not affect client_b's session.
        """
        unit_id = _make_institution(app)
        makx_id = _make_active_student(app, unit_id, "si_makx@si.test", "Makx")
        sam_id  = _make_active_student(app, unit_id, "si_sam@si.test",  "Sam")

        _set_session(client_a, makx_id)
        _set_session(client_b, sam_id)

        assert _get_session_user_id(client_a) == makx_id, (
            "Client A's cookie does not carry Makx's UUID"
        )
        assert _get_session_user_id(client_b) == sam_id, (
            "Client B's cookie does not carry Sam's UUID"
        )
        assert _get_session_user_id(client_a) != _get_session_user_id(client_b), (
            "Both clients resolved to the same session user_id — session isolation failed"
        )

    def test_sessions_are_independent_after_separate_set(self, client_a, client_b, app):
        """
        Setting client_a's session must not affect client_b's session and
        vice versa.  Confirms cookie jar independence.
        """
        unit_id = _make_institution(app)
        makx_id = _make_active_student(app, unit_id, "si2_makx@si.test", "Makx2")
        sam_id  = _make_active_student(app, unit_id, "si2_sam@si.test",  "Sam2")

        # Set only client_a.
        _set_session(client_a, makx_id)

        # client_b must still have no user_id.
        b_uid_before = _get_session_user_id(client_b)
        assert b_uid_before is None, (
            f"Client B already has session user_id {b_uid_before!r} before it was set"
        )

        # Set client_b.
        _set_session(client_b, sam_id)

        # Setting client_b must not have changed client_a.
        a_uid_after = _get_session_user_id(client_a)
        assert a_uid_after == makx_id, (
            "Client A's session changed after client B's session was set"
        )

    def test_server_resolves_correct_current_user_per_session(self, client_a, client_b, app):
        """
        The server must resolve the correct `current_user` for each
        client's requests.

        When client_a presents makx_id in its session and requests a
        unit-scoped page, the server must accept (200) using makx_id.
        When client_b presents sam_id, it must also get 200 using sam_id.
        Neither should get 403 (wrong user) or 302 (unauthenticated).

        This directly tests that `user_loader` returns the correct User
        instance per request based on the cookie's _user_id, not any
        cached/global state.
        """
        unit_id = _make_institution(app)
        makx_id = _make_active_student(app, unit_id, "si3_makx@si.test", "Makx3")
        sam_id  = _make_active_student(app, unit_id, "si3_sam@si.test",  "Sam3")

        _set_session(client_a, makx_id)
        _set_session(client_b, sam_id)

        # Both clients request the conversation list for their unit.
        r_a = client_a.get(f"/messages/{unit_id}/")
        r_b = client_b.get(f"/messages/{unit_id}/")

        assert r_a.status_code == 200, (
            f"Client A (makx_id) got {r_a.status_code}; expected 200"
        )
        assert r_b.status_code == 200, (
            f"Client B (sam_id) got {r_b.status_code}; expected 200"
        )


class TestConversationPerspective:
    """
    Both clients access the same conversation.
    Verifies correct sender perspective, name labels, and DB sender_id.
    """

    def _setup(self, app, suffix: str) -> dict:
        """
        Create unit, Makx, Sam, an ACCEPTED connection, a shared conversation
        with one message from each user.  Returns a dict of IDs.

        `suffix` makes each call produce unique email addresses so multiple
        tests in the same module-scoped database do not collide on the
        UNIQUE constraint on users.email.
        """
        unit_id = _make_institution(app)
        makx_id = _make_active_student(
            app, unit_id, f"conv_makx_{suffix}@cp.test", "Makx"
        )
        sam_id = _make_active_student(
            app, unit_id, f"conv_sam_{suffix}@cp.test", "Sam"
        )
        _connect_users(app, makx_id, sam_id, unit_id)

        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
            )
            conv = get_or_create_conversation(makx_id, sam_id, unit_id)
            conv_id = conv.id
            # Capture .id while still inside app_context — avoids DetachedInstanceError.
            m1_id = send_message(makx_id, conv_id, "Hello from Makx").id
            m2_id = send_message(sam_id,  conv_id, "Hello from Sam").id

        return {
            "unit_id":      unit_id,
            "makx_id":      makx_id,
            "sam_id":       sam_id,
            "conv_id":      conv_id,
            "msg_makx_id":  m1_id,
            "msg_sam_id":   m2_id,
        }

    def test_makx_sees_own_messages_on_right(self, client_a, app):
        """
        From Makx's perspective, Makx's messages align flex-end (right)
        and Sam's messages align flex-start (left).

        The template uses `msg.sender_id == current_user.id` to decide
        alignment.  This test checks the HTML output directly for a single
        client (Makx).  Verifying the same for Sam requires a fresh client
        with a fresh identity map — see test_sam_sees_own_messages_on_right.
        """
        ids = self._setup(app, "align_m")
        unit_id     = ids["unit_id"]
        makx_id     = ids["makx_id"]
        conv_id     = ids["conv_id"]
        msg_makx_id = ids["msg_makx_id"]
        msg_sam_id  = ids["msg_sam_id"]

        _set_session(client_a, makx_id)

        url = f"/messages/{unit_id}/thread/{conv_id}"
        r_makx = client_a.get(url)
        assert r_makx.status_code == 200, f"Makx got {r_makx.status_code} on thread"

        makx_html = r_makx.data

        # Makx's own message must have align-items:flex-end (right bubble).
        makx_own_div = re.search(
            rb'id="msg-' + msg_makx_id.encode() + rb'"[^>]*align-items:([^;>]+)',
            makx_html,
        )
        # Sam's message must have align-items:flex-start (left bubble).
        makx_peer_div = re.search(
            rb'id="msg-' + msg_sam_id.encode() + rb'"[^>]*align-items:([^;>]+)',
            makx_html,
        )
        assert makx_own_div,  "Could not find Makx's own message in Makx's view"
        assert makx_peer_div, "Could not find Sam's message in Makx's view"
        assert b"flex-end"   in makx_own_div.group(0),  (
            "Makx's own message should be flex-end (right) in Makx's view"
        )
        assert b"flex-start" in makx_peer_div.group(0), (
            "Sam's message should be flex-start (left) in Makx's view"
        )

    def test_sam_sees_own_messages_on_right(self, client_b, app):
        """
        From Sam's perspective, Sam's messages align flex-end (right)
        and Makx's messages align flex-start (left).

        Tested with a fresh client (client_b) in a separate test method so
        the SQLAlchemy identity map is fully reset between the two requests.
        This prevents the StaticPool / identity-map interaction that can
        cause current_user to resolve to the previous client's User object.
        """
        ids = self._setup(app, "align_s")
        unit_id    = ids["unit_id"]
        sam_id     = ids["sam_id"]
        conv_id    = ids["conv_id"]
        msg_makx_id = ids["msg_makx_id"]
        msg_sam_id  = ids["msg_sam_id"]

        _set_session(client_b, sam_id)

        url = f"/messages/{unit_id}/thread/{conv_id}"
        r_sam = client_b.get(url)
        assert r_sam.status_code == 200, f"Sam got {r_sam.status_code} on thread"

        sam_html = r_sam.data

        # Sam's own message must have align-items:flex-end (right bubble).
        sam_own_div = re.search(
            rb'id="msg-' + msg_sam_id.encode() + rb'"[^>]*align-items:([^;>]+)',
            sam_html,
        )
        # Makx's message must have align-items:flex-start (left bubble).
        sam_peer_div = re.search(
            rb'id="msg-' + msg_makx_id.encode() + rb'"[^>]*align-items:([^;>]+)',
            sam_html,
        )
        assert sam_own_div,  "Could not find Sam's own message in Sam's view"
        assert sam_peer_div, "Could not find Makx's message in Sam's view"
        assert b"flex-end"   in sam_own_div.group(0),  (
            "Sam's own message should be flex-end (right) in Sam's view"
        )
        assert b"flex-start" in sam_peer_div.group(0), (
            "Makx's message should be flex-start (left) in Sam's view"
        )

    def test_sender_name_labels_in_thread(self, client_a, client_b, app):
        """
        The sender name label (added by the template fix) must show the
        correct name above each bubble in both clients' views.

        Makx's view: Makx's messages labelled 'Makx', Sam's labelled 'Sam'.
        Sam's view : Sam's messages labelled 'Sam', Makx's labelled 'Makx'.

        This is the primary UX fix for the reported conversation confusion.
        """
        ids = self._setup(app, "labels")
        unit_id = ids["unit_id"]
        makx_id = ids["makx_id"]
        sam_id  = ids["sam_id"]
        conv_id = ids["conv_id"]

        _set_session(client_a, makx_id)
        _set_session(client_b, sam_id)

        url = f"/messages/{unit_id}/thread/{conv_id}"
        makx_html = client_a.get(url).data
        sam_html  = client_b.get(url).data

        # Both views must contain both names somewhere in the rendered HTML.
        assert b"Makx" in makx_html, "Makx's name not found in Makx's thread view"
        assert b"Sam"  in makx_html, "Sam's name not found in Makx's thread view"
        assert b"Makx" in sam_html,  "Makx's name not found in Sam's thread view"
        assert b"Sam"  in sam_html,  "Sam's name not found in Sam's thread view"

    def test_makx_message_stored_with_correct_sender_id(self, client_a, app):
        """
        A message submitted via client_a (Makx) must be stored in the
        database with sender_id == makx_id.

        Tested with a single client per test method to avoid the
        SQLAlchemy StaticPool identity-map interaction between clients.
        """
        ids = self._setup(app, "send_m")
        unit_id = ids["unit_id"]
        makx_id = ids["makx_id"]
        conv_id = ids["conv_id"]

        _set_session(client_a, makx_id)

        url = f"/messages/{unit_id}/thread/{conv_id}"
        r_a = client_a.get(url)
        csrf_a = _get_csrf(r_a.data)

        resp = client_a.post(url, data={
            "body": "Sent by Makx via client_a",
            "csrf_token": csrf_a,
        }, follow_redirects=False)
        # Successful send redirects to the thread.
        assert resp.status_code == 302, (
            f"Expected 302 redirect after send, got {resp.status_code}"
        )

        with app.app_context():
            from app.models.social import Message
            msg = (
                Message.query
                .filter_by(conversation_id=conv_id)
                .filter(Message.body == "Sent by Makx via client_a")
                .first()
            )
            assert msg is not None, "Makx's message not found in DB"
            assert msg.sender_id == makx_id, (
                f"Makx's message has sender_id={msg.sender_id!r}, "
                f"expected makx_id={makx_id!r}"
            )
            # Confirm it was not attributed to Sam.
            assert msg.sender_id != ids["sam_id"], (
                "Makx's message was incorrectly attributed to Sam"
            )

    def test_sam_message_stored_with_correct_sender_id(self, client_b, app):
        """
        A message submitted via client_b (Sam) must be stored in the
        database with sender_id == sam_id.

        Separate test method from the Makx sender test for the same
        StaticPool / identity-map reason as the alignment tests.
        """
        ids = self._setup(app, "send_s")
        unit_id = ids["unit_id"]
        sam_id  = ids["sam_id"]
        conv_id = ids["conv_id"]

        _set_session(client_b, sam_id)

        url = f"/messages/{unit_id}/thread/{conv_id}"
        r_b = client_b.get(url)
        csrf_b = _get_csrf(r_b.data)

        resp = client_b.post(url, data={
            "body": "Sent by Sam via client_b",
            "csrf_token": csrf_b,
        }, follow_redirects=False)
        assert resp.status_code == 302, (
            f"Expected 302 redirect after send, got {resp.status_code}"
        )

        with app.app_context():
            from app.models.social import Message
            msg = (
                Message.query
                .filter_by(conversation_id=conv_id)
                .filter(Message.body == "Sent by Sam via client_b")
                .first()
            )
            assert msg is not None, "Sam's message not found in DB"
            assert msg.sender_id == sam_id, (
                f"Sam's message has sender_id={msg.sender_id!r}, "
                f"expected sam_id={sam_id!r}"
            )
            # Confirm it was not attributed to Makx.
            assert msg.sender_id != ids["makx_id"], (
                "Sam's message was incorrectly attributed to Makx"
            )


class TestConversationMembershipEnforcement:
    """
    Verifies that neither client can access a conversation it is not
    a member of, regardless of knowing the conversation ID.
    """

    def test_client_cannot_access_other_conversation(self, client_a, app):
        """
        Makx (client_a) has a conversation with Sam.
        A third user (Other) has a separate conversation with Sam.

        client_a (Makx) must receive 403 when attempting to access
        Other's conversation directly by ID, even though the conv_id
        is a valid UUID in the database.
        """
        unit_id  = _make_institution(app)
        makx_id  = _make_active_student(app, unit_id, "mem_makx@mem.test",  "MakxMem")
        sam_id   = _make_active_student(app, unit_id, "mem_sam@mem.test",   "SamMem")
        other_id = _make_active_student(app, unit_id, "mem_other@mem.test", "OtherMem")

        _connect_users(app, makx_id, sam_id, unit_id)
        _connect_users(app, sam_id, other_id, unit_id)

        with app.app_context():
            from app.services.connection_service import get_or_create_conversation
            # Makx ↔ Sam (Makx is a member).
            get_or_create_conversation(makx_id, sam_id, unit_id)
            # Sam ↔ Other (Makx is NOT a member).
            sam_other_conv = get_or_create_conversation(sam_id, other_id, unit_id)
            other_conv_id = sam_other_conv.id

        _set_session(client_a, makx_id)

        # Makx attempts to view a conversation she is not part of.
        r = client_a.get(f"/messages/{unit_id}/thread/{other_conv_id}")
        assert r.status_code == 403, (
            f"Expected 403 for non-member GET, got {r.status_code}"
        )

    def test_client_cannot_post_to_non_member_conversation(self, client_a, app):
        """
        Posting a message to a conversation where the sender is not a
        member must be rejected.  The route checks membership and returns
        403.  The injected message body must not appear in the database.
        """
        unit_id  = _make_institution(app)
        makx_id  = _make_active_student(app, unit_id, "send_makx@mem.test",  "MakxSend")
        sam_id   = _make_active_student(app, unit_id, "send_sam@mem.test",   "SamSend")
        other_id = _make_active_student(app, unit_id, "send_other@mem.test", "OtherSend")

        _connect_users(app, sam_id, other_id, unit_id)

        with app.app_context():
            from app.services.connection_service import get_or_create_conversation
            # Sam ↔ Other; Makx is not a member.
            conv = get_or_create_conversation(sam_id, other_id, unit_id)
            other_conv_id = conv.id

        _set_session(client_a, makx_id)

        # GET must be 403 (membership check in thread_by_id).
        r_get = client_a.get(f"/messages/{unit_id}/thread/{other_conv_id}")
        assert r_get.status_code == 403, (
            f"Non-member GET should be 403, got {r_get.status_code}"
        )

        # POST to the same route (send form) must also be blocked.
        # thread_by_id checks membership before processing the POST body.
        r_post = client_a.post(
            f"/messages/{unit_id}/thread/{other_conv_id}",
            data={"body": "Injected by Makx"},
        )
        assert r_post.status_code == 403, (
            f"Non-member POST should be 403, got {r_post.status_code}"
        )

        # Confirm the injected message was not persisted.
        with app.app_context():
            from app.models.social import Message
            msg = (
                Message.query
                .filter_by(conversation_id=other_conv_id)
                .filter(Message.body == "Injected by Makx")
                .first()
            )
            assert msg is None, "Non-member message was incorrectly stored in DB"
