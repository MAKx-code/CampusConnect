"""
CampusConnect — app/blueprints/messages/routes.py

Messaging routes.

Routes
──────
GET  /messages/<unit_id>/                               — conversation list
GET  /messages/<unit_id>/with/<peer_id>                 — open/create conversation + thread
POST /messages/<unit_id>/with/<peer_id>                 — send message in that conversation
GET  /messages/<unit_id>/thread/<conv_id>               — thread view by conversation ID
POST /messages/<unit_id>/thread/<conv_id>               — send message (by conv ID)
GET  /messages/<unit_id>/thread/<conv_id>/since         — AJAX: messages after a cursor (polling)
POST /messages/<unit_id>/thread/<conv_id>/mark-read     — AJAX: advance read pointer (CSRF-protected)
GET  /messages/<unit_id>/poll                           — AJAX: return unread count + latest msgs
DELETE /messages/<unit_id>/msg/<msg_id>                 — soft-delete own message

Security:
  - @require_active_user on every route.
  - Unit boundary: viewer must have an active appointment in unit_id.
  - check_eligibility() re-validated on every send AND fetch.
  - Block re-checked on every get_messages call.
"""

from __future__ import annotations

from flask import (
    render_template, redirect, url_for, request,
    flash, abort, jsonify, make_response,
)
from flask_login import current_user

from . import messages_bp
from ...extensions import db
from ...services.rbac_service import require_active_user, get_active_appointment_any_role
from ...services import connection_service as cs
from ...services import discover_service
from ...models.social import (
    Message, ConversationMember,
    ConnectionStatus,
)


def _assert_in_unit(unit_id: str) -> None:
    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)


@messages_bp.route("/<unit_id>/")
@require_active_user
def conversation_list(unit_id: str):
    _assert_in_unit(unit_id)
    conversations = cs.get_conversations(current_user.id)
    # Enrich with peer display name and unread count
    enriched = []
    for conv in conversations:
        # Must be in this unit
        if conv.unit_id and conv.unit_id != unit_id:
            continue
        peer_member = ConversationMember.query.filter(
            ConversationMember.conversation_id == conv.id,
            ConversationMember.user_id != current_user.id,
        ).first()
        if not peer_member:
            continue
        peer_name = _get_display_name(peer_member.user_id)
        my_membership = ConversationMember.query.filter_by(
            conversation_id=conv.id, user_id=current_user.id
        ).first()
        unread = _count_unread(conv, my_membership)
        last_msg = (
            Message.query
            .filter_by(conversation_id=conv.id)
            .order_by(Message.sent_at.desc())
            .first()
        )
        enriched.append({
            "conv": conv,
            "peer_id": peer_member.user_id,
            "peer_name": peer_name,
            "unread": unread,
            "last_msg": last_msg,
        })

    # ── People search ──────────────────────────────────────────────────────────
    q = request.args.get("q", "").strip() or None
    people: list[dict] = []
    students_has_more = False
    faculty_has_more  = False

    if q:
        # Discover matching users across the institution (service enforces scope)
        student_cards, s_pg = discover_service.discover_students(
            unit_id=unit_id, viewer_id=current_user.id, q=q, page=1
        )
        faculty_cards, f_pg = discover_service.discover_faculty(
            unit_id=unit_id, viewer_id=current_user.id, q=q, page=1
        )
        students_has_more = s_pg.has_next
        faculty_has_more  = f_pg.has_next

        # Build peer_id → Connection map in a single query (all statuses)
        all_conns = cs.get_connections(current_user.id)
        conn_map: dict[str, object] = {
            conn.other_user_id(current_user.id): conn
            for conn in all_conns
        }

        for card in student_cards + faculty_cards:
            if card.user_id == current_user.id:
                continue  # never show self

            # Block check: skip users blocked in either direction
            eligibility = cs.check_eligibility(current_user.id, card.user_id, unit_id)
            if eligibility == cs.EligibilityResult.BLOCKED:
                continue

            conn = conn_map.get(card.user_id)

            # Determine action from actual connection state
            if conn is not None and conn.status == ConnectionStatus.ACCEPTED:
                action = "message"
            elif conn is not None and conn.status == ConnectionStatus.PENDING:
                action = (
                    "pending_sent"
                    if conn.initiator_id == current_user.id
                    else "pending_received"
                )
            else:
                # None, REJECTED, or REMOVED — (re-)connect allowed by service
                action = "connect"

            people.append({
                "card":   card,
                "action": action,
                "conn":   conn,   # Connection row or None
            })

        # Sort alphabetically by display name for consistent ordering
        people.sort(key=lambda x: (x["card"].display_name or "").lower())

    response = make_response(render_template(
        "messages/list.html",
        unit_id=unit_id,
        conversations=enriched,
        unread_total=cs.get_unread_count(current_user.id, unit_id=unit_id),
        q=q,
        people=people,
        students_has_more=students_has_more,
        faculty_has_more=faculty_has_more,
    ))
    response.headers["Cache-Control"] = "no-store"
    return response


@messages_bp.route("/<unit_id>/with/<peer_id>", methods=["GET", "POST"])
@require_active_user
def conversation_with(unit_id: str, peer_id: str):
    """Open or create a conversation with peer_id, then show the thread."""
    _assert_in_unit(unit_id)

    if request.method == "POST":
        body = request.form.get("body", "").strip()
        try:
            conv = cs.get_or_create_conversation(current_user.id, peer_id, unit_id)
            cs.send_message(current_user.id, conv.id, body)
        except cs.MessagingError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("messages.conversation_with",
                                    unit_id=unit_id, peer_id=peer_id))
        return redirect(url_for("messages.conversation_with",
                                unit_id=unit_id, peer_id=peer_id))

    # GET — open the conversation
    eligibility = cs.check_eligibility(current_user.id, peer_id, unit_id)
    if eligibility == cs.EligibilityResult.BLOCKED:
        abort(403)
    if eligibility == cs.EligibilityResult.DEFERRED_DEPENDENCY:
        flash("Direct messaging with faculty requires an accepted mentorship request (available in a future update).", "info")
        return redirect(url_for("messages.conversation_list", unit_id=unit_id))

    # Use _find_shared_active_conversation — never surface an inactive (deactivated)
    # conversation to the user (no-reactivation policy, Defect 6).
    conv_id = cs._find_shared_active_conversation(current_user.id, peer_id, unit_id)
    messages_list = []
    conv = None
    if conv_id:
        conv = db.session.get(cs.Conversation, conv_id)
        # Cross-unit guard: reject any conversation whose unit_id does not exactly
        # match the requested unit_id, including NULL (NULL ≠ any real unit_id).
        if conv and conv.unit_id != unit_id:
            conv = None
            conv_id = None
        if conv and conv.is_active:
            try:
                messages_list = cs.get_messages(current_user.id, conv_id)
                # Mark as read
                if messages_list:
                    cs.mark_conversation_read(
                        current_user.id, conv_id, messages_list[-1].id
                    )
            except cs.MessagingError:
                messages_list = []

    peer_name = _get_display_name(peer_id)
    my_name = _get_display_name(current_user.id)
    response = make_response(render_template(
        "messages/thread.html",
        unit_id=unit_id,
        peer_id=peer_id,
        peer_name=peer_name,
        my_name=my_name,
        conv=conv,
        messages=messages_list,
        eligibility=eligibility.value,
        can_send=(eligibility == cs.EligibilityResult.ALLOWED),
    ))
    response.headers["Cache-Control"] = "no-store"
    return response


@messages_bp.route("/<unit_id>/thread/<conv_id>", methods=["GET", "POST"])
@require_active_user
def thread_by_id(unit_id: str, conv_id: str):
    """Thread view accessed directly by conversation ID."""
    _assert_in_unit(unit_id)

    conv = db.session.get(cs.Conversation, conv_id)
    if conv is None:
        abort(404)
    # Verify membership
    membership = ConversationMember.query.filter_by(
        conversation_id=conv_id, user_id=current_user.id
    ).first()
    if membership is None:
        abort(403)
    # Verify unit
    if conv.unit_id and conv.unit_id != unit_id:
        abort(403)

    peer_member = ConversationMember.query.filter(
        ConversationMember.conversation_id == conv_id,
        ConversationMember.user_id != current_user.id,
    ).first()
    peer_id = peer_member.user_id if peer_member else None

    if request.method == "POST":
        body = request.form.get("body", "").strip()
        try:
            cs.send_message(current_user.id, conv_id, body)
        except cs.MessagingError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("messages.thread_by_id",
                                unit_id=unit_id, conv_id=conv_id))

    try:
        messages_list = cs.get_messages(current_user.id, conv_id)
        if messages_list:
            cs.mark_conversation_read(current_user.id, conv_id, messages_list[-1].id)
    except cs.MessagingError as exc:
        flash(str(exc), "danger")
        messages_list = []

    peer_name = _get_display_name(peer_id) if peer_id else "Unknown"
    my_name = _get_display_name(current_user.id)
    response = make_response(render_template(
        "messages/thread.html",
        unit_id=unit_id,
        peer_id=peer_id,
        peer_name=peer_name,
        my_name=my_name,
        conv=conv,
        messages=messages_list,
        eligibility="ALLOWED" if conv.is_active else "INACTIVE",
        can_send=conv.is_active,
    ))
    response.headers["Cache-Control"] = "no-store"
    return response


@messages_bp.route("/<unit_id>/thread/<conv_id>/since")
@require_active_user
def thread_since(unit_id: str, conv_id: str):
    """
    AJAX polling endpoint — returns JSON list of messages after a cursor.

    Query parameter:
      after_id  — the ID of the last message already in the client's DOM.
                  Omit (or pass empty) to fetch all messages from the beginning.

    Uses a deterministic (sent_at, id) composite cursor so messages that share
    a timestamp with the reference message are never skipped.

    Returns:
      { "messages": [ { id, sender_id, body, sent_at_iso, is_deleted, is_edited }, … ] }

    Does NOT mutate read state — the client must POST to /mark-read separately.

    Security: same membership and unit checks as thread_by_id.
    """
    _assert_in_unit(unit_id)

    conv = db.session.get(cs.Conversation, conv_id)
    if conv is None:
        abort(404)

    membership = ConversationMember.query.filter_by(
        conversation_id=conv_id, user_id=current_user.id
    ).first()
    if membership is None:
        abort(403)

    if conv.unit_id and conv.unit_id != unit_id:
        abort(403)

    after_id = request.args.get("after_id", "").strip() or None

    try:
        msgs = cs.get_messages(current_user.id, conv_id, after_id=after_id)
    except cs.MessagingError:
        # Inactive conversation or block — return empty list rather than 4xx
        # so the polling loop degrades gracefully (the UI already shows the
        # eligibility message).
        msgs = []

    return jsonify({
        "messages": [
            {
                "id":          m.id,
                "sender_id":   m.sender_id,
                "body":        m.body,
                "sent_at_iso": m.sent_at.isoformat(),
                "is_deleted":  m.is_deleted,
                "is_edited":   m.is_edited,
            }
            for m in msgs
        ]
    })


@messages_bp.route("/<unit_id>/thread/<conv_id>/mark-read", methods=["POST"])
@require_active_user
def thread_mark_read(unit_id: str, conv_id: str):
    """
    CSRF-protected POST endpoint — advances the caller's last-read pointer.

    Form parameter:
      last_msg_id — the ID of the most recent message the client has displayed.

    Returns JSON { "ok": true } on success, 4xx on error.

    Security: same membership and unit checks as thread_by_id; CSRF token
    required (Flask-WTF validates it via the WTF_CSRF_CHECK_DEFAULT setting).
    """
    _assert_in_unit(unit_id)

    conv = db.session.get(cs.Conversation, conv_id)
    if conv is None:
        abort(404)

    membership = ConversationMember.query.filter_by(
        conversation_id=conv_id, user_id=current_user.id
    ).first()
    if membership is None:
        abort(403)

    if conv.unit_id and conv.unit_id != unit_id:
        abort(403)

    last_msg_id = request.form.get("last_msg_id", "").strip()
    if not last_msg_id:
        return jsonify({"ok": False, "error": "last_msg_id required"}), 400

    # Verify the message actually belongs to this conversation before advancing
    # the pointer — prevents a user from forging a read pointer with a foreign ID.
    msg = db.session.get(Message, last_msg_id)
    if msg is None or msg.conversation_id != conv_id:
        return jsonify({"ok": False, "error": "invalid last_msg_id"}), 400

    cs.mark_conversation_read(current_user.id, conv_id, last_msg_id)
    return jsonify({"ok": True})


@messages_bp.route("/<unit_id>/poll")
@require_active_user
def poll(unit_id: str):
    """
    AJAX polling endpoint.
    Returns JSON: {unread_messages: int, unread_notifications: int}

    unread_messages is scoped to unit_id (Defect 5 — multi-campus isolation).
    unread_notifications is global (account-level; not campus-scoped in M6).
    """
    _assert_in_unit(unit_id)
    return jsonify({
        "unread_messages":      cs.get_unread_count(current_user.id, unit_id=unit_id),
        "unread_notifications": cs.get_unread_notification_count(current_user.id),
    })


@messages_bp.route("/<unit_id>/msg/<msg_id>/delete", methods=["POST"])
@require_active_user
def delete_message(unit_id: str, msg_id: str):
    """Soft-delete own message."""
    _assert_in_unit(unit_id)
    msg = db.session.get(Message, msg_id)
    if msg is None:
        abort(404)
    if msg.sender_id != current_user.id:
        abort(403)
    # Verify membership in conversation
    membership = ConversationMember.query.filter_by(
        conversation_id=msg.conversation_id, user_id=current_user.id
    ).first()
    if membership is None:
        abort(403)
    # Check unit
    conv = db.session.get(cs.Conversation, msg.conversation_id)
    if conv and conv.unit_id and conv.unit_id != unit_id:
        abort(403)

    msg.body = ""
    msg.is_deleted = True
    db.session.commit()
    flash("Message deleted.", "info")
    return redirect(url_for("messages.thread_by_id",
                            unit_id=unit_id, conv_id=msg.conversation_id))


@messages_bp.route("/<unit_id>/msg/<msg_id>/edit", methods=["POST"])
@require_active_user
def edit_message(unit_id: str, msg_id: str):
    """Edit own message body. Sets is_edited=True."""
    _assert_in_unit(unit_id)
    msg = db.session.get(Message, msg_id)
    if msg is None:
        abort(404)
    if msg.sender_id != current_user.id:
        abort(403)
    if msg.is_deleted:
        flash("Cannot edit a deleted message.", "warning")
        return redirect(url_for("messages.thread_by_id",
                                unit_id=unit_id, conv_id=msg.conversation_id))

    # Verify membership
    membership = ConversationMember.query.filter_by(
        conversation_id=msg.conversation_id, user_id=current_user.id
    ).first()
    if membership is None:
        abort(403)
    # Verify unit
    conv = db.session.get(cs.Conversation, msg.conversation_id)
    if conv and conv.unit_id and conv.unit_id != unit_id:
        abort(403)

    new_body = request.form.get("body", "").strip()
    if not new_body:
        flash("Message cannot be empty.", "warning")
        return redirect(url_for("messages.thread_by_id",
                                unit_id=unit_id, conv_id=msg.conversation_id))
    if len(new_body) > 2000:
        flash("Message too long (max 2000 characters).", "warning")
        return redirect(url_for("messages.thread_by_id",
                                unit_id=unit_id, conv_id=msg.conversation_id))

    msg.body = new_body
    msg.is_edited = True
    db.session.commit()
    return redirect(url_for("messages.thread_by_id",
                            unit_id=unit_id, conv_id=msg.conversation_id))


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_display_name(user_id: str) -> str:
    if not user_id:
        return "Unknown"
    from ...models.profile import StudentProfile, FacultyProfile  # noqa: PLC0415
    sp = StudentProfile.query.filter_by(user_id=user_id).first()
    if sp and sp.display_name:
        return sp.display_name
    fp = FacultyProfile.query.filter_by(user_id=user_id).first()
    if fp and fp.display_name:
        return fp.display_name
    return user_id[:8]


def _count_unread(conv, membership) -> int:
    if not membership:
        return 0
    q = Message.query.filter(
        Message.conversation_id == conv.id,
        Message.sender_id != current_user.id,
        Message.is_deleted == False,  # noqa: E712
    )
    if membership.last_read_message_id:
        ref = db.session.get(Message, membership.last_read_message_id)
        if ref:
            q = q.filter(Message.sent_at > ref.sent_at)
    return q.count()
