"""
CampusConnect — app/blueprints/dashboard/routes.py

Campus Dashboard routes — role-aware overview page, separate from the Feed.

GET /dashboard/<unit_id>/   — role-aware campus dashboard

Provides:
  - Activity summary (recent notifications, unread messages)
  - Upcoming events
  - Recent announcements
  - Team summary
  - Connection summary
  - Shortcuts to key actions
  - Relevant management data for HOD/Principal

Distinct from /feed/<unit_id>/ — the feed is chronological campus posts.
"""

from __future__ import annotations

from flask import render_template, redirect, url_for, abort
from flask_login import current_user

from . import dashboard_bp
from ...extensions import db
from ...services.rbac_service import (
    require_active_user,
    get_active_appointment_any_role,
    get_active_appointment,
    get_institution_id_for_unit,
    get_unit_ids_for_institution,
)
from ...services import connection_service as cs


def _assert_in_unit(unit_id: str) -> None:
    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)


@dashboard_bp.route("/<unit_id>/")
@require_active_user
def campus_dashboard(unit_id: str):
    """Role-aware campus dashboard."""
    _assert_in_unit(unit_id)

    from ...models.activity import Event, Announcement, EventStatus  # noqa: PLC0415
    from ...models.social import Notification  # noqa: PLC0415
    from ...models.team import Team, TeamMember  # noqa: PLC0415
    from ...models.social import ConnectionStatus  # noqa: PLC0415
    from datetime import datetime, timezone  # noqa: PLC0415

    now = datetime.now(timezone.utc)

    # Get institution-wide unit_ids for feed scope
    institution_id = get_institution_id_for_unit(unit_id)
    if institution_id:
        unit_ids = get_unit_ids_for_institution(institution_id)
    else:
        unit_ids = [unit_id]
    if not unit_ids:
        unit_ids = [unit_id]

    # Notifications (recent unread)
    recent_notifications = (
        Notification.query
        .filter_by(recipient_id=current_user.id, is_read=False)
        .order_by(Notification.created_at.desc())
        .limit(5)
        .all()
    )
    unread_notif_count = cs.get_unread_notification_count(current_user.id)
    unread_msg_count = cs.get_unread_message_count(current_user.id)

    # Upcoming events (institution-wide)
    upcoming_events = (
        Event.query
        .filter(
            Event.unit_id.in_(unit_ids),
            Event.status == EventStatus.PUBLISHED,
            Event.event_date > now,
        )
        .order_by(Event.event_date.asc())
        .limit(5)
        .all()
    )

    # Recent announcements (institution-wide)
    recent_announcements = (
        Announcement.query
        .filter(
            Announcement.unit_id.in_(unit_ids),
            db.or_(
                Announcement.expires_at.is_(None),
                Announcement.expires_at > now,
            )
        )
        .order_by(Announcement.published_at.desc())
        .limit(3)
        .all()
    )

    # Connections summary
    accepted_connections = cs.get_connections(current_user.id, ConnectionStatus.ACCEPTED)
    incoming_requests = cs.get_incoming_requests(current_user.id)
    connections_count = len(accepted_connections)
    pending_count = len(incoming_requests)

    # Teams the user is a member of
    user_teams = (
        Team.query
        .join(TeamMember, Team.id == TeamMember.team_id)
        .filter(
            TeamMember.user_id == current_user.id,
            Team.unit_id.in_(unit_ids),
        )
        .order_by(Team.created_at.desc())
        .limit(3)
        .all()
    )

    # Determine role context for role-specific UI
    is_faculty = get_active_appointment(current_user.id, "FACULTY", unit_id) is not None
    is_hod = get_active_appointment(current_user.id, "HOD", unit_id) is not None
    is_principal = get_active_appointment(current_user.id, "PRINCIPAL", unit_id) is not None

    # HOD/Principal: inactive faculty count (may need attention)
    pending_faculty_count = 0
    if is_hod or is_principal:
        try:
            from ...models.registry import FacultyRegistry, EmploymentStatus  # noqa: PLC0415
            pending_faculty_count = (
                FacultyRegistry.query
                .filter_by(unit_id=unit_id, employment_status=EmploymentStatus.INACTIVE)
                .count()
            )
        except Exception:  # noqa: BLE001
            pending_faculty_count = 0

    return render_template(
        "dashboard/campus_dashboard.html",
        unit_id=unit_id,
        institution_id=institution_id,
        recent_notifications=recent_notifications,
        unread_notif_count=unread_notif_count,
        unread_msg_count=unread_msg_count,
        upcoming_events=upcoming_events,
        recent_announcements=recent_announcements,
        connections_count=connections_count,
        pending_requests=pending_count,
        user_teams=user_teams,
        is_faculty=is_faculty,
        is_hod=is_hod,
        is_principal=is_principal,
        pending_faculty_count=pending_faculty_count,
        now=now,
    )
