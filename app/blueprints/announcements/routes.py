"""
CampusConnect — app/blueprints/announcements/routes.py

Announcement routes.

GET  /announcements/<unit_id>/                   — list announcements
GET  /announcements/<unit_id>/history            — all announcements incl. expired (Principal/HOD)
GET  /announcements/<unit_id>/<ann_id>            — detail
GET  /announcements/<unit_id>/create              — create form
POST /announcements/<unit_id>/create              — submit create
POST /announcements/<unit_id>/<ann_id>/edit       — edit
POST /announcements/<unit_id>/<ann_id>/delete     — delete
"""

from __future__ import annotations

from datetime import datetime, timezone

from flask import render_template, redirect, url_for, request, flash, abort
from flask_login import current_user

from . import announcements_bp
from ...services.rbac_service import (
    require_active_user, get_active_appointment_any_role, get_active_appointment,
)
from ...services import announcement_service as ans
from ...models.activity import AnnouncementVisibility
from ...models.institution import Department


def _parse_dt(val: str) -> datetime | None:
    """Parse datetime-local string from HTML form input."""
    if not val:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(val, fmt)
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _assert_in_unit(unit_id: str) -> None:
    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)


def _can_publish(unit_id: str) -> bool:
    """True if the current user can publish announcements in unit_id."""
    is_principal = get_active_appointment(current_user.id, "PRINCIPAL", unit_id) is not None
    is_hod = get_active_appointment(current_user.id, "HOD", unit_id) is not None
    return is_principal or is_hod


@announcements_bp.route("/<unit_id>/")
@require_active_user
def list_announcements(unit_id: str):
    _assert_in_unit(unit_id)
    try:
        announcements = ans.get_announcements(current_user.id, unit_id)
    except ans.AnnouncementError as exc:
        flash(str(exc), "danger")
        announcements = []

    return render_template(
        "announcements/list.html",
        unit_id=unit_id,
        announcements=announcements,
        can_publish=_can_publish(unit_id),
    )


@announcements_bp.route("/<unit_id>/<ann_id>")
@require_active_user
def detail(unit_id: str, ann_id: str):
    _assert_in_unit(unit_id)
    from ...extensions import db  # noqa: PLC0415
    from ...models.activity import Announcement  # noqa: PLC0415
    ann = db.session.get(Announcement, ann_id)
    if ann is None or ann.unit_id != unit_id:
        abort(404)
    is_principal = get_active_appointment(current_user.id, "PRINCIPAL", unit_id) is not None
    can_edit = ann.author_id == current_user.id or is_principal
    return render_template(
        "announcements/detail.html",
        unit_id=unit_id,
        ann=ann,
        can_edit=can_edit,
    )


@announcements_bp.route("/<unit_id>/create", methods=["GET", "POST"])
@require_active_user
def create(unit_id: str):
    _assert_in_unit(unit_id)
    if not _can_publish(unit_id):
        flash("You are not authorised to publish announcements.", "danger")
        return redirect(url_for("announcements.list_announcements", unit_id=unit_id))

    departments = Department.query.filter_by(unit_id=unit_id).all()

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        body = request.form.get("body", "").strip()
        vis_str = request.form.get("visibility", "UNIT_WIDE")
        department_id = request.form.get("department_id") or None
        is_pinned = request.form.get("is_pinned") == "on"
        expires_at = _parse_dt(request.form.get("expires_at", ""))

        try:
            visibility = AnnouncementVisibility(vis_str)
        except ValueError:
            visibility = AnnouncementVisibility.UNIT_WIDE

        try:
            ann = ans.create_announcement(
                author_id=current_user.id,
                unit_id=unit_id,
                title=title,
                body=body,
                visibility=visibility,
                department_id=department_id if visibility == AnnouncementVisibility.DEPARTMENT else None,
                is_pinned=is_pinned,
                expires_at=expires_at,
            )
            flash("Announcement published.", "success")
            return redirect(url_for("announcements.detail", unit_id=unit_id, ann_id=ann.id))
        except ans.AnnouncementError as exc:
            flash(str(exc), "danger")

    return render_template(
        "announcements/create.html",
        unit_id=unit_id,
        departments=departments,
        visibilities=list(AnnouncementVisibility),
    )


@announcements_bp.route("/<unit_id>/history")
@require_active_user
def history(unit_id: str):
    """Administrative history: all announcements including expired. Principal/HOD only."""
    _assert_in_unit(unit_id)
    if not _can_publish(unit_id):
        flash("Only a Principal or HOD can view announcement history.", "danger")
        return redirect(url_for("announcements.list_announcements", unit_id=unit_id))
    try:
        announcements = ans.get_all_announcements(current_user.id, unit_id)
    except ans.AnnouncementError as exc:
        flash(str(exc), "danger")
        announcements = []
    now = datetime.now(timezone.utc)
    return render_template(
        "announcements/history.html",
        unit_id=unit_id,
        announcements=announcements,
        now=now,
        can_publish=_can_publish(unit_id),
    )


@announcements_bp.route("/<unit_id>/<ann_id>/edit", methods=["POST"])
@require_active_user
def edit(unit_id: str, ann_id: str):
    _assert_in_unit(unit_id)
    title = request.form.get("title", "").strip()
    body = request.form.get("body", "").strip()
    is_pinned = request.form.get("is_pinned") == "on"
    expires_at_str = request.form.get("expires_at", "")
    clear_expiry = request.form.get("clear_expiry") == "on"
    expires_at = _parse_dt(expires_at_str) if not clear_expiry else None
    try:
        ans.update_announcement(
            editor_id=current_user.id,
            ann_id=ann_id,
            unit_id=unit_id,
            title=title or None,
            body=body or None,
            is_pinned=is_pinned,
            expires_at=expires_at,
            clear_expiry=clear_expiry,
        )
        flash("Announcement updated.", "success")
    except ans.AnnouncementError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("announcements.detail", unit_id=unit_id, ann_id=ann_id))


@announcements_bp.route("/<unit_id>/<ann_id>/delete", methods=["POST"])
@require_active_user
def delete(unit_id: str, ann_id: str):
    _assert_in_unit(unit_id)
    try:
        ans.delete_announcement(current_user.id, ann_id, unit_id)
        flash("Announcement deleted.", "info")
    except ans.AnnouncementError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("announcements.list_announcements", unit_id=unit_id))
