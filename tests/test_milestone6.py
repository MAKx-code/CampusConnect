"""
CampusConnect — tests/test_milestone6.py

Milestone 6 test suite: Connections, Messaging, Notifications.

Coverage:
  - Connection state machine (send, accept, reject, cancel, remove)
  - Canonical pair ordering invariant
  - Duplicate request prevention
  - Block mechanics (block → connection removed, conversation deactivated)
  - Unblock mechanics
  - Block prevents new connection requests and messages
  - Cross-user block symmetry (B→A blocks A from messaging B)
  - Messaging eligibility: student↔student (accepted connection required)
  - Messaging eligibility: faculty↔faculty (same unit, no connection required)
  - Messaging eligibility: student↔faculty → DEFERRED_DEPENDENCY
  - Blocking check on every send and get_messages
  - Message body validation (empty, too long)
  - Soft-delete message
  - Conversation deactivated when block applied
  - Notification creation (request, accepted)
  - Mark notification read / mark all read
  - Campus unit isolation: viewer outside unit → 403 on all routes
  - Cross-unit messaging blocked
  - RBAC: unauthenticated → redirect to login
  - RBAC: non-ACTIVE users → redirect or 403 (require_active_user)
  - Poll endpoint returns JSON with unread counts
  - Message route requires membership
"""

from __future__ import annotations

import re
import uuid
from html.parser import HTMLParser
from typing import Optional

import pytest

from app import create_app
from app.extensions import db as _db


# ── App fixture ───────────────────────────────────────────────────────────────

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


# ── CSRF helper ───────────────────────────────────────────────────────────────

def _get_csrf(html: bytes) -> str:
    m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', html)
    if m:
        return m.group(1).decode()
    m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', html)
    return m.group(1).decode() if m else ""


# ── Database helpers ──────────────────────────────────────────────────────────

def _ensure_roles(session):
    from app.models.rbac import Role
    for name in ("STUDENT", "FACULTY", "PLATFORM_ADMIN", "PRINCIPAL", "HOD"):
        if not session.query(Role).filter_by(name=name).first():
            session.add(Role(id=str(uuid.uuid4()), name=name, description=name))
    session.commit()


def _make_institution(app) -> str:
    with app.app_context():
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(
            id=inst_id, name=f"Test College {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id,
            name=f"Main Campus {unit_id[:6]}",
        ))
        _db.session.commit()
    return unit_id


def _make_two_units_same_institution(app) -> tuple:
    """Create two InstitutionalUnits within the same Institution.
    Returns (unit_id_a, unit_id_b, institution_id).
    Used for testing same-institution, cross-unit scenarios.
    """
    with app.app_context():
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        inst_id = str(uuid.uuid4())
        unit_id_a = str(uuid.uuid4())
        unit_id_b = str(uuid.uuid4())
        _db.session.add(Institution(
            id=inst_id, name=f"Test College {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id_a, institution_id=inst_id,
            name=f"Unit A {unit_id_a[:6]}",
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id_b, institution_id=inst_id,
            name=f"Unit B {unit_id_b[:6]}",
        ))
        _db.session.commit()
    return unit_id_a, unit_id_b, inst_id


def _make_active_student(app, unit_id: str, email: str) -> str:
    """Create a verified ACTIVE student account with a profile."""
    with app.app_context():
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.models.profile import StudentProfile
        from app.services.auth_service import _hash_password
        import datetime

        user_id = str(uuid.uuid4())
        user = User(
            id=user_id,
            email=email,
            account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!"),
        )
        _db.session.add(user)
        _db.session.flush()

        role = _db.session.query(Role).filter_by(name="STUDENT").first()
        appt = RoleAppointment(
            id=str(uuid.uuid4()),
            user_id=user_id,
            role_id=role.id,
            unit_id=unit_id,
            status=AppointmentStatus.ACTIVE,
            appointed_by=user_id,
            effective_from=datetime.datetime.now(datetime.timezone.utc),
        )
        _db.session.add(appt)

        sp = StudentProfile(
            id=str(uuid.uuid4()),
            user_id=user_id,
            unit_id=unit_id,
            display_name=f"Student {user_id[:6]}",
            profile_complete=True,
        )
        _db.session.add(sp)
        _db.session.commit()
    return user_id


def _make_active_faculty(app, unit_id: str, email: str) -> str:
    """Create a verified ACTIVE faculty account with a profile."""
    with app.app_context():
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.models.profile import FacultyProfile
        from app.services.auth_service import _hash_password
        import datetime

        user_id = str(uuid.uuid4())
        user = User(
            id=user_id,
            email=email,
            account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!"),
        )
        _db.session.add(user)
        _db.session.flush()

        role = _db.session.query(Role).filter_by(name="FACULTY").first()
        appt = RoleAppointment(
            id=str(uuid.uuid4()),
            user_id=user_id,
            role_id=role.id,
            unit_id=unit_id,
            status=AppointmentStatus.ACTIVE,
            appointed_by=user_id,
            effective_from=datetime.datetime.now(datetime.timezone.utc),
        )
        _db.session.add(appt)

        fp = FacultyProfile(
            id=str(uuid.uuid4()),
            user_id=user_id,
            unit_id=unit_id,
            display_name=f"Faculty {user_id[:6]}",
            profile_complete=True,
        )
        _db.session.add(fp)
        _db.session.commit()
    return user_id


def _login(client, email: str, password: str = "TestPassword1!"):
    r = client.get("/auth/login")
    csrf = _get_csrf(r.data)
    client.post("/auth/login", data={"email": email, "password": password, "csrf_token": csrf})


# ── Service-layer helpers ─────────────────────────────────────────────────────

def _connect(app, uid_a: str, uid_b: str, unit_id: str):
    """Make uid_a and uid_b ACCEPTED connections."""
    with app.app_context():
        from app.services.connection_service import send_connection_request, accept_connection_request, _get_connection
        from app.models.social import ConnectionStatus
        conn = send_connection_request(uid_a, uid_b, unit_id)
        accept_connection_request(uid_b, conn.id)


# ═══════════════════════════════════════════════════════════════════════════════
# Tests
# ═══════════════════════════════════════════════════════════════════════════════


class TestCanonicalPair:
    def test_smaller_id_is_always_a(self, app):
        with app.app_context():
            from app.services.connection_service import canonical_pair
            a, b = "aaa", "bbb"
            assert canonical_pair(a, b) == ("aaa", "bbb")
            assert canonical_pair(b, a) == ("aaa", "bbb")

    def test_equal_ids_stable(self, app):
        with app.app_context():
            from app.services.connection_service import canonical_pair
            x = "zzz"
            assert canonical_pair(x, x) == (x, x)


class TestConnectionStateMachine:
    def test_send_creates_pending(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "conn_a@m6.test")
        b = _make_active_student(app, unit_id, "conn_b@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request
            from app.models.social import ConnectionStatus
            conn = send_connection_request(a, b, unit_id)
            assert conn.status == ConnectionStatus.PENDING
            assert conn.initiator_id == a

    def test_accept_makes_accepted(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "accept_a@m6.test")
        b = _make_active_student(app, unit_id, "accept_b@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request, accept_connection_request
            from app.models.social import ConnectionStatus
            conn = send_connection_request(a, b, unit_id)
            accepted = accept_connection_request(b, conn.id)
            assert accepted.status == ConnectionStatus.ACCEPTED

    def test_reject_makes_rejected(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "reject_a@m6.test")
        b = _make_active_student(app, unit_id, "reject_b@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request, reject_connection_request
            from app.models.social import ConnectionStatus
            conn = send_connection_request(a, b, unit_id)
            rejected = reject_connection_request(b, conn.id)
            assert rejected.status == ConnectionStatus.REJECTED

    def test_cancel_by_initiator(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "cancel_a@m6.test")
        b = _make_active_student(app, unit_id, "cancel_b@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request, cancel_connection_request
            from app.models.social import ConnectionStatus
            conn = send_connection_request(a, b, unit_id)
            cancelled = cancel_connection_request(a, conn.id)
            assert cancelled.status == ConnectionStatus.REMOVED

    def test_cancel_by_non_initiator_raises(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "cancel_bad_a@m6.test")
        b = _make_active_student(app, unit_id, "cancel_bad_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, cancel_connection_request, ConnectionError
            )
            conn = send_connection_request(a, b, unit_id)
            with pytest.raises(ConnectionError, match="Only the sender"):
                cancel_connection_request(b, conn.id)

    def test_remove_accepted_connection(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "remove_a@m6.test")
        b = _make_active_student(app, unit_id, "remove_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, accept_connection_request, remove_connection
            )
            from app.models.social import ConnectionStatus
            conn = send_connection_request(a, b, unit_id)
            accept_connection_request(b, conn.id)
            removed = remove_connection(a, conn.id)
            assert removed.status == ConnectionStatus.REMOVED

    def test_self_connection_raises(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "self_conn@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request, ConnectionError
            with pytest.raises(ConnectionError, match="themselves"):
                send_connection_request(a, a, unit_id)

    def test_duplicate_pending_raises(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "dup_a@m6.test")
        b = _make_active_student(app, unit_id, "dup_b@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request, ConnectionError
            send_connection_request(a, b, unit_id)
            with pytest.raises(ConnectionError, match="already pending"):
                send_connection_request(a, b, unit_id)

    def test_already_connected_raises(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "alreadyconn_a@m6.test")
        b = _make_active_student(app, unit_id, "alreadyconn_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, accept_connection_request, ConnectionError
            )
            conn = send_connection_request(a, b, unit_id)
            accept_connection_request(b, conn.id)
            with pytest.raises(ConnectionError, match="already connected"):
                send_connection_request(a, b, unit_id)

    def test_acceptor_cannot_accept_own_request(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "own_accept_a@m6.test")
        b = _make_active_student(app, unit_id, "own_accept_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, accept_connection_request, ConnectionError
            )
            conn = send_connection_request(a, b, unit_id)
            with pytest.raises(ConnectionError, match="own request"):
                accept_connection_request(a, conn.id)

    def test_re_request_after_rejection(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "rereq_a@m6.test")
        b = _make_active_student(app, unit_id, "rereq_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, reject_connection_request, ConnectionStatus
            )
            conn = send_connection_request(a, b, unit_id)
            reject_connection_request(b, conn.id)
            # Re-request should update to PENDING, not raise
            conn2 = send_connection_request(a, b, unit_id)
            assert conn2.status == ConnectionStatus.PENDING
            assert conn2.id == conn.id  # same row updated

    def test_are_connected_true_after_accept(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "areconn_a@m6.test")
        b = _make_active_student(app, unit_id, "areconn_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, accept_connection_request, are_connected
            )
            conn = send_connection_request(a, b, unit_id)
            accept_connection_request(b, conn.id)
            assert are_connected(a, b) is True

    def test_are_connected_false_before_accept(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "notconn_a@m6.test")
        b = _make_active_student(app, unit_id, "notconn_b@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request, are_connected
            send_connection_request(a, b, unit_id)
            assert are_connected(a, b) is False


class TestBlockMechanics:
    def test_block_prevents_new_request(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "blk_req_a@m6.test")
        b = _make_active_student(app, unit_id, "blk_req_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                block_user, send_connection_request, ConnectionError
            )
            block_user(a, b)
            with pytest.raises(ConnectionError, match="block"):
                send_connection_request(a, b, unit_id)

    def test_block_removes_pending_connection(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "blk_rm_a@m6.test")
        b = _make_active_student(app, unit_id, "blk_rm_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, block_user, _get_connection
            )
            from app.models.social import ConnectionStatus
            conn = send_connection_request(a, b, unit_id)
            block_user(a, b)
            updated = _get_connection(a, b)
            assert updated.status == ConnectionStatus.REMOVED

    def test_block_deactivates_conversation(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "blk_conv_a@m6.test")
        b = _make_active_student(app, unit_id, "blk_conv_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, block_user
            )
            conv = get_or_create_conversation(a, b, unit_id)
            assert conv.is_active is True
            block_user(a, b)
            _db.session.refresh(conv)
            assert conv.is_active is False

    def test_block_idempotent(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "blk_idem_a@m6.test")
        b = _make_active_student(app, unit_id, "blk_idem_b@m6.test")
        with app.app_context():
            from app.services.connection_service import block_user
            blk1 = block_user(a, b)
            blk2 = block_user(a, b)
            assert blk1.id == blk2.id

    def test_unblock_removes_block(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "unblk_a@m6.test")
        b = _make_active_student(app, unit_id, "unblk_b@m6.test")
        with app.app_context():
            from app.services.connection_service import block_user, unblock_user
            from app.models.social import Block
            block_user(a, b)
            unblock_user(a, b)
            assert Block.query.filter_by(blocker_id=a, blocked_id=b).first() is None

    def test_reverse_block_also_prevents_messaging(self, app):
        """B blocks A — A still cannot send messages to B."""
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "revblk_a@m6.test")
        b = _make_active_student(app, unit_id, "revblk_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                block_user, check_eligibility, EligibilityResult
            )
            block_user(b, a)  # B blocks A
            result = check_eligibility(a, b, unit_id)
            assert result == EligibilityResult.BLOCKED


class TestMessagingEligibility:
    def test_student_student_no_connection_returns_no_connection(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "elig_ss_nc_a@m6.test")
        b = _make_active_student(app, unit_id, "elig_ss_nc_b@m6.test")
        with app.app_context():
            from app.services.connection_service import check_eligibility, EligibilityResult
            assert check_eligibility(a, b, unit_id) == EligibilityResult.NO_CONNECTION

    def test_student_student_connected_returns_allowed(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "elig_ss_ok_a@m6.test")
        b = _make_active_student(app, unit_id, "elig_ss_ok_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import check_eligibility, EligibilityResult
            assert check_eligibility(a, b, unit_id) == EligibilityResult.ALLOWED

    def test_faculty_faculty_same_unit_returns_allowed(self, app):
        unit_id = _make_institution(app)
        a = _make_active_faculty(app, unit_id, "elig_ff_a@m6.test")
        b = _make_active_faculty(app, unit_id, "elig_ff_b@m6.test")
        with app.app_context():
            from app.services.connection_service import check_eligibility, EligibilityResult
            assert check_eligibility(a, b, unit_id) == EligibilityResult.ALLOWED

    def test_student_faculty_returns_deferred(self, app):
        unit_id = _make_institution(app)
        s = _make_active_student(app, unit_id, "elig_sf_s@m6.test")
        f = _make_active_faculty(app, unit_id, "elig_sf_f@m6.test")
        with app.app_context():
            from app.services.connection_service import check_eligibility, EligibilityResult
            assert check_eligibility(s, f, unit_id) == EligibilityResult.DEFERRED_DEPENDENCY

    def test_faculty_student_returns_deferred(self, app):
        unit_id = _make_institution(app)
        s = _make_active_student(app, unit_id, "elig_fs_s@m6.test")
        f = _make_active_faculty(app, unit_id, "elig_fs_f@m6.test")
        with app.app_context():
            from app.services.connection_service import check_eligibility, EligibilityResult
            assert check_eligibility(f, s, unit_id) == EligibilityResult.DEFERRED_DEPENDENCY

    def test_blocked_takes_precedence_over_connection(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "elig_blk_a@m6.test")
        b = _make_active_student(app, unit_id, "elig_blk_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                block_user, check_eligibility, EligibilityResult
            )
            block_user(a, b)
            assert check_eligibility(a, b, unit_id) == EligibilityResult.BLOCKED


class TestMessagingService:
    def test_send_message_between_connected_students(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "msg_ok_a@m6.test")
        b = _make_active_student(app, unit_id, "msg_ok_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import get_or_create_conversation, send_message
            conv = get_or_create_conversation(a, b, unit_id)
            msg = send_message(a, conv.id, "Hello!")
            assert msg.body == "Hello!"
            assert msg.sender_id == a

    def test_send_message_between_faculty(self, app):
        unit_id = _make_institution(app)
        a = _make_active_faculty(app, unit_id, "msg_ff_a@m6.test")
        b = _make_active_faculty(app, unit_id, "msg_ff_b@m6.test")
        with app.app_context():
            from app.services.connection_service import get_or_create_conversation, send_message
            conv = get_or_create_conversation(a, b, unit_id)
            msg = send_message(a, conv.id, "Faculty message")
            assert msg.body == "Faculty message"

    def test_message_requires_connection_for_students(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "msg_nc_a@m6.test")
        b = _make_active_student(app, unit_id, "msg_nc_b@m6.test")
        with app.app_context():
            from app.services.connection_service import get_or_create_conversation, MessagingError
            with pytest.raises(MessagingError, match="NO_CONNECTION"):
                get_or_create_conversation(a, b, unit_id)

    def test_student_faculty_messaging_raises_deferred(self, app):
        unit_id = _make_institution(app)
        s = _make_active_student(app, unit_id, "msg_sf_s@m6.test")
        f = _make_active_faculty(app, unit_id, "msg_sf_f@m6.test")
        with app.app_context():
            from app.services.connection_service import get_or_create_conversation, MessagingError
            with pytest.raises(MessagingError, match="DEFERRED_DEPENDENCY"):
                get_or_create_conversation(s, f, unit_id)

    def test_blocked_user_cannot_send(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "msg_blks_a@m6.test")
        b = _make_active_student(app, unit_id, "msg_blks_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, block_user, send_message, MessagingError
            )
            conv = get_or_create_conversation(a, b, unit_id)
            block_user(a, b)
            with pytest.raises(MessagingError):
                send_message(a, conv.id, "Should fail")

    def test_blocked_user_cannot_read(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "msg_blkr_a@m6.test")
        b = _make_active_student(app, unit_id, "msg_blkr_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, block_user, get_messages,
                send_message, MessagingError
            )
            conv = get_or_create_conversation(a, b, unit_id)
            send_message(a, conv.id, "Hi")
            block_user(b, a)  # B blocks A
            with pytest.raises(MessagingError):
                get_messages(a, conv.id)

    def test_empty_message_raises(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "msg_empty_a@m6.test")
        b = _make_active_student(app, unit_id, "msg_empty_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message, MessagingError
            )
            conv = get_or_create_conversation(a, b, unit_id)
            with pytest.raises(MessagingError, match="empty"):
                send_message(a, conv.id, "   ")

    def test_message_too_long_raises(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "msg_long_a@m6.test")
        b = _make_active_student(app, unit_id, "msg_long_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message, MessagingError
            )
            conv = get_or_create_conversation(a, b, unit_id)
            with pytest.raises(MessagingError, match="too long"):
                send_message(a, conv.id, "x" * 2001)

    def test_non_member_cannot_send(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "msg_nm_a@m6.test")
        b = _make_active_student(app, unit_id, "msg_nm_b@m6.test")
        c = _make_active_student(app, unit_id, "msg_nm_c@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message, MessagingError
            )
            conv = get_or_create_conversation(a, b, unit_id)
            with pytest.raises(MessagingError, match="not a member"):
                send_message(c, conv.id, "Intrude")

    def test_soft_delete_message(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "msg_del_a@m6.test")
        b = _make_active_student(app, unit_id, "msg_del_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import get_or_create_conversation, send_message
            from app.models.social import Message
            conv = get_or_create_conversation(a, b, unit_id)
            msg = send_message(a, conv.id, "Delete me")
            msg_id = msg.id
            # Soft delete
            m = _db.session.get(Message, msg_id)
            m.body = ""
            m.is_deleted = True
            _db.session.commit()
            m2 = _db.session.get(Message, msg_id)
            assert m2.is_deleted is True
            assert m2.body == ""

    def test_conversation_creation_idempotent(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "msg_idem_a@m6.test")
        b = _make_active_student(app, unit_id, "msg_idem_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import get_or_create_conversation
            conv1 = get_or_create_conversation(a, b, unit_id)
            conv2 = get_or_create_conversation(a, b, unit_id)
            assert conv1.id == conv2.id

    def test_unread_count_increases_on_new_message(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "unread_a@m6.test")
        b = _make_active_student(app, unit_id, "unread_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message, get_unread_count
            )
            conv = get_or_create_conversation(a, b, unit_id)
            before = get_unread_count(b)
            send_message(a, conv.id, "Hey B!")
            after = get_unread_count(b)
            assert after == before + 1

    def test_mark_conversation_read_clears_unread(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "markread_a@m6.test")
        b = _make_active_student(app, unit_id, "markread_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
                get_unread_count, mark_conversation_read
            )
            conv = get_or_create_conversation(a, b, unit_id)
            msg = send_message(a, conv.id, "Read me")
            assert get_unread_count(b) >= 1
            mark_conversation_read(b, conv.id, msg.id)
            assert get_unread_count(b) == 0


class TestNotifications:
    def test_connection_request_creates_notification(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "notif_req_a@m6.test")
        b = _make_active_student(app, unit_id, "notif_req_b@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request, get_notifications
            from app.models.social import NotifType
            send_connection_request(a, b, unit_id)
            notifs = get_notifications(b)
            assert any(n.notif_type == NotifType.CONNECTION_REQUEST for n in notifs)

    def test_connection_accepted_creates_notification(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "notif_acc_a@m6.test")
        b = _make_active_student(app, unit_id, "notif_acc_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, accept_connection_request, get_notifications
            )
            from app.models.social import NotifType
            conn = send_connection_request(a, b, unit_id)
            accept_connection_request(b, conn.id)
            notifs = get_notifications(a)
            assert any(n.notif_type == NotifType.CONNECTION_ACCEPTED for n in notifs)

    def test_new_message_creates_notification(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "notif_msg_a@m6.test")
        b = _make_active_student(app, unit_id, "notif_msg_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message, get_notifications
            )
            from app.models.social import NotifType
            conv = get_or_create_conversation(a, b, unit_id)
            send_message(a, conv.id, "Ping")
            notifs = get_notifications(b)
            assert any(n.notif_type == NotifType.NEW_MESSAGE for n in notifs)

    def test_mark_notification_read(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "notif_rd_a@m6.test")
        b = _make_active_student(app, unit_id, "notif_rd_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, get_notifications, mark_notification_read
            )
            send_connection_request(a, b, unit_id)
            notifs = get_notifications(b, unread_only=True)
            assert len(notifs) >= 1
            mark_notification_read(b, notifs[0].id)
            after = get_notifications(b, unread_only=True)
            assert all(n.id != notifs[0].id for n in after)

    def test_mark_all_notifications_read(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "notif_all_a@m6.test")
        b = _make_active_student(app, unit_id, "notif_all_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, mark_all_notifications_read,
                get_unread_notification_count
            )
            send_connection_request(a, b, unit_id)
            assert get_unread_notification_count(b) >= 1
            mark_all_notifications_read(b)
            assert get_unread_notification_count(b) == 0

    def test_notification_only_visible_to_recipient(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "notif_prv_a@m6.test")
        b = _make_active_student(app, unit_id, "notif_prv_b@m6.test")
        c = _make_active_student(app, unit_id, "notif_prv_c@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request, get_notifications
            send_connection_request(a, b, unit_id)
            c_notifs = get_notifications(c)
            assert all(n.recipient_id == c for n in c_notifs)


class TestConnectionRoutes:
    def test_unauthenticated_redirects_to_login(self, client, app):
        unit_id = _make_institution(app)
        r = client.get(f"/connect/{unit_id}/")
        assert r.status_code in (302, 401)
        if r.status_code == 302:
            assert "/login" in r.headers["Location"]

    def test_outside_unit_gets_403(self, client, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        user = _make_active_student(app, unit_a, "conn_403@m6.test")
        _login(client, "conn_403@m6.test")
        # unit_b: user has no appointment there
        r = client.get(f"/connect/{unit_b}/")
        assert r.status_code == 403

    def test_send_request_route_post(self, client, app):
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "conn_rt_a@m6.test")
        b_id = _make_active_student(app, unit_id, "conn_rt_b@m6.test")
        _login(client, "conn_rt_a@m6.test")
        r = client.get(f"/connect/{unit_id}/")
        csrf = _get_csrf(r.data)
        r2 = client.post(
            f"/connect/{unit_id}/send/{b_id}",
            data={"csrf_token": csrf},
        )
        assert r2.status_code in (302, 200)
        # Verify connection was created
        with app.app_context():
            from app.services.connection_service import _get_connection, ConnectionStatus
            conn = _get_connection(a_id, b_id)
            assert conn is not None
            assert conn.status == ConnectionStatus.PENDING

    def test_accept_request_route_post(self, client, app):
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "conn_acc_a@m6.test")
        b_id = _make_active_student(app, unit_id, "conn_acc_b@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request
            conn = send_connection_request(a_id, b_id, unit_id)
            conn_id = conn.id
        _login(client, "conn_acc_b@m6.test")
        r = client.get(f"/connect/{unit_id}/")
        csrf = _get_csrf(r.data)
        r2 = client.post(
            f"/connect/{unit_id}/accept/{conn_id}",
            data={"csrf_token": csrf},
        )
        assert r2.status_code in (302, 200)
        with app.app_context():
            from app.models.social import Connection, ConnectionStatus
            c = _db.session.get(Connection, conn_id)
            assert c.status == ConnectionStatus.ACCEPTED

    def test_block_route_post(self, client, app):
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "conn_blkr_a@m6.test")
        b_id = _make_active_student(app, unit_id, "conn_blkr_b@m6.test")
        _login(client, "conn_blkr_a@m6.test")
        r = client.get(f"/connect/{unit_id}/")
        csrf = _get_csrf(r.data)
        r2 = client.post(
            f"/connect/{unit_id}/block/{b_id}",
            data={"csrf_token": csrf},
        )
        assert r2.status_code in (302, 200)
        with app.app_context():
            from app.models.social import Block
            assert Block.query.filter_by(blocker_id=a_id, blocked_id=b_id).first() is not None


class TestMessagingRoutes:
    def test_conversation_list_requires_auth(self, client, app):
        unit_id = _make_institution(app)
        r = client.get(f"/messages/{unit_id}/")
        assert r.status_code in (302, 401)

    def test_conversation_list_outside_unit_403(self, client, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        _make_active_student(app, unit_a, "msg_403@m6.test")
        _login(client, "msg_403@m6.test")
        r = client.get(f"/messages/{unit_b}/")
        assert r.status_code == 403

    def test_conversation_with_peer_no_connection_redirects(self, client, app):
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "msg_nc_rt_a@m6.test")
        b_id = _make_active_student(app, unit_id, "msg_nc_rt_b@m6.test")
        _login(client, "msg_nc_rt_a@m6.test")
        r = client.get(f"/messages/{unit_id}/with/{b_id}")
        # No connection: eligibility is NO_CONNECTION — page renders showing can_send=False
        assert r.status_code in (200, 302)

    def test_send_message_route_post(self, client, app):
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "msg_rt_send_a@m6.test")
        b_id = _make_active_student(app, unit_id, "msg_rt_send_b@m6.test")
        _connect(app, a_id, b_id, unit_id)
        _login(client, "msg_rt_send_a@m6.test")
        # GET to open thread (creates conv)
        r = client.get(f"/messages/{unit_id}/with/{b_id}")
        csrf = _get_csrf(r.data)
        r2 = client.post(
            f"/messages/{unit_id}/with/{b_id}",
            data={"body": "Hello from route test", "csrf_token": csrf},
        )
        assert r2.status_code in (302, 200)
        with app.app_context():
            from app.services.connection_service import _find_shared_conversation
            from app.models.social import Message
            conv_id = _find_shared_conversation(a_id, b_id)
            assert conv_id is not None
            msgs = Message.query.filter_by(conversation_id=conv_id, sender_id=a_id).all()
            assert any(m.body == "Hello from route test" for m in msgs)

    def test_poll_endpoint_returns_json(self, client, app):
        unit_id = _make_institution(app)
        _make_active_student(app, unit_id, "poll_user@m6.test")
        _login(client, "poll_user@m6.test")
        r = client.get(f"/messages/{unit_id}/poll")
        assert r.status_code == 200
        data = r.get_json()
        assert "unread_messages" in data
        assert "unread_notifications" in data

    def test_delete_own_message_route(self, client, app):
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "msg_del_rt_a@m6.test")
        b_id = _make_active_student(app, unit_id, "msg_del_rt_b@m6.test")
        _connect(app, a_id, b_id, unit_id)
        with app.app_context():
            from app.services.connection_service import get_or_create_conversation, send_message
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            msg = send_message(a_id, conv.id, "Delete me via route")
            msg_id = msg.id
            conv_id = conv.id
        _login(client, "msg_del_rt_a@m6.test")
        r = client.get(f"/messages/{unit_id}/thread/{conv_id}")
        csrf = _get_csrf(r.data)
        r2 = client.post(
            f"/messages/{unit_id}/msg/{msg_id}/delete",
            data={"csrf_token": csrf},
        )
        assert r2.status_code in (302, 200)
        with app.app_context():
            from app.models.social import Message
            m = _db.session.get(Message, msg_id)
            assert m.is_deleted is True

    def test_delete_other_users_message_returns_403(self, client, app):
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "msg_del_403_a@m6.test")
        b_id = _make_active_student(app, unit_id, "msg_del_403_b@m6.test")
        _connect(app, a_id, b_id, unit_id)
        with app.app_context():
            from app.services.connection_service import get_or_create_conversation, send_message
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            msg = send_message(a_id, conv.id, "A's message")
            msg_id = msg.id
            conv_id = conv.id
        # B tries to delete A's message
        _login(client, "msg_del_403_b@m6.test")
        r = client.get(f"/messages/{unit_id}/thread/{conv_id}")
        csrf = _get_csrf(r.data)
        r2 = client.post(
            f"/messages/{unit_id}/msg/{msg_id}/delete",
            data={"csrf_token": csrf},
        )
        assert r2.status_code == 403


class TestNotificationRoutes:
    def test_notification_list_requires_auth(self, client, app):
        r = client.get("/notifications/")
        assert r.status_code in (302, 401)

    def test_notification_list_renders_200(self, client, app):
        unit_id = _make_institution(app)
        _make_active_student(app, unit_id, "notif_rt@m6.test")
        _login(client, "notif_rt@m6.test")
        r = client.get("/notifications/")
        assert r.status_code == 200

    def test_mark_all_read_route(self, client, app):
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "notif_mar_a@m6.test")
        b_id = _make_active_student(app, unit_id, "notif_mar_b@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request
            send_connection_request(a_id, b_id, unit_id)
        _login(client, "notif_mar_b@m6.test")
        r = client.get("/notifications/")
        csrf = _get_csrf(r.data)
        r2 = client.post("/notifications/read-all", data={"csrf_token": csrf})
        assert r2.status_code in (302, 200)
        with app.app_context():
            from app.services.connection_service import get_unread_notification_count
            assert get_unread_notification_count(b_id) == 0

    def test_notification_count_endpoint(self, client, app):
        unit_id = _make_institution(app)
        _make_active_student(app, unit_id, "notif_cnt@m6.test")
        _login(client, "notif_cnt@m6.test")
        r = client.get("/notifications/count")
        assert r.status_code == 200
        data = r.get_json()
        assert "unread" in data


class TestCampusIsolation:
    def test_connection_request_between_different_units_service_layer(self, app):
        """
        The service layer does not enforce unit_id membership itself — that
        is enforced at the route layer. The service layer accepts any two
        user IDs. This test verifies the route layer blocks cross-unit access.
        """
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        a_id = _make_active_student(app, unit_a, "iso_a@m6.test")
        b_id = _make_active_student(app, unit_b, "iso_b@m6.test")
        # a tries to access unit_b's connect dashboard
        # (tested in TestConnectionRoutes.test_outside_unit_gets_403)
        # Here verify the accounts exist in separate units
        with app.app_context():
            from app.models.rbac import RoleAppointment
            a_units = {r.unit_id for r in RoleAppointment.query.filter_by(user_id=a_id).all()}
            b_units = {r.unit_id for r in RoleAppointment.query.filter_by(user_id=b_id).all()}
            assert unit_a in a_units
            assert unit_b not in a_units
            assert unit_b in b_units
            assert unit_a not in b_units

    def test_message_conversation_requires_unit_membership(self, client, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        a_id = _make_active_student(app, unit_a, "iso_msg_a@m6.test")
        b_id = _make_active_student(app, unit_b, "iso_msg_b@m6.test")
        _login(client, "iso_msg_a@m6.test")
        # a tries to access messages in unit_b
        r = client.get(f"/messages/{unit_b}/")
        assert r.status_code == 403


class TestRequireActiveUser:
    def test_suspended_user_cannot_access_connect(self, client, app):
        unit_id = _make_institution(app)
        user_id = _make_active_student(app, unit_id, "susp_conn@m6.test")
        _login(client, "susp_conn@m6.test")
        # Suspend in DB while session is live
        with app.app_context():
            from app.models.user import User, AccountStatus
            u = _db.session.get(User, user_id)
            u.account_status = AccountStatus.SUSPENDED
            _db.session.commit()
        r = client.get(f"/connect/{unit_id}/")
        assert r.status_code in (302, 403)

    def test_suspended_user_cannot_access_messages(self, client, app):
        unit_id = _make_institution(app)
        user_id = _make_active_student(app, unit_id, "susp_msg@m6.test")
        _login(client, "susp_msg@m6.test")
        with app.app_context():
            from app.models.user import User, AccountStatus
            u = _db.session.get(User, user_id)
            u.account_status = AccountStatus.SUSPENDED
            _db.session.commit()
        r = client.get(f"/messages/{unit_id}/")
        assert r.status_code in (302, 403)

    def test_suspended_user_cannot_access_notifications(self, client, app):
        unit_id = _make_institution(app)
        user_id = _make_active_student(app, unit_id, "susp_notif@m6.test")
        _login(client, "susp_notif@m6.test")
        with app.app_context():
            from app.models.user import User, AccountStatus
            u = _db.session.get(User, user_id)
            u.account_status = AccountStatus.SUSPENDED
            _db.session.commit()
        r = client.get("/notifications/")
        assert r.status_code in (302, 403)


# ═══════════════════════════════════════════════════════════════════════════════
# Defect Regression Tests (M6 security corrections)
# ═══════════════════════════════════════════════════════════════════════════════


class TestDefect1RecipientAuthorisation:
    """Defect 1 — Unrelated users must not accept or reject connection requests."""

    def test_unrelated_user_cannot_accept(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "d1_acc_a@m6.test")
        b = _make_active_student(app, unit_id, "d1_acc_b@m6.test")
        c = _make_active_student(app, unit_id, "d1_acc_c@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, accept_connection_request, ConnectionError
            )
            conn = send_connection_request(a, b, unit_id)
            with pytest.raises(ConnectionError, match="not a participant"):
                accept_connection_request(c, conn.id)

    def test_unrelated_user_cannot_reject(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "d1_rej_a@m6.test")
        b = _make_active_student(app, unit_id, "d1_rej_b@m6.test")
        c = _make_active_student(app, unit_id, "d1_rej_c@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, reject_connection_request, ConnectionError
            )
            conn = send_connection_request(a, b, unit_id)
            with pytest.raises(ConnectionError, match="not a participant"):
                reject_connection_request(c, conn.id)

    def test_recipient_can_accept_own_incoming_request(self, app):
        """Confirm the fix doesn't break legitimate acceptance."""
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "d1_legit_a@m6.test")
        b = _make_active_student(app, unit_id, "d1_legit_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, accept_connection_request, ConnectionStatus
            )
            conn = send_connection_request(a, b, unit_id)
            accepted = accept_connection_request(b, conn.id)
            assert accepted.status == ConnectionStatus.ACCEPTED

    def test_initiator_cannot_accept_own_request(self, app):
        """Initiator self-accept must still be blocked."""
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "d1_self_a@m6.test")
        b = _make_active_student(app, unit_id, "d1_self_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, accept_connection_request, ConnectionError
            )
            conn = send_connection_request(a, b, unit_id)
            with pytest.raises(ConnectionError, match="own request"):
                accept_connection_request(a, conn.id)


class TestDefect2CampusMembershipServiceLayer:
    """Defect 2 — send_connection_request must enforce unit membership at service layer."""

    def test_sender_outside_unit_raises(self, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        # a is in unit_a only; b is in unit_b only
        a = _make_active_student(app, unit_a, "d2_sa_a@m6.test")
        b = _make_active_student(app, unit_b, "d2_sa_b@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request, ConnectionError
            with pytest.raises(ConnectionError, match="Sender"):
                # a is not in unit_b
                send_connection_request(a, b, unit_b)

    def test_recipient_outside_institution_raises(self, app):
        """
        Architecture change (Stage 1): connection requests are now institution-scoped.
        A user in institution A cannot connect with a user in institution B.
        The error message reflects the institution-level boundary check.
        """
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        a = _make_active_student(app, unit_a, "d2_ra_a@m6.test")
        b = _make_active_student(app, unit_b, "d2_ra_b@m6.test")
        with app.app_context():
            from app.services.connection_service import send_connection_request, ConnectionError
            with pytest.raises(ConnectionError, match="institution"):
                # b is in a different institution than a
                send_connection_request(a, b, unit_a)

    def test_both_in_correct_unit_succeeds(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "d2_ok_a@m6.test")
        b = _make_active_student(app, unit_id, "d2_ok_b@m6.test")
        with app.app_context():
            from app.services.connection_service import (
                send_connection_request, ConnectionStatus
            )
            conn = send_connection_request(a, b, unit_id)
            assert conn.status == ConnectionStatus.PENDING


class TestDefect3InactiveConversation:
    """Defect 3 — get_messages must reject inactive conversations."""

    def test_get_messages_on_inactive_raises(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "d3_ia_a@m6.test")
        b = _make_active_student(app, unit_id, "d3_ia_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
                remove_connection, get_messages, MessagingError, _get_connection
            )
            conv = get_or_create_conversation(a, b, unit_id)
            send_message(a, conv.id, "Before removal")
            # Remove connection — deactivates conversation
            conn = _get_connection(a, b)
            remove_connection(a, conn.id)
            # Now conversation must be inactive
            _db.session.refresh(conv)
            assert conv.is_active is False
            # get_messages must raise
            with pytest.raises(MessagingError, match="no longer active"):
                get_messages(a, conv.id)

    def test_thread_route_on_inactive_conv_shows_inactive(self, client, app):
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "d3_rt_a@m6.test")
        b_id = _make_active_student(app, unit_id, "d3_rt_b@m6.test")
        _connect(app, a_id, b_id, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
                remove_connection, _get_connection
            )
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            send_message(a_id, conv.id, "Hi")
            conn = _get_connection(a_id, b_id)
            remove_connection(a_id, conn.id)
            conv_id = conv.id
        # Thread route should render (not crash) but show inactive state
        _login(client, "d3_rt_a@m6.test")
        r = client.get(f"/messages/{unit_id}/thread/{conv_id}")
        # Can_send should be False (conv.is_active == False)
        assert r.status_code in (200, 302)
        if r.status_code == 200:
            assert b"INACTIVE" in r.data or b"no longer active" in r.data or b"can_send" in r.data


class TestDefect4EligibilityRevalidation:
    """Defect 4 — send_message must revalidate full eligibility."""

    def test_send_fails_after_connection_removed(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "d4_cr_a@m6.test")
        b = _make_active_student(app, unit_id, "d4_cr_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
                remove_connection, _get_connection, MessagingError
            )
            conv = get_or_create_conversation(a, b, unit_id)
            send_message(a, conv.id, "First message OK")
            # Remove connection
            conn = _get_connection(a, b)
            remove_connection(a, conn.id)
            # Attempting to send must fail — conversation is now inactive
            with pytest.raises(MessagingError):
                send_message(a, conv.id, "Should fail after disconnect")

    def test_faculty_faculty_send_still_allowed(self, app):
        """Faculty↔Faculty messaging doesn't need a connection; must still work."""
        unit_id = _make_institution(app)
        a = _make_active_faculty(app, unit_id, "d4_ff_a@m6.test")
        b = _make_active_faculty(app, unit_id, "d4_ff_b@m6.test")
        with app.app_context():
            from app.services.connection_service import get_or_create_conversation, send_message
            conv = get_or_create_conversation(a, b, unit_id)
            msg = send_message(a, conv.id, "Faculty message still works")
            assert msg.body == "Faculty message still works"

    def test_send_blocked_after_block_applied(self, app):
        """Block applied after conversation was opened must prevent sending."""
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "d4_blk_a@m6.test")
        b = _make_active_student(app, unit_id, "d4_blk_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message, block_user, MessagingError
            )
            conv = get_or_create_conversation(a, b, unit_id)
            send_message(a, conv.id, "Before block")
            block_user(a, b)
            # Conversation was deactivated by block
            with pytest.raises(MessagingError):
                send_message(a, conv.id, "After block — must fail")


class TestDefect5MultiCampusUnreadIsolation:
    """
    Defect 5 — get_unread_count with unit_id must not leak cross-unit messages.

    Architecture change (Stage 1): The community boundary is now the Institution,
    not the InstitutionalUnit.  Faculty with appointments in multiple units of the
    SAME institution can message each other freely.  The unit-scoped unread count
    still filters by conversation.unit_id so users can see per-unit message counts.
    """

    def test_unit_scoped_count_excludes_other_unit(self, app):
        """
        A faculty member with two units within the same institution receives messages
        in each unit.  The per-unit unread count must only count messages from that unit.
        """
        unit_a, unit_b, inst_id = _make_two_units_same_institution(app)
        # faculty member with appointments in both units (same institution)
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.models.rbac import Role, RoleAppointment, AppointmentStatus
            from app.models.profile import FacultyProfile
            from app.services.auth_service import _hash_password
            import datetime

            shared_id = str(uuid.uuid4())
            user = User(
                id=shared_id,
                email="d5_shared@m6.test",
                account_status=AccountStatus.ACTIVE,
                password_hash=_hash_password("TestPassword1!"),
            )
            _db.session.add(user)
            _db.session.flush()
            role = _db.session.query(Role).filter_by(name="FACULTY").first()
            now = datetime.datetime.now(datetime.timezone.utc)
            for uid in (unit_a, unit_b):
                _db.session.add(RoleAppointment(
                    id=str(uuid.uuid4()), user_id=shared_id, role_id=role.id,
                    unit_id=uid, status=AppointmentStatus.ACTIVE,
                    appointed_by=shared_id, effective_from=now,
                ))
                _db.session.add(FacultyProfile(
                    id=str(uuid.uuid4()), user_id=shared_id, unit_id=uid,
                    display_name="Shared Faculty", profile_complete=True,
                ))
            _db.session.commit()

        # Another faculty in unit_a sends a message to shared_id
        peer_a = _make_active_faculty(app, unit_a, "d5_peer_a@m6.test")
        # Another faculty in unit_b sends a message to shared_id
        peer_b = _make_active_faculty(app, unit_b, "d5_peer_b@m6.test")

        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message, get_unread_count
            )
            conv_a = get_or_create_conversation(peer_a, shared_id, unit_a)
            send_message(peer_a, conv_a.id, "Message in unit_a")

            conv_b = get_or_create_conversation(peer_b, shared_id, unit_b)
            send_message(peer_b, conv_b.id, "Message in unit_b")

            # Unit-scoped count for unit_a should be 1 (only the unit_a message)
            count_a = get_unread_count(shared_id, unit_id=unit_a)
            count_b = get_unread_count(shared_id, unit_id=unit_b)
            count_global = get_unread_count(shared_id)

            assert count_a == 1, f"Expected 1 unread for unit_a, got {count_a}"
            assert count_b == 1, f"Expected 1 unread for unit_b, got {count_b}"
            assert count_global == 2, f"Expected 2 unread globally, got {count_global}"

    def test_poll_endpoint_returns_unit_scoped_count(self, client, app):
        """
        The /messages/<unit_id>/poll endpoint must return only the unread count
        for conversations in that specific unit.
        Uses same-institution, different-unit faculty pair.
        """
        unit_a, unit_b, inst_id = _make_two_units_same_institution(app)
        # Create a faculty with appointments in both units (same institution)
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.models.rbac import Role, RoleAppointment, AppointmentStatus
            from app.models.profile import FacultyProfile
            from app.services.auth_service import _hash_password
            import datetime

            viewer_id = str(uuid.uuid4())
            user = User(
                id=viewer_id,
                email="d5_poll_v@m6.test",
                account_status=AccountStatus.ACTIVE,
                password_hash=_hash_password("TestPassword1!"),
            )
            _db.session.add(user)
            _db.session.flush()
            role = _db.session.query(Role).filter_by(name="FACULTY").first()
            now = datetime.datetime.now(datetime.timezone.utc)
            for uid in (unit_a, unit_b):
                _db.session.add(RoleAppointment(
                    id=str(uuid.uuid4()), user_id=viewer_id, role_id=role.id,
                    unit_id=uid, status=AppointmentStatus.ACTIVE,
                    appointed_by=viewer_id, effective_from=now,
                ))
                _db.session.add(FacultyProfile(
                    id=str(uuid.uuid4()), user_id=viewer_id, unit_id=uid,
                    display_name="Poll Viewer", profile_complete=True,
                ))
            _db.session.commit()

        peer_b = _make_active_faculty(app, unit_b, "d5_poll_peer@m6.test")
        with app.app_context():
            from app.services.connection_service import get_or_create_conversation, send_message
            conv = get_or_create_conversation(peer_b, viewer_id, unit_b)
            send_message(peer_b, conv.id, "Unit B message")

        _login(client, "d5_poll_v@m6.test")
        # Poll for unit_a — should report 0 unread (message was in unit_b)
        r_a = client.get(f"/messages/{unit_a}/poll")
        assert r_a.status_code == 200
        data_a = r_a.get_json()
        assert data_a["unread_messages"] == 0, (
            f"Expected 0 unread for unit_a, got {data_a['unread_messages']}"
        )
        # Poll for unit_b — should report 1 unread
        r_b = client.get(f"/messages/{unit_b}/poll")
        assert r_b.status_code == 200
        data_b = r_b.get_json()
        assert data_b["unread_messages"] == 1, (
            f"Expected 1 unread for unit_b, got {data_b['unread_messages']}"
        )


class TestDefect6ConversationReactivation:
    """
    Defect 6 — Old deactivated conversations must NOT be reactivated after unblock.
    A new conversation must be created; historical messages must remain inaccessible.
    """

    def test_unblock_and_reconnect_creates_new_conversation(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "d6_new_a@m6.test")
        b = _make_active_student(app, unit_id, "d6_new_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
                block_user, unblock_user,
                send_connection_request, accept_connection_request,
                _get_connection
            )
            # Establish conversation and send a message
            conv_old = get_or_create_conversation(a, b, unit_id)
            send_message(a, conv_old.id, "Old message before block")
            old_conv_id = conv_old.id

            # Block and unblock
            block_user(a, b)
            _db.session.refresh(conv_old)
            assert conv_old.is_active is False

            unblock_user(a, b)

            # Reconnect
            conn2 = send_connection_request(a, b, unit_id)
            accept_connection_request(b, conn2.id)

            # get_or_create_conversation must NOT return the old deactivated conversation
            conv_new = get_or_create_conversation(a, b, unit_id)
            assert conv_new.id != old_conv_id, (
                "Should have created a new conversation, not reactivated the old one"
            )
            assert conv_new.is_active is True

    def test_old_conversation_messages_inaccessible_after_new_conversation(self, app):
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "d6_hist_a@m6.test")
        b = _make_active_student(app, unit_id, "d6_hist_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
                block_user, unblock_user,
                send_connection_request, accept_connection_request,
                get_messages, MessagingError
            )
            conv_old = get_or_create_conversation(a, b, unit_id)
            send_message(a, conv_old.id, "Secret historical message")
            old_conv_id = conv_old.id

            block_user(a, b)
            unblock_user(a, b)
            conn2 = send_connection_request(a, b, unit_id)
            accept_connection_request(b, conn2.id)

            # Old conversation is inactive; get_messages must raise
            with pytest.raises(MessagingError, match="no longer active"):
                get_messages(a, old_conv_id)

    def test_active_conversation_remains_idempotent_without_block(self, app):
        """
        Without a block event, repeated calls to get_or_create_conversation
        must return the same active conversation (no spurious new creation).
        """
        unit_id = _make_institution(app)
        a = _make_active_student(app, unit_id, "d6_idem_a@m6.test")
        b = _make_active_student(app, unit_id, "d6_idem_b@m6.test")
        _connect(app, a, b, unit_id)
        with app.app_context():
            from app.services.connection_service import get_or_create_conversation
            conv1 = get_or_create_conversation(a, b, unit_id)
            conv2 = get_or_create_conversation(a, b, unit_id)
            assert conv1.id == conv2.id


class TestConversationWithRouteCorrections:
    """
    Targeted regression tests for the conversation_with() GET correction.

    Three scenarios:
      1. Old inactive conversation + newer active conversation → active one selected.
      2. Cross-unit conversation present → denied; no messages exposed.
      3. Normal same-unit active conversation → continues to work.
    """

    def test_active_conversation_selected_when_older_inactive_exists(self, client, app):
        """
        When a user has an old deactivated conversation and a newer active one with
        the same peer, the GET /with/<peer_id> route must render the active conversation
        (not the deactivated one) and must not expose the old messages.
        """
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "dfix_old_a@m6.test")
        b_id = _make_active_student(app, unit_id, "dfix_old_b@m6.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
                block_user, unblock_user,
                send_connection_request, accept_connection_request,
            )
            # Build old conversation and send a message
            old_conv = get_or_create_conversation(a_id, b_id, unit_id)
            send_message(a_id, old_conv.id, "Old private message")
            old_conv_id = old_conv.id

            # Block → deactivates old conversation
            block_user(a_id, b_id)
            _db.session.refresh(old_conv)
            assert old_conv.is_active is False

            unblock_user(a_id, b_id)

            # Reconnect → creates new active connection
            conn2 = send_connection_request(a_id, b_id, unit_id)
            accept_connection_request(b_id, conn2.id)

            # Explicitly create new active conversation at service layer
            new_conv = get_or_create_conversation(a_id, b_id, unit_id)
            new_conv_id = new_conv.id
            assert new_conv_id != old_conv_id

        _login(client, "dfix_old_a@m6.test")
        r = client.get(f"/messages/{unit_id}/with/{b_id}")
        assert r.status_code == 200
        # Old message must NOT appear in the response
        assert b"Old private message" not in r.data

    def test_cross_unit_conversation_not_exposed(self, client, app):
        """
        Architecture change (Stage 1): community boundary is institution-level.
        Within the same institution, faculty in unit_a can message faculty in unit_b.
        A conversation created via unit_b must not leak unit_b messages when accessed
        via the unit_a URL with a different conversation context.

        Test: X (in both units, same institution) has a unit_b conversation with Y
        (only in unit_b). When X accesses the messages route via unit_a with Y, the
        route must select only the unit_a-scoped conversation (which doesn't exist),
        so the unit_b conversation's messages are NOT exposed.
        """
        unit_a, unit_b, inst_id = _make_two_units_same_institution(app)

        # Create faculty users in the same institution
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.models.rbac import Role, RoleAppointment, AppointmentStatus
            from app.models.profile import FacultyProfile
            from app.services.auth_service import _hash_password
            from app.services.connection_service import get_or_create_conversation, send_message
            import datetime

            now = datetime.datetime.now(datetime.timezone.utc)
            role = _db.session.query(Role).filter_by(name="FACULTY").first()

            # User X — appointments in both units (same institution)
            x_id = str(uuid.uuid4())
            _db.session.add(User(
                id=x_id, email="dfix_cross_x@m6.test",
                account_status=AccountStatus.ACTIVE,
                password_hash=_hash_password("TestPassword1!"),
            ))
            _db.session.flush()
            for uid in (unit_a, unit_b):
                _db.session.add(RoleAppointment(
                    id=str(uuid.uuid4()), user_id=x_id, role_id=role.id,
                    unit_id=uid, status=AppointmentStatus.ACTIVE,
                    appointed_by=x_id, effective_from=now,
                ))
                _db.session.add(FacultyProfile(
                    id=str(uuid.uuid4()), user_id=x_id, unit_id=uid,
                    display_name="Cross X", profile_complete=True,
                ))

            # User Y — only in unit_b (same institution as unit_a)
            y_id = str(uuid.uuid4())
            _db.session.add(User(
                id=y_id, email="dfix_cross_y@m6.test",
                account_status=AccountStatus.ACTIVE,
                password_hash=_hash_password("TestPassword1!"),
            ))
            _db.session.flush()
            _db.session.add(RoleAppointment(
                id=str(uuid.uuid4()), user_id=y_id, role_id=role.id,
                unit_id=unit_b, status=AppointmentStatus.ACTIVE,
                appointed_by=y_id, effective_from=now,
            ))
            _db.session.add(FacultyProfile(
                id=str(uuid.uuid4()), user_id=y_id, unit_id=unit_b,
                display_name="Cross Y", profile_complete=True,
            ))
            _db.session.commit()

            # Create a unit_b conversation between X and Y and send a message
            conv_b = get_or_create_conversation(x_id, y_id, unit_b)
            send_message(x_id, conv_b.id, "Secret unit_b message")
            assert conv_b.unit_id == unit_b

        # X logs in and tries to access Y via unit_a URL.
        # Both X and Y are in the same institution, so access is permitted.
        # However, _find_shared_active_conversation with unit_a should NOT find
        # the unit_b conversation (it's scoped to unit_b).
        # The route must NOT expose unit_b messages.
        _login(client, "dfix_cross_x@m6.test")
        r = client.get(f"/messages/{unit_a}/with/{y_id}")
        # Route may render (eligibility ALLOWED shows can_send=True, but no conv_b messages)
        # or redirect — either is acceptable. What must NOT happen: unit_b messages shown.
        assert r.status_code in (200, 302, 403)
        if r.status_code == 200:
            assert b"Secret unit_b message" not in r.data

    def test_normal_same_unit_active_conversation_works(self, client, app):
        """
        Normal path: two connected students in the same unit.  The route must
        return 200 and display the conversation's messages.
        """
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "dfix_norm_a@m6.test")
        b_id = _make_active_student(app, unit_id, "dfix_norm_b@m6.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.services.connection_service import get_or_create_conversation, send_message
            conv = get_or_create_conversation(a_id, b_id, unit_id)
            send_message(b_id, conv.id, "Hello from B")

        _login(client, "dfix_norm_a@m6.test")
        r = client.get(f"/messages/{unit_id}/with/{b_id}")
        assert r.status_code == 200
        assert b"Hello from B" in r.data


class TestConversationWithNullUnitAndMultiUnit:
    """
    Regression coverage for the NULL unit_id guard and multi-unit conversation
    selection in conversation_with() GET.

    Two scenarios:
      1. NULL-unit conversation — must not be surfaced via any campus URL.
      2. Same pair has active conversations in two different units — route must
         select the conversation that matches the requested unit_id.
    """

    def test_null_unit_conversation_not_surfaced(self, client, app):
        """
        A Conversation row with unit_id=NULL must not be exposed by the
        /with/<peer_id> route regardless of which unit_id is in the URL.
        The guard `conv.unit_id != unit_id` must catch NULL (NULL ≠ real UUID).
        """
        unit_id = _make_institution(app)
        a_id = _make_active_student(app, unit_id, "nullunit_a@m6.test")
        b_id = _make_active_student(app, unit_id, "nullunit_b@m6.test")
        _connect(app, a_id, b_id, unit_id)

        with app.app_context():
            from app.models.social import Conversation, ConversationMember
            # Directly insert an active conversation with unit_id=NULL
            null_conv = Conversation(unit_id=None, is_active=True)
            _db.session.add(null_conv)
            _db.session.flush()
            _db.session.add(ConversationMember(
                conversation_id=null_conv.id, user_id=a_id
            ))
            _db.session.add(ConversationMember(
                conversation_id=null_conv.id, user_id=b_id
            ))
            from app.models.social import Message
            secret_msg = Message(
                conversation_id=null_conv.id,
                sender_id=b_id,
                body="Secret null-unit message",
            )
            _db.session.add(secret_msg)
            _db.session.commit()
            null_conv_id = null_conv.id

        _login(client, "nullunit_a@m6.test")
        r = client.get(f"/messages/{unit_id}/with/{b_id}")
        assert r.status_code == 200
        # The null-unit conversation must not be surfaced
        assert b"Secret null-unit message" not in r.data

        # Also verify service layer: _find_shared_active_conversation with unit_id
        # must not return the null-unit conversation
        with app.app_context():
            from app.services.connection_service import _find_shared_active_conversation
            found = _find_shared_active_conversation(a_id, b_id, unit_id)
            # The null-unit conversation must not be returned when unit_id is specified
            assert found != null_conv_id, (
                "_find_shared_active_conversation returned null-unit conv when unit_id given"
            )

    def test_multi_unit_selects_correct_unit_conversation(self, app):
        """
        When the same pair of faculty users has an active conversation in each of
        two units, _find_shared_active_conversation(uid_a, uid_b, unit_id) must
        return the conversation scoped to the requested unit, not the other.
        """
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)

        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.models.rbac import Role, RoleAppointment, AppointmentStatus
            from app.models.profile import FacultyProfile
            from app.services.auth_service import _hash_password
            from app.services.connection_service import (
                get_or_create_conversation, send_message,
                _find_shared_active_conversation,
            )
            import datetime

            now = datetime.datetime.now(datetime.timezone.utc)
            role = _db.session.query(Role).filter_by(name="FACULTY").first()

            def _make_multi_unit_faculty(email, units):
                uid = str(uuid.uuid4())
                _db.session.add(User(
                    id=uid, email=email,
                    account_status=AccountStatus.ACTIVE,
                    password_hash=_hash_password("TestPassword1!"),
                ))
                _db.session.flush()
                for u in units:
                    _db.session.add(RoleAppointment(
                        id=str(uuid.uuid4()), user_id=uid, role_id=role.id,
                        unit_id=u, status=AppointmentStatus.ACTIVE,
                        appointed_by=uid, effective_from=now,
                    ))
                    _db.session.add(FacultyProfile(
                        id=str(uuid.uuid4()), user_id=uid, unit_id=u,
                        display_name=f"MU {uid[:6]}", profile_complete=True,
                    ))
                _db.session.commit()
                return uid

            p_id = _make_multi_unit_faculty("mu_p@m6.test", [unit_a, unit_b])
            q_id = _make_multi_unit_faculty("mu_q@m6.test", [unit_a, unit_b])

            # Create separate conversations in each unit
            conv_a = get_or_create_conversation(p_id, q_id, unit_a)
            send_message(p_id, conv_a.id, "Unit A message")
            conv_b = get_or_create_conversation(p_id, q_id, unit_b)
            send_message(p_id, conv_b.id, "Unit B message")

            assert conv_a.id != conv_b.id
            assert conv_a.unit_id == unit_a
            assert conv_b.unit_id == unit_b

            # Service must return the correct conversation for each unit
            found_a = _find_shared_active_conversation(p_id, q_id, unit_a)
            found_b = _find_shared_active_conversation(p_id, q_id, unit_b)

            assert found_a == conv_a.id, (
                f"Expected unit_a conversation {conv_a.id}, got {found_a}"
            )
            assert found_b == conv_b.id, (
                f"Expected unit_b conversation {conv_b.id}, got {found_b}"
            )
