"""
CampusConnect — app/blueprints/moderation/routes.py

Moderation routes (Principal and HOD only).

GET  /moderation/<unit_id>/               — moderation queue (pending reports)
GET  /moderation/<unit_id>/all            — all reports (paginated)
GET  /moderation/<unit_id>/<report_id>    — report detail
POST /moderation/<unit_id>/<report_id>/action — take action
POST /moderation/<unit_id>/report         — submit a report (any campus member)
"""

from __future__ import annotations

from flask import render_template, redirect, url_for, request, flash, abort
from flask_login import current_user

from . import moderation_bp
from ...services.rbac_service import (
    require_active_user, get_active_appointment_any_role, get_active_appointment,
    user_is_platform_admin,
)
from ...services import moderation_service as mods
from ...models.activity import ReportTargetType, ModerationActionType


def _assert_in_unit(unit_id: str) -> None:
    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)


def _assert_can_moderate(unit_id: str) -> None:
    if user_is_platform_admin(current_user.id):
        return
    is_principal = get_active_appointment(current_user.id, "PRINCIPAL", unit_id) is not None
    is_hod = get_active_appointment(current_user.id, "HOD", unit_id) is not None
    if not (is_principal or is_hod):
        abort(403)


@moderation_bp.route("/<unit_id>/")
@require_active_user
def queue(unit_id: str):
    _assert_in_unit(unit_id)
    _assert_can_moderate(unit_id)
    try:
        reports = mods.get_pending_reports(current_user.id, unit_id)
    except mods.ModerationError as exc:
        flash(str(exc), "danger")
        reports = []
    return render_template(
        "moderation/queue.html",
        unit_id=unit_id,
        reports=reports,
    )


@moderation_bp.route("/<unit_id>/all")
@require_active_user
def all_reports(unit_id: str):
    _assert_in_unit(unit_id)
    _assert_can_moderate(unit_id)
    page = request.args.get("page", 1, type=int)
    try:
        pagination = mods.get_all_reports(current_user.id, unit_id, page=page)
    except mods.ModerationError as exc:
        flash(str(exc), "danger")
        pagination = None
    return render_template(
        "moderation/all.html",
        unit_id=unit_id,
        pagination=pagination,
    )


@moderation_bp.route("/<unit_id>/<report_id>")
@require_active_user
def report_detail(unit_id: str, report_id: str):
    _assert_in_unit(unit_id)
    _assert_can_moderate(unit_id)
    try:
        report = mods.get_report(current_user.id, report_id, unit_id)
    except mods.ModerationError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("moderation.queue", unit_id=unit_id))
    return render_template(
        "moderation/detail.html",
        unit_id=unit_id,
        report=report,
        action_types=list(ModerationActionType),
    )


@moderation_bp.route("/<unit_id>/<report_id>/action", methods=["POST"])
@require_active_user
def take_action(unit_id: str, report_id: str):
    _assert_in_unit(unit_id)
    _assert_can_moderate(unit_id)
    action_str = request.form.get("action_type", "")
    notes = request.form.get("notes", "").strip()
    try:
        action_type = ModerationActionType(action_str)
    except ValueError:
        flash("Invalid action type.", "danger")
        return redirect(url_for("moderation.report_detail", unit_id=unit_id, report_id=report_id))

    try:
        mods.take_action(
            moderator_id=current_user.id,
            report_id=report_id,
            unit_id=unit_id,
            action_type=action_type,
            notes=notes or None,
        )
        flash("Moderation action recorded.", "success")
    except mods.ModerationError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("moderation.queue", unit_id=unit_id))


@moderation_bp.route("/<unit_id>/report", methods=["POST"])
@require_active_user
def submit_report(unit_id: str):
    _assert_in_unit(unit_id)
    target_type_str = request.form.get("target_type", "")
    target_id = request.form.get("target_id", "").strip()
    reason = request.form.get("reason", "OTHER").strip()
    details = request.form.get("details", "").strip()

    try:
        target_type = ReportTargetType(target_type_str)
    except ValueError:
        flash("Invalid report target type.", "danger")
        return redirect(request.referrer or url_for("feed.feed", unit_id=unit_id))

    try:
        mods.submit_report(
            reporter_id=current_user.id,
            unit_id=unit_id,
            target_type=target_type,
            target_id=target_id,
            reason=reason,
            details=details or None,
        )
        flash("Report submitted. Thank you.", "success")
    except mods.ModerationError as exc:
        flash(str(exc), "danger")

    return redirect(request.referrer or url_for("feed.feed", unit_id=unit_id))
