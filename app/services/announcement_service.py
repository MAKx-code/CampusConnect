"""
CampusConnect — app/services/announcement_service.py

Milestone 8: Announcement business logic.

Publishing rules:
  - Principal may publish UNIT_WIDE or DEPARTMENT announcements for their unit.
  - HOD (with PRINCIPAL_APPROVE_FACULTY or simply HOD role) may publish
    DEPARTMENT announcements scoped to their own department only.
  - Students and plain faculty cannot publish announcements.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from ..extensions import db
from ..models.activity import Announcement, AnnouncementVisibility


# ── Errors ────────────────────────────────────────────────────────────────────

class AnnouncementError(Exception):
    """Raised for invalid announcement operations."""


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _assert_can_publish(author_id: str, unit_id: str,
                        visibility: AnnouncementVisibility,
                        department_id: Optional[str] = None) -> None:
    """
    Raise AnnouncementError if the user is not authorised to publish.

    Rules:
      UNIT_WIDE  → author must hold PRINCIPAL role in unit_id.
      DEPARTMENT → author must hold PRINCIPAL or HOD role in unit_id.
                   If HOD, their department_id must match the target department.
    """
    from ..services.rbac_service import (  # noqa: PLC0415
        get_active_appointment, user_has_role,
    )
    is_principal = get_active_appointment(author_id, "PRINCIPAL", unit_id) is not None
    is_hod = get_active_appointment(author_id, "HOD", unit_id) is not None

    if visibility == AnnouncementVisibility.UNIT_WIDE:
        if not is_principal:
            raise AnnouncementError(
                "Only the Principal can publish unit-wide announcements."
            )

    elif visibility == AnnouncementVisibility.DEPARTMENT:
        if not (is_principal or is_hod):
            raise AnnouncementError(
                "Only a Principal or HOD can publish department announcements."
            )
        if is_hod and not is_principal and department_id:
            # HOD can only publish for their own department
            from ..models.rbac import RoleAppointment, AppointmentStatus, Role  # noqa: PLC0415
            now = _now()
            hod_appt = (
                db.session.query(RoleAppointment)
                .join(Role, RoleAppointment.role_id == Role.id)
                .filter(
                    RoleAppointment.user_id == author_id,
                    RoleAppointment.unit_id == unit_id,
                    RoleAppointment.status == AppointmentStatus.ACTIVE,
                    RoleAppointment.revoked_at.is_(None),
                    Role.name == "HOD",
                )
                .filter(
                    (RoleAppointment.effective_until.is_(None))
                    | (RoleAppointment.effective_until > now)
                )
                .first()
            )
            if hod_appt and hod_appt.department_id != department_id:
                raise AnnouncementError(
                    "An HOD can only publish announcements for their own department."
                )


# ── CRUD ──────────────────────────────────────────────────────────────────────

def create_announcement(
    author_id: str,
    unit_id: str,
    title: str,
    body: str,
    visibility: AnnouncementVisibility = AnnouncementVisibility.UNIT_WIDE,
    department_id: Optional[str] = None,
    is_pinned: bool = False,
    expires_at: Optional[datetime] = None,
) -> Announcement:
    """Publish a new announcement."""
    _assert_can_publish(author_id, unit_id, visibility, department_id)
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= _now():
            raise AnnouncementError("Expiry date must be in the future.")

    title = title.strip()
    if not title or len(title) > 200:
        raise AnnouncementError("Title must be between 1 and 200 characters.")
    body = body.strip()
    if not body:
        raise AnnouncementError("Announcement body cannot be empty.")

    ann = Announcement(
        unit_id=unit_id,
        author_id=author_id,
        department_id=department_id if visibility == AnnouncementVisibility.DEPARTMENT else None,
        title=title,
        body=body,
        visibility=visibility,
        is_pinned=is_pinned,
        expires_at=expires_at,
    )
    db.session.add(ann)
    db.session.commit()
    _notify_announcement(author_id, ann)
    return ann


def update_announcement(
    editor_id: str,
    ann_id: str,
    unit_id: str,
    title: Optional[str] = None,
    body: Optional[str] = None,
    is_pinned: Optional[bool] = None,
    expires_at: Optional[datetime] = None,
    clear_expiry: bool = False,
) -> Announcement:
    """Edit an announcement. Only the original author or a Principal may edit."""
    ann = db.session.get(Announcement, ann_id)
    if ann is None or ann.unit_id != unit_id:
        raise AnnouncementError("Announcement not found.")

    from ..services.rbac_service import get_active_appointment  # noqa: PLC0415
    is_principal = get_active_appointment(editor_id, "PRINCIPAL", unit_id) is not None
    if ann.author_id != editor_id and not is_principal:
        raise AnnouncementError("You cannot edit this announcement.")

    if title is not None:
        title = title.strip()
        if not title or len(title) > 200:
            raise AnnouncementError("Title must be between 1 and 200 characters.")
        ann.title = title
    if body is not None:
        body = body.strip()
        if not body:
            raise AnnouncementError("Body cannot be empty.")
        ann.body = body
    if is_pinned is not None:
        ann.is_pinned = is_pinned
    if clear_expiry:
        ann.expires_at = None
    elif expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= _now():
            raise AnnouncementError("Expiry date must be in the future.")
        ann.expires_at = expires_at

    db.session.commit()
    return ann


def delete_announcement(actor_id: str, ann_id: str, unit_id: str) -> None:
    """Delete an announcement. Author or Principal may delete."""
    ann = db.session.get(Announcement, ann_id)
    if ann is None or ann.unit_id != unit_id:
        raise AnnouncementError("Announcement not found.")

    from ..services.rbac_service import get_active_appointment  # noqa: PLC0415
    is_principal = get_active_appointment(actor_id, "PRINCIPAL", unit_id) is not None
    if ann.author_id != actor_id and not is_principal:
        raise AnnouncementError("You cannot delete this announcement.")

    db.session.delete(ann)
    db.session.commit()


def get_announcements(
    viewer_id: str,
    unit_id: str,
    department_id: Optional[str] = None,
) -> List[Announcement]:
    """
    Return active (non-expired) announcements visible to the viewer.
    Pinned announcements appear first; then newest.
    Expired announcements are excluded server-side.
    """
    from ..services.rbac_service import get_active_appointment_any_role  # noqa: PLC0415
    if get_active_appointment_any_role(viewer_id, unit_id) is None:
        raise AnnouncementError("You do not have access to this campus community.")

    now = _now()
    q = Announcement.query.filter_by(unit_id=unit_id).filter(
        (Announcement.expires_at.is_(None)) | (Announcement.expires_at > now)
    )
    if department_id:
        q = q.filter(
            (Announcement.visibility == AnnouncementVisibility.UNIT_WIDE)
            | (
                (Announcement.visibility == AnnouncementVisibility.DEPARTMENT)
                & (Announcement.department_id == department_id)
            )
        )
    else:
        q = q.filter(Announcement.visibility == AnnouncementVisibility.UNIT_WIDE)

    return q.order_by(
        Announcement.is_pinned.desc(),
        Announcement.published_at.desc(),
    ).all()


def get_all_announcements(
    actor_id: str,
    unit_id: str,
) -> List[Announcement]:
    """
    Return ALL announcements for the unit including expired ones.
    Only Principal or HOD may call this (administrative history view).
    Unit boundary is enforced: only unit_id is queried.
    """
    from ..services.rbac_service import get_active_appointment  # noqa: PLC0415
    is_principal = get_active_appointment(actor_id, "PRINCIPAL", unit_id) is not None
    is_hod = get_active_appointment(actor_id, "HOD", unit_id) is not None
    if not (is_principal or is_hod):
        raise AnnouncementError("Only a Principal or HOD can access the announcement history.")

    return (
        Announcement.query
        .filter_by(unit_id=unit_id)
        .order_by(Announcement.is_pinned.desc(), Announcement.published_at.desc())
        .all()
    )


# ── Notification helper ────────────────────────────────────────────────────────

def _notify_announcement(author_id: str, ann: Announcement) -> None:
    """
    Notifications for new announcements are batched/fan-out in a real system.
    For M8 we skip per-user fan-out (could be thousands) and rely on the
    announcements page as the discovery mechanism.  Notification row count
    would be prohibitive without a background job.
    """
    pass  # Fan-out deferred; announcement board is the notification mechanism.
