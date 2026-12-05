"""
CampusConnect — app/blueprints/notifications/routes.py

Notification routes.

Routes
──────
GET  /notifications/                    — notification list
POST /notifications/<notif_id>/read     — mark single notification read
POST /notifications/read-all            — mark all read
GET  /notifications/count               — AJAX: unread count JSON
GET  /notifications/since               — AJAX: new notifications since after_id
"""

from __future__ import annotations

from flask import render_template, redirect, url_for, request, flash, jsonify, make_response
from flask_login import current_user

from . import notifications_bp
from ...extensions import db
from ...services.rbac_service import require_active_user
from ...services import connection_service as cs


def _resolve_notification_url(notif) -> str | None:
    """
    Build the destination URL for a notification based on its type/target.
    Returns None when no actionable destination is available.

    Notifications are not unit-scoped themselves, so we resolve unit_id
    from the target object when needed.
    """
    from ...models.social import NotifType  # noqa: PLC0415
    nt = notif.notif_type

    # ── Messages → open the conversation thread ────────────────────────────────
    if nt == NotifType.NEW_MESSAGE and notif.target_id:
        from ...models.social import Conversation, ConversationMember  # noqa: PLC0415
        conv = db.session.get(Conversation, notif.target_id)
        if conv is None:
            return None
        if not conv.unit_id:
            # Conversation has no unit association — cannot build a valid
            # unit-scoped URL; a substituted unit_id would always 403.
            return None
        # Paranoid membership check: only generate the URL if the current user
        # is actually a participant in this conversation.
        member = ConversationMember.query.filter_by(
            conversation_id=conv.id, user_id=current_user.id
        ).first()
        if member is None:
            return None
        return url_for("messages.thread_by_id",
                       unit_id=conv.unit_id, conv_id=conv.id)

    # ── Connection events → connections dashboard ──────────────────────────────
    if nt in (NotifType.CONNECTION_REQUEST,
              NotifType.CONNECTION_ACCEPTED,
              NotifType.CONNECTION_REJECTED):
        from ...services.profile_service import get_viewer_unit_ids  # noqa: PLC0415
        unit_ids = get_viewer_unit_ids(current_user.id)
        if unit_ids:
            return url_for("connect.connections_dashboard", unit_id=unit_ids[0])
        return None

    # ── Team events → team detail ──────────────────────────────────────────────
    if nt in (NotifType.TEAM_INVITATION,
              NotifType.TEAM_INVITATION_ACCEPTED,
              NotifType.TEAM_INVITATION_REJECTED,
              NotifType.TEAM_JOIN_REQUEST,
              NotifType.TEAM_JOIN_APPROVED,
              NotifType.TEAM_JOIN_REJECTED,
              NotifType.TEAM_MEMBER_REMOVED,
              NotifType.TEAM_MENTOR_ASSIGNED) and notif.target_id:
        from ...models.team import Team  # noqa: PLC0415
        team = db.session.get(Team, notif.target_id)
        if team and not team.is_deleted:
            return url_for("teams.team_detail",
                           unit_id=team.unit_id, team_id=team.id)
        return None

    # ── Post reactions/comments → post detail ─────────────────────────────────
    if nt in (NotifType.POST_COMMENT, NotifType.POST_REACTION) and notif.target_id:
        from ...models.activity import Post  # noqa: PLC0415
        post = db.session.get(Post, notif.target_id)
        if post:
            return url_for("feed.post_detail",
                           unit_id=post.unit_id, post_id=post.id)
        return None

    # ── Mentorship → mentorship dashboard ─────────────────────────────────────
    if nt in (NotifType.MENTORSHIP_REQUEST,
              NotifType.MENTORSHIP_ACCEPTED,
              NotifType.MENTORSHIP_REJECTED):
        from ...services.profile_service import get_viewer_unit_ids  # noqa: PLC0415
        unit_ids = get_viewer_unit_ids(current_user.id)
        if unit_ids:
            return url_for("mentorship.dashboard", unit_id=unit_ids[0])
        return None

    # ── New Announcement → announcement detail ────────────────────────────────
    if nt == NotifType.NEW_ANNOUNCEMENT and notif.target_id:
        from ...models.activity import Announcement  # noqa: PLC0415
        ann = db.session.get(Announcement, notif.target_id)
        if ann:
            return url_for("announcements.detail",
                           unit_id=ann.unit_id, ann_id=ann.id)
        # Fall back to announcements list using the recipient's unit
        from ...services.profile_service import get_viewer_unit_ids  # noqa: PLC0415
        unit_ids = get_viewer_unit_ids(current_user.id)
        if unit_ids:
            return url_for("announcements.list_announcements", unit_id=unit_ids[0])
        return None

    # ── New Event → event detail ───────────────────────────────────────────────
    if nt == NotifType.NEW_EVENT and notif.target_id:
        from ...models.activity import Event  # noqa: PLC0415
        event = db.session.get(Event, notif.target_id)
        if event:
            return url_for("events.detail",
                           unit_id=event.unit_id, event_id=event.id)
        from ...services.profile_service import get_viewer_unit_ids  # noqa: PLC0415
        unit_ids = get_viewer_unit_ids(current_user.id)
        if unit_ids:
            return url_for("events.list_events", unit_id=unit_ids[0])
        return None

    # ── New Opportunity → opportunity detail ───────────────────────────────────
    if nt == NotifType.NEW_OPPORTUNITY and notif.target_id:
        from ...models.activity import Opportunity  # noqa: PLC0415
        opp = db.session.get(Opportunity, notif.target_id)
        if opp:
            return url_for("opportunities.detail",
                           unit_id=opp.unit_id, opp_id=opp.id)
        from ...services.profile_service import get_viewer_unit_ids  # noqa: PLC0415
        unit_ids = get_viewer_unit_ids(current_user.id)
        if unit_ids:
            return url_for("opportunities.list_opportunities", unit_id=unit_ids[0])
        return None

    return None


@notifications_bp.route("/")
@require_active_user
def notification_list():
    filter_q = request.args.get("filter", "all")  # all | unread | activity
    unread_only  = filter_q == "unread"
    filter_type  = "activity" if filter_q == "activity" else None

    raw_notifs    = cs.get_notifications(
        current_user.id, limit=100,
        unread_only=unread_only, filter_type=filter_type,
    )
    unread_count  = cs.get_unread_notification_count(current_user.id)
    # Enrich each notification with its destination URL
    notifications = [
        {"n": n, "url": _resolve_notification_url(n)} for n in raw_notifs
    ]
    return render_template(
        "notifications/list.html",
        notifications=notifications,
        unread_count=unread_count,
        current_filter=filter_q,
    )


@notifications_bp.route("/<notif_id>/read", methods=["POST"])
@require_active_user
def mark_read(notif_id: str):
    cs.mark_notification_read(current_user.id, notif_id)
    # Redirect to referrer or list
    ref = request.referrer
    return redirect(ref or url_for("notifications.notification_list"))


@notifications_bp.route("/<notif_id>/clear", methods=["POST"])
@require_active_user
def clear_notification(notif_id: str):
    """Clear (hide from inbox) a single notification."""
    cs.clear_notification(current_user.id, notif_id)
    ref = request.referrer
    return redirect(ref or url_for("notifications.notification_list"))


@notifications_bp.route("/read-all", methods=["POST"])
@require_active_user
def mark_all_read():
    count = cs.mark_all_notifications_read(current_user.id)
    flash(f"Marked {count} notification{'s' if count != 1 else ''} as read.", "info")
    return redirect(url_for("notifications.notification_list"))


@notifications_bp.route("/clear-all", methods=["POST"])
@require_active_user
def clear_all():
    """Clear all notifications from inbox."""
    count = cs.clear_all_notifications(current_user.id)
    flash(f"Cleared {count} notification{'s' if count != 1 else ''}.", "info")
    return redirect(url_for("notifications.notification_list"))


@notifications_bp.route("/count")
@require_active_user
def unread_count():
    """AJAX endpoint: returns {unread: N, messages: M}."""
    notif_count = cs.get_unread_notification_count(current_user.id)
    msg_count   = cs.get_unread_message_count(current_user.id)
    response = make_response(jsonify({"unread": notif_count, "messages": msg_count}))
    response.headers["Cache-Control"] = "no-store"
    return response


@notifications_bp.route("/since")
@require_active_user
def notifications_since():
    """
    AJAX: return notifications newer than the given notification ID.

    Query parameter:
        after_id — the UUID of the most recent notification the client has
                   already rendered.  Returns all non-cleared notifications
                   created strictly after that row's created_at timestamp.
                   If after_id is absent or the row is not found, returns [].

    Respects the same filter parameter as the notification list page
    (all | unread | activity) so the live-update stays consistent with the
    currently active tab.

    Response: JSON array of notification objects:
        [{id, message, is_read, created_at_iso, url, read_url, clear_url}]

    Ordering: newest-first (consistent with the list page).
    Max 50 items per call (new notifications rarely exceed this in a poll cycle).
    """
    from ...models.social import Notification, NotifType  # noqa: PLC0415

    after_id    = request.args.get("after_id", "").strip()
    filter_q    = request.args.get("filter", "all")
    unread_only = filter_q == "unread"
    filter_type = "activity" if filter_q == "activity" else None

    if not after_id:
        response = make_response(jsonify([]))
        response.headers["Cache-Control"] = "no-store"
        return response

    # Look up the reference notification — must belong to this user.
    ref = db.session.get(Notification, after_id)
    if ref is None or ref.recipient_id != current_user.id:
        response = make_response(jsonify([]))
        response.headers["Cache-Control"] = "no-store"
        return response

    # Query notifications strictly newer than the reference row.
    q = Notification.query.filter(
        Notification.recipient_id == current_user.id,
        Notification.is_cleared == False,  # noqa: E712
        Notification.created_at > ref.created_at,
    )
    if unread_only:
        q = q.filter(Notification.is_read == False)  # noqa: E712
    if filter_type == "activity":
        q = q.filter(Notification.notif_type != NotifType.NEW_MESSAGE)

    new_notifs = q.order_by(Notification.created_at.desc()).limit(50).all()

    items = []
    for n in new_notifs:
        dest = _resolve_notification_url(n)
        items.append({
            "id":             n.id,
            "message":        n.message,
            "is_read":        n.is_read,
            "created_at_iso": n.created_at.strftime("%d %b %Y, %H:%M"),
            "url":            dest,
            "read_url":       url_for("notifications.mark_read", notif_id=n.id),
            "clear_url":      url_for("notifications.clear_notification",
                                      notif_id=n.id),
        })

    response = make_response(jsonify(items))
    response.headers["Cache-Control"] = "no-store"
    return response
