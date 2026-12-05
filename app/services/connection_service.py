"""
CampusConnect — app/services/connection_service.py

Business logic for connections, blocks, and messaging eligibility.

Security invariants:
  - Social access (connections, messaging) uses institution-level checks:
    both users must belong to the same institution.
  - Block checks are performed server-side on every send, fetch, and open.
  - Canonical pair ordering (user_a < user_b) is enforced before every INSERT.
  - No function relies on the caller having pre-validated anything.

Architecture change (Stage 1):
  Connection requests and conversation creation now require both users to be
  in the same institution (not just the same unit).  The unit_id parameter is
  kept for backward compatibility but only used to validate the calling user's
  membership and to scope conversations.
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone
from typing import Optional, Tuple

from ..extensions import db
from ..models.social import (
    Connection, ConnectionStatus,
    Block,
    Conversation, ConversationMember, Message,
    Notification, NotifType,
)


# ── Errors ────────────────────────────────────────────────────────────────────

class ConnectionError(Exception):
    """Raised for invalid connection operations."""


class MessagingError(Exception):
    """Raised for ineligible or blocked messaging attempts."""


# ── Eligibility result ────────────────────────────────────────────────────────

class EligibilityResult(str, enum.Enum):
    ALLOWED              = "ALLOWED"
    BLOCKED              = "BLOCKED"           # a block exists in either direction
    NO_CONNECTION        = "NO_CONNECTION"     # student↔student: no ACCEPTED connection
    NOT_SAME_UNIT_STAFF  = "NOT_SAME_UNIT_STAFF"  # faculty↔faculty: no shared unit
    DEFERRED_DEPENDENCY  = "DEFERRED_DEPENDENCY"  # student↔faculty: M8 not yet enabled
    CROSS_ROLE_DENIED    = "CROSS_ROLE_DENIED" # mixed pair that isn't student↔student or faculty↔faculty


# ── Helpers ───────────────────────────────────────────────────────────────────

def canonical_pair(uid_a: str, uid_b: str) -> Tuple[str, str]:
    """Return (user_a_id, user_b_id) with user_a_id < user_b_id."""
    if uid_a < uid_b:
        return uid_a, uid_b
    return uid_b, uid_a


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_blocked(user_id_a: str, user_id_b: str) -> bool:
    """Return True if any block exists in either direction."""
    return db.session.query(
        db.session.query(Block).filter(
            ((Block.blocker_id == user_id_a) & (Block.blocked_id == user_id_b))
            | ((Block.blocker_id == user_id_b) & (Block.blocked_id == user_id_a))
        ).exists()
    ).scalar()


def _get_connection(uid_a: str, uid_b: str) -> Optional[Connection]:
    """Fetch the connection row (any status) for a canonical pair."""
    a, b = canonical_pair(uid_a, uid_b)
    return Connection.query.filter_by(user_a_id=a, user_b_id=b).first()


def _assert_different_users(uid_a: str, uid_b: str) -> None:
    if uid_a == uid_b:
        raise ConnectionError("A user cannot connect to themselves.")


# ── Block service ─────────────────────────────────────────────────────────────

def block_user(blocker_id: str, blocked_id: str) -> Block:
    """
    Block blocked_id from blocker_id's perspective.
    - Removes any existing connection between the two.
    - Deactivates any shared conversation.
    - Idempotent: returns the existing block if already blocked.
    """
    _assert_different_users(blocker_id, blocked_id)
    existing = Block.query.filter_by(
        blocker_id=blocker_id, blocked_id=blocked_id
    ).first()
    if existing:
        return existing

    block = Block(blocker_id=blocker_id, blocked_id=blocked_id)
    db.session.add(block)

    # Remove any existing connection
    conn = _get_connection(blocker_id, blocked_id)
    if conn and conn.status in (ConnectionStatus.PENDING, ConnectionStatus.ACCEPTED):
        conn.status = ConnectionStatus.REMOVED
        conn.responded_at = _now()

    # Deactivate shared conversations
    _deactivate_shared_conversations(blocker_id, blocked_id)

    db.session.commit()
    return block


def unblock_user(blocker_id: str, blocked_id: str) -> None:
    """Remove a block. Conversations remain deactivated; user must reconnect."""
    block = Block.query.filter_by(
        blocker_id=blocker_id, blocked_id=blocked_id
    ).first()
    if block:
        db.session.delete(block)
        db.session.commit()


def _deactivate_shared_conversations(uid_a: str, uid_b: str) -> None:
    """Mark any shared conversations as inactive."""
    member_a = db.session.query(ConversationMember.conversation_id).filter_by(
        user_id=uid_a
    ).subquery()
    member_b = db.session.query(ConversationMember.conversation_id).filter_by(
        user_id=uid_b
    ).subquery()
    shared_conv_ids = db.session.query(member_a.c.conversation_id).filter(
        member_a.c.conversation_id == member_b.c.conversation_id
    ).all()
    for (conv_id,) in shared_conv_ids:
        conv = db.session.get(Conversation, conv_id)
        if conv:
            conv.is_active = False


# ── Connection service ────────────────────────────────────────────────────────

def _assert_in_unit_service(user_id: str, unit_id: str, label: str = "User") -> None:
    """
    Raise ConnectionError if user_id has no active appointment in unit_id.
    Called from service-layer functions — independent of route-layer checks.
    Kept for backward compatibility and administrative scope checks.
    """
    from ..models.rbac import RoleAppointment, AppointmentStatus  # noqa: PLC0415
    now = _now()
    result = (
        db.session.query(RoleAppointment)
        .filter(
            RoleAppointment.user_id == user_id,
            RoleAppointment.unit_id == unit_id,
            RoleAppointment.status == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
        )
        .filter(
            (RoleAppointment.effective_until.is_(None))
            | (RoleAppointment.effective_until > now)
        )
        .first()
    )
    if result is None:
        raise ConnectionError(
            f"{label} does not have an active campus membership in this unit."
        )


def _assert_same_institution_service(user_id_a: str, user_id_b: str) -> None:
    """
    Raise ConnectionError if the two users are not in the same institution.
    Institution-level social boundary enforcement (Stage 1 architecture change).
    """
    from ..services.rbac_service import get_institution_id_for_user  # noqa: PLC0415
    inst_a = get_institution_id_for_user(user_id_a)
    inst_b = get_institution_id_for_user(user_id_b)
    if inst_a is None or inst_b is None or inst_a != inst_b:
        raise ConnectionError(
            "Cannot connect: both users must belong to the same institution."
        )


def send_connection_request(
    sender_id: str,
    recipient_id: str,
    unit_id: str,
    intro_message: Optional[str] = None,
) -> Connection:
    """
    Send a connection request from sender to recipient.

    Validates:
      - Different users.
      - No existing block in either direction.
      - Sender has an active appointment in unit_id (caller's context).
      - Both sender AND recipient belong to the same institution.
      - No existing PENDING or ACCEPTED connection.
    """
    _assert_different_users(sender_id, recipient_id)

    # Sender must have an active appointment in the calling unit context.
    _assert_in_unit_service(sender_id, unit_id, "Sender")

    # Institution-level boundary: both users must be in the same institution.
    _assert_same_institution_service(sender_id, recipient_id)

    if _is_blocked(sender_id, recipient_id):
        raise ConnectionError("Cannot send a request: a block exists.")

    existing = _get_connection(sender_id, recipient_id)
    if existing:
        if existing.status == ConnectionStatus.PENDING:
            raise ConnectionError("A connection request is already pending.")
        if existing.status == ConnectionStatus.ACCEPTED:
            raise ConnectionError("You are already connected.")
        # REJECTED or REMOVED — allow re-request by updating the row
        existing.status = ConnectionStatus.PENDING
        existing.initiator_id = sender_id
        existing.intro_message = _clean_intro(intro_message)
        existing.created_at = _now()
        existing.responded_at = None
        db.session.commit()
        _notify_connection_request(sender_id, recipient_id, existing.id)
        return existing

    a, b = canonical_pair(sender_id, recipient_id)
    conn = Connection(
        user_a_id=a,
        user_b_id=b,
        initiator_id=sender_id,
        status=ConnectionStatus.PENDING,
        intro_message=_clean_intro(intro_message),
        unit_id=unit_id,
    )
    db.session.add(conn)
    db.session.commit()
    _notify_connection_request(sender_id, recipient_id, conn.id)
    return conn


def accept_connection_request(recipient_id: str, connection_id: str) -> Connection:
    """
    Accept a pending connection request.

    recipient_id must be:
      - A participant in the connection (user_a_id or user_b_id).
      - NOT the initiator.

    An unrelated user who knows the connection UUID cannot accept.
    """
    conn = db.session.get(Connection, connection_id)
    if conn is None:
        raise ConnectionError("Connection request not found.")

    # Must be an actual participant in this connection
    if recipient_id not in (conn.user_a_id, conn.user_b_id):
        raise ConnectionError("You are not a participant in this connection request.")

    # Must not be the initiator
    if conn.initiator_id == recipient_id:
        raise ConnectionError("You cannot accept your own request.")

    if conn.status != ConnectionStatus.PENDING:
        raise ConnectionError(f"Request is not pending (status: {conn.status.value}).")

    conn.status = ConnectionStatus.ACCEPTED
    conn.responded_at = _now()
    db.session.commit()
    _notify_connection_accepted(recipient_id, conn.initiator_id, conn.id)
    return conn


def reject_connection_request(recipient_id: str, connection_id: str) -> Connection:
    """
    Reject a pending connection request (recipient rejects).

    recipient_id must be a participant and not the initiator.
    An unrelated user who knows the connection UUID cannot reject.
    """
    conn = db.session.get(Connection, connection_id)
    if conn is None:
        raise ConnectionError("Connection request not found.")

    # Must be an actual participant in this connection
    if recipient_id not in (conn.user_a_id, conn.user_b_id):
        raise ConnectionError("You are not a participant in this connection request.")

    if conn.initiator_id == recipient_id:
        raise ConnectionError("You cannot reject your own request.")

    if conn.status != ConnectionStatus.PENDING:
        raise ConnectionError(f"Request is not pending (status: {conn.status.value}).")

    conn.status = ConnectionStatus.REJECTED
    conn.responded_at = _now()
    db.session.commit()
    _notify_connection_rejected(recipient_id, conn.initiator_id, conn.id)
    return conn


def cancel_connection_request(sender_id: str, connection_id: str) -> Connection:
    """Cancel an outgoing PENDING request (initiator cancels)."""
    conn = db.session.get(Connection, connection_id)
    if conn is None:
        raise ConnectionError("Connection request not found.")
    if conn.initiator_id != sender_id:
        raise ConnectionError("Only the sender can cancel this request.")
    if conn.status != ConnectionStatus.PENDING:
        raise ConnectionError(f"Request is not pending (status: {conn.status.value}).")

    conn.status = ConnectionStatus.REMOVED
    conn.responded_at = _now()
    db.session.commit()
    return conn


def remove_connection(user_id: str, connection_id: str) -> Connection:
    """Remove an ACCEPTED connection."""
    conn = db.session.get(Connection, connection_id)
    if conn is None:
        raise ConnectionError("Connection not found.")
    if user_id not in (conn.user_a_id, conn.user_b_id):
        raise ConnectionError("You are not part of this connection.")
    if conn.status != ConnectionStatus.ACCEPTED:
        raise ConnectionError("Can only remove an accepted connection.")

    conn.status = ConnectionStatus.REMOVED
    conn.responded_at = _now()
    _deactivate_shared_conversations(conn.user_a_id, conn.user_b_id)
    db.session.commit()
    return conn


def get_connections(user_id: str, status: Optional[ConnectionStatus] = None):
    """Return Connection rows involving user_id, optionally filtered by status."""
    q = Connection.query.filter(
        (Connection.user_a_id == user_id) | (Connection.user_b_id == user_id)
    )
    if status is not None:
        q = q.filter(Connection.status == status)
    return q.order_by(Connection.created_at.desc()).all()


def get_incoming_requests(user_id: str):
    """Return PENDING requests where user_id is NOT the initiator."""
    return (
        Connection.query
        .filter(
            ((Connection.user_a_id == user_id) | (Connection.user_b_id == user_id)),
            Connection.status == ConnectionStatus.PENDING,
            Connection.initiator_id != user_id,
        )
        .order_by(Connection.created_at.desc())
        .all()
    )


def get_outgoing_requests(user_id: str):
    """Return PENDING requests where user_id IS the initiator."""
    return (
        Connection.query
        .filter(
            Connection.initiator_id == user_id,
            Connection.status == ConnectionStatus.PENDING,
        )
        .order_by(Connection.created_at.desc())
        .all()
    )


def are_connected(uid_a: str, uid_b: str) -> bool:
    """Return True if the two users have an ACCEPTED connection."""
    conn = _get_connection(uid_a, uid_b)
    return conn is not None and conn.status == ConnectionStatus.ACCEPTED


# ── Messaging eligibility ─────────────────────────────────────────────────────

def check_eligibility(
    sender_id: str,
    recipient_id: str,
    unit_id: str,
) -> EligibilityResult:
    """
    Determine whether sender_id may send a DM to recipient_id.

    Institution-level boundary (Stage 1):
      Both users must belong to the same institution.  Cross-institution
      messaging is never permitted regardless of roles.

    Rules:
      Student↔Student : ACCEPTED connection required.
      Faculty↔Faculty : both hold an active non-STUDENT role at any unit in
                        the same institution.
      Student↔Faculty : requires an accepted mentorship request.
      Any direction   : Any block → BLOCKED.
      Cross-institution: → BLOCKED.

    Role detection: a user is "faculty-type" if they hold an active non-STUDENT
    appointment in any unit of their institution.

    This function never raises; it returns an EligibilityResult enum value.
    """
    if sender_id == recipient_id:
        return EligibilityResult.BLOCKED  # messaging yourself is not supported

    # Block check takes precedence over everything
    if _is_blocked(sender_id, recipient_id):
        return EligibilityResult.BLOCKED

    # Institution-level boundary check
    from ..services.rbac_service import get_institution_id_for_user  # noqa: PLC0415
    inst_sender = get_institution_id_for_user(sender_id)
    inst_recipient = get_institution_id_for_user(recipient_id)
    if inst_sender is None or inst_recipient is None or inst_sender != inst_recipient:
        return EligibilityResult.BLOCKED

    sender_is_staff   = _has_non_student_role_institution(sender_id, inst_sender)
    recipient_is_staff = _has_non_student_role_institution(recipient_id, inst_recipient)

    if not sender_is_staff and not recipient_is_staff:
        # Student ↔ Student
        if are_connected(sender_id, recipient_id):
            return EligibilityResult.ALLOWED
        return EligibilityResult.NO_CONNECTION

    if sender_is_staff and recipient_is_staff:
        # Faculty ↔ Faculty (both have non-student roles in the same institution)
        return EligibilityResult.ALLOWED

    # Mixed student ↔ faculty — requires an accepted mentorship request (M8)
    # Determine which of the pair is the student and which is faculty
    if sender_is_staff:
        # sender is faculty, recipient is student
        student_id, faculty_id = recipient_id, sender_id
    else:
        # sender is student, recipient is faculty
        student_id, faculty_id = sender_id, recipient_id

    try:
        from ..services.mentorship_service import has_accepted_mentorship  # noqa: PLC0415
        if has_accepted_mentorship(student_id, faculty_id, unit_id):
            return EligibilityResult.ALLOWED
    except Exception:  # noqa: BLE001
        # If the mentorship model is unavailable (e.g. pre-M8 test), stay deferred
        pass

    return EligibilityResult.DEFERRED_DEPENDENCY


def _has_non_student_role(user_id: str, unit_id: str) -> bool:
    """
    Return True if user_id holds an active non-STUDENT role appointment in unit_id.
    Covers FACULTY, HOD, PRINCIPAL, PLATFORM_ADMIN.
    Kept for backward compatibility with legacy tests and unit-scoped checks.
    """
    from ..models.rbac import RoleAppointment, AppointmentStatus, Role  # noqa: PLC0415
    now = _now()
    result = (
        db.session.query(RoleAppointment)
        .join(Role, RoleAppointment.role_id == Role.id)
        .filter(
            RoleAppointment.user_id == user_id,
            RoleAppointment.unit_id == unit_id,
            RoleAppointment.status == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            Role.name != "STUDENT",
        )
        .filter(
            (RoleAppointment.effective_until.is_(None))
            | (RoleAppointment.effective_until > now)
        )
        .first()
    )
    return result is not None


def _has_non_student_role_institution(user_id: str, institution_id: str) -> bool:
    """
    Return True if user_id holds an active non-STUDENT role appointment in
    any unit belonging to institution_id.
    Institution-level version of _has_non_student_role (Stage 1).
    """
    from ..models.rbac import RoleAppointment, AppointmentStatus, Role  # noqa: PLC0415
    from ..models.institution import InstitutionalUnit  # noqa: PLC0415
    now = _now()
    result = (
        db.session.query(RoleAppointment)
        .join(Role, RoleAppointment.role_id == Role.id)
        .join(InstitutionalUnit, RoleAppointment.unit_id == InstitutionalUnit.id)
        .filter(
            RoleAppointment.user_id == user_id,
            InstitutionalUnit.institution_id == institution_id,
            RoleAppointment.status == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            Role.name != "STUDENT",
        )
        .filter(
            (RoleAppointment.effective_until.is_(None))
            | (RoleAppointment.effective_until > now)
        )
        .first()
    )
    return result is not None


# ── Messaging service ─────────────────────────────────────────────────────────

def get_or_create_conversation(
    sender_id: str,
    recipient_id: str,
    unit_id: str,
) -> Conversation:
    """
    Return the existing active conversation between two users, or create a new one.
    Raises MessagingError if eligibility check fails.

    Conversation reactivation policy (Defect 6 / approved requirement):
      After a block is lifted, the old deactivated conversation is NOT reactivated.
      A new connection (and therefore a new conversation) is required.
      This prevents unintentional restoration of historical message history.
      Old conversation rows and their messages remain in the database for audit
      purposes but are inaccessible through normal user flows.
    """
    result = check_eligibility(sender_id, recipient_id, unit_id)
    if result != EligibilityResult.ALLOWED:
        raise MessagingError(
            f"Cannot open conversation: {result.value}"
        )

    # Find the most recent ACTIVE shared conversation only
    conv_id = _find_shared_active_conversation(sender_id, recipient_id, unit_id)
    if conv_id:
        return db.session.get(Conversation, conv_id)

    # Always create a new conversation — never reactivate a deactivated one.
    # Deactivated conversations (from blocks or removed connections) remain in
    # the database for audit purposes but are not restored here.
    conv = Conversation(unit_id=unit_id)
    db.session.add(conv)
    db.session.flush()  # get conv.id before adding members

    db.session.add(ConversationMember(conversation_id=conv.id, user_id=sender_id))
    db.session.add(ConversationMember(conversation_id=conv.id, user_id=recipient_id))
    db.session.commit()
    return conv


def send_message(
    sender_id: str,
    conversation_id: str,
    body: str,
) -> Message:
    """
    Send a message in a conversation.

    Validates (Defect 4 — full eligibility revalidation on every send):
      1. Conversation exists and is active.
      2. Sender is a member.
      3. Full check_eligibility() re-run using the conversation's unit_id — this
         catches cases where a connection was removed after the conversation was
         created. If eligibility no longer holds (e.g. connection removed, block
         applied), sending is rejected.
      4. Body is non-empty and ≤ 2000 chars.
    """
    conv = db.session.get(Conversation, conversation_id)
    if conv is None:
        raise MessagingError("Conversation not found.")
    if not conv.is_active:
        raise MessagingError("This conversation is no longer active.")

    # Confirm sender membership
    membership = ConversationMember.query.filter_by(
        conversation_id=conversation_id, user_id=sender_id
    ).first()
    if membership is None:
        raise MessagingError("You are not a member of this conversation.")

    # Get the other member
    other = ConversationMember.query.filter(
        ConversationMember.conversation_id == conversation_id,
        ConversationMember.user_id != sender_id,
    ).first()
    if other is None:
        raise MessagingError("Conversation has no other participant.")

    # Full eligibility revalidation — includes block, connection state,
    # faculty-unit check, and M8-deferred student↔faculty.
    if conv.unit_id:
        eligibility = check_eligibility(sender_id, other.user_id, conv.unit_id)
        if eligibility != EligibilityResult.ALLOWED:
            raise MessagingError(
                f"Cannot send message: eligibility check failed ({eligibility.value})."
            )
    else:
        # Fallback for conversations without a unit_id: block check only.
        if _is_blocked(sender_id, other.user_id):
            raise MessagingError("Cannot send message: a block exists.")

    body = body.strip()
    if not body:
        raise MessagingError("Message body cannot be empty.")
    if len(body) > 2000:
        raise MessagingError("Message is too long (max 2000 characters).")

    msg = Message(
        conversation_id=conversation_id,
        sender_id=sender_id,
        body=body,
    )
    db.session.add(msg)
    conv.updated_at = _now()
    db.session.commit()

    # Notify the other participant
    if other:
        _notify_new_message(sender_id, other.user_id, conversation_id, msg.id)

    return msg


def get_messages(
    user_id: str,
    conversation_id: str,
    before_id: Optional[str] = None,
    after_id: Optional[str] = None,
    limit: int = 50,
):
    """
    Fetch messages for a conversation.

    Validates (Defect 3 — inactive conversation rejection):
      1. Conversation exists AND is active.
      2. User is a member.
      3. No block in either direction.
    Returns messages ordered oldest-first (chronological display order).

    Cursor parameters (mutually exclusive — before_id takes precedence):
      before_id: return messages strictly before this message, ordered
                 newest-first then reversed — used for backwards pagination.
      after_id:  return messages strictly after this message, using a
                 deterministic (sent_at, id) composite cursor so messages
                 that share a timestamp with the reference cannot be missed.
                 Ordered oldest-first — used for incremental polling.
    """
    conv = db.session.get(Conversation, conversation_id)
    if conv is None:
        raise MessagingError("Conversation not found.")

    # Reject inactive conversations (blocked, connection removed, etc.)
    if not conv.is_active:
        raise MessagingError("This conversation is no longer active.")

    membership = ConversationMember.query.filter_by(
        conversation_id=conversation_id, user_id=user_id
    ).first()
    if membership is None:
        raise MessagingError("You are not a member of this conversation.")

    # Re-check block
    other = ConversationMember.query.filter(
        ConversationMember.conversation_id == conversation_id,
        ConversationMember.user_id != user_id,
    ).first()
    if other and _is_blocked(user_id, other.user_id):
        raise MessagingError("Cannot read messages: a block exists.")

    q = Message.query.filter_by(conversation_id=conversation_id)

    if before_id:
        # Backwards pagination: messages strictly before the reference.
        ref = db.session.get(Message, before_id)
        if ref:
            q = q.filter(Message.sent_at < ref.sent_at)
        messages = q.order_by(Message.sent_at.desc()).limit(limit).all()
        return list(reversed(messages))

    if after_id:
        # Incremental polling: messages strictly after the reference.
        # Uses a deterministic (sent_at, id) composite cursor to handle
        # messages that share the same timestamp — purely sent_at > ref.sent_at
        # would miss any peer message inserted in the same second.
        # Condition: (sent_at > ref.sent_at) OR (sent_at == ref.sent_at AND id > ref.id)
        ref = db.session.get(Message, after_id)
        if ref:
            q = q.filter(
                db.or_(
                    Message.sent_at > ref.sent_at,
                    db.and_(
                        Message.sent_at == ref.sent_at,
                        Message.id > ref.id,
                    ),
                )
            )
        messages = q.order_by(Message.sent_at.asc(), Message.id.asc()).limit(limit).all()
        return messages

    # No cursor: return the most recent `limit` messages in chronological order.
    messages = q.order_by(Message.sent_at.desc()).limit(limit).all()
    return list(reversed(messages))


def get_conversations(user_id: str):
    """
    Return all active conversations for a user, ordered by last activity.
    """
    conv_ids = db.session.query(ConversationMember.conversation_id).filter_by(
        user_id=user_id
    ).subquery()
    return (
        Conversation.query
        .filter(Conversation.id.in_(conv_ids))
        .filter(Conversation.is_active == True)  # noqa: E712
        .order_by(Conversation.updated_at.desc())
        .all()
    )


def _find_shared_conversation(uid_a: str, uid_b: str) -> Optional[str]:
    """Find any conversation_id (active or inactive) that both users are members of."""
    a_convs = db.session.query(ConversationMember.conversation_id).filter_by(
        user_id=uid_a
    ).subquery()
    b_convs = db.session.query(ConversationMember.conversation_id).filter_by(
        user_id=uid_b
    ).subquery()
    row = db.session.query(a_convs.c.conversation_id).filter(
        a_convs.c.conversation_id == b_convs.c.conversation_id
    ).first()
    return row[0] if row else None


def _find_shared_active_conversation(
    uid_a: str,
    uid_b: str,
    unit_id: Optional[str] = None,
) -> Optional[str]:
    """Find an ACTIVE conversation_id shared by both users (Defect 6).

    unit_id parameter (required for correctness when users have conversations
    in multiple institutional units):
      - When provided, only conversations whose unit_id == unit_id are returned.
        This prevents selecting another unit's active conversation when the same
        pair has separate conversations in different units.
      - When None (legacy / internal callers), falls back to the previous
        behaviour — the first active shared conversation regardless of unit.

    NULL unit_id conversations are excluded when unit_id is provided, because
    a conversation with no unit association cannot be safely attributed to any
    specific campus context.

    Uses select() constructs for the .in_() predicate to avoid the SQLAlchemy
    SAWarning: "Coercing Subquery object into a select() for use in IN()".
    """
    from sqlalchemy import select as sa_select  # noqa: PLC0415

    a_convs = sa_select(ConversationMember.conversation_id).where(
        ConversationMember.user_id == uid_a
    ).scalar_subquery()
    shared = sa_select(ConversationMember.conversation_id).where(
        ConversationMember.conversation_id.in_(a_convs),
        ConversationMember.user_id == uid_b,
    ).scalar_subquery()
    q = (
        db.session.query(Conversation.id)
        .filter(
            Conversation.id.in_(shared),
            Conversation.is_active == True,  # noqa: E712
        )
    )
    if unit_id is not None:
        # Exact match required: NULL unit_id rows are excluded because
        # IS NULL ≠ any real unit_id string.
        q = q.filter(Conversation.unit_id == unit_id)
    row = q.first()
    return row[0] if row else None


def mark_conversation_read(user_id: str, conversation_id: str, last_message_id: str) -> None:
    """
    Advance the member's last-read message pointer and, in the same commit,
    mark all unread NEW_MESSAGE notifications for this conversation as read.

    Both updates are committed together so the read-pointer and notification
    state never diverge.  If the user is not a member of the conversation,
    neither update is applied.
    """
    membership = ConversationMember.query.filter_by(
        conversation_id=conversation_id, user_id=user_id
    ).first()
    if membership:
        membership.last_read_message_id = last_message_id
        # Mark all unread NEW_MESSAGE notifications for this conversation as
        # read.  Scoped tightly to (recipient, NEW_MESSAGE, conv) so no other
        # notification type, user, or conversation is affected.  is_cleared is
        # intentionally not modified — a cleared notification stays cleared.
        Notification.query.filter_by(
            recipient_id=user_id,
            notif_type=NotifType.NEW_MESSAGE,
            target_id=conversation_id,
            is_read=False,
        ).update({"is_read": True})
        db.session.commit()


def get_unread_count(user_id: str, unit_id: Optional[str] = None) -> int:
    """
    Return total number of unread messages across active conversations.

    Defect 5 — multi-campus isolation:
      If unit_id is provided, only conversations scoped to that unit are counted.
      This prevents cross-campus unread metadata leaking through the poll endpoint
      or conversation-list badge when a user views a specific campus context.

      If unit_id is None, all active conversations are counted — used for the
      global account-level unread indicator (future unified inbox / base template).
    """
    total = 0
    memberships = ConversationMember.query.filter_by(user_id=user_id).all()
    for m in memberships:
        conv = db.session.get(Conversation, m.conversation_id)
        if not conv or not conv.is_active:
            continue
        # Unit-scoped filtering (Defect 5)
        if unit_id is not None and conv.unit_id != unit_id:
            continue
        q = Message.query.filter(
            Message.conversation_id == m.conversation_id,
            Message.sender_id != user_id,
            Message.is_deleted == False,  # noqa: E712
        )
        if m.last_read_message_id:
            ref = db.session.get(Message, m.last_read_message_id)
            if ref:
                q = q.filter(Message.sent_at > ref.sent_at)
        total += q.count()
    return total


# ── Notification helpers ───────────────────────────────────────────────────────

def _resolve_display_name(user_id: str) -> str:
    """
    Resolve the best available display name for a user.

    Priority:
      1. StudentProfile.display_name (the name the user set during onboarding)
      2. FacultyProfile.display_name
      3. User.display_name (fallback for edge cases)
      4. "Someone" (safe fallback when all profile data is missing)
    """
    from ..models.profile import StudentProfile, FacultyProfile  # noqa: PLC0415
    sp = StudentProfile.query.filter_by(user_id=user_id).first()
    if sp and sp.display_name:
        return sp.display_name
    fp = FacultyProfile.query.filter_by(user_id=user_id).first()
    if fp and fp.display_name:
        return fp.display_name
    from ..models.user import User  # noqa: PLC0415
    user = db.session.get(User, user_id)
    if user and user.display_name:
        return user.display_name
    return "Someone"


def _notify_connection_request(sender_id: str, recipient_id: str, conn_id: str) -> None:
    name = _resolve_display_name(sender_id)
    notif = Notification(
        recipient_id=recipient_id,
        actor_id=sender_id,
        notif_type=NotifType.CONNECTION_REQUEST,
        target_type="Connection",
        target_id=conn_id,
        message=f"{name} sent you a connection request.",
    )
    db.session.add(notif)
    db.session.commit()


def _notify_connection_accepted(acceptor_id: str, original_sender_id: str, conn_id: str) -> None:
    name = _resolve_display_name(acceptor_id)
    notif = Notification(
        recipient_id=original_sender_id,
        actor_id=acceptor_id,
        notif_type=NotifType.CONNECTION_ACCEPTED,
        target_type="Connection",
        target_id=conn_id,
        message=f"{name} accepted your connection request.",
    )
    db.session.add(notif)
    db.session.commit()


def _notify_connection_rejected(rejector_id: str, original_sender_id: str, conn_id: str) -> None:
    # We deliberately do NOT notify the sender of a rejection to avoid
    # discouraging social interaction and to preserve privacy.
    pass


def _notify_new_message(sender_id: str, recipient_id: str, conv_id: str, msg_id: str) -> None:
    name = _resolve_display_name(sender_id)
    notif = Notification(
        recipient_id=recipient_id,
        actor_id=sender_id,
        notif_type=NotifType.NEW_MESSAGE,
        target_type="Conversation",
        target_id=conv_id,
        message=f"{name} sent you a message.",
    )
    db.session.add(notif)
    db.session.commit()


# ── Notification service ───────────────────────────────────────────────────────

def get_notifications(
    user_id: str,
    unread_only: bool = False,
    limit: int = 50,
    include_cleared: bool = False,
    filter_type: Optional[str] = None,
):
    """
    Return notifications for a user.
    - unread_only: only return unread notifications.
    - include_cleared: if False (default), cleared notifications are excluded.
    - filter_type: 'activity' (non-message types) or None (all).
    """
    q = Notification.query.filter_by(recipient_id=user_id)
    if not include_cleared:
        q = q.filter_by(is_cleared=False)
    if unread_only:
        q = q.filter_by(is_read=False)
    if filter_type == "activity":
        q = q.filter(Notification.notif_type != NotifType.NEW_MESSAGE)
    return q.order_by(Notification.created_at.desc()).limit(limit).all()


def mark_notification_read(user_id: str, notification_id: str) -> None:
    n = db.session.get(Notification, notification_id)
    if n and n.recipient_id == user_id:
        n.is_read = True
        db.session.commit()


def clear_notification(user_id: str, notification_id: str) -> None:
    """
    Clear (hide from inbox) a notification without deleting it.
    Sets is_cleared=True and is_read=True.
    """
    n = db.session.get(Notification, notification_id)
    if n and n.recipient_id == user_id:
        n.is_cleared = True
        n.is_read = True
        db.session.commit()


def clear_all_notifications(user_id: str) -> int:
    """Clear all visible notifications for a user."""
    count = (
        Notification.query
        .filter_by(recipient_id=user_id, is_cleared=False)
        .update({"is_cleared": True, "is_read": True})
    )
    db.session.commit()
    return count


def mark_all_notifications_read(user_id: str) -> int:
    count = (
        Notification.query
        .filter_by(recipient_id=user_id, is_read=False)
        .update({"is_read": True})
    )
    db.session.commit()
    return count


def get_unread_notification_count(user_id: str) -> int:
    return Notification.query.filter_by(
        recipient_id=user_id, is_read=False, is_cleared=False,
    ).count()


def get_unread_message_count(user_id: str) -> int:
    """Return total unread message count across all units for the badge endpoint."""
    return get_unread_count(user_id, unit_id=None)


# ── Utility ───────────────────────────────────────────────────────────────────

def _clean_intro(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    cleaned = text.strip()
    return cleaned[:500] if cleaned else None
