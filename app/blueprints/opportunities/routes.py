"""
CampusConnect — app/blueprints/opportunities/routes.py

Opportunity routes.

GET  /opportunities/<unit_id>/                    — list open opportunities
GET  /opportunities/<unit_id>/<opp_id>            — detail
GET  /opportunities/<unit_id>/create              — create form (faculty/staff only)
POST /opportunities/<unit_id>/create              — submit create
POST /opportunities/<unit_id>/<opp_id>/edit       — edit
POST /opportunities/<unit_id>/<opp_id>/close      — close opportunity
POST /opportunities/<unit_id>/<opp_id>/delete     — delete
"""

from __future__ import annotations

from datetime import datetime, timezone

from flask import render_template, redirect, url_for, request, flash, abort
from flask_login import current_user

from . import opportunities_bp
from ...services.rbac_service import require_active_user, get_active_appointment_any_role
from ...services import opportunity_service as os_
from ...models.activity import OpportunityType, OpportunityStatus


def _assert_in_unit(unit_id: str) -> None:
    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)


def _parse_dt(val: str):
    if not val:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(val, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


@opportunities_bp.route("/<unit_id>/")
@require_active_user
def list_opportunities(unit_id: str):
    _assert_in_unit(unit_id)
    page = request.args.get("page", 1, type=int)
    type_str = request.args.get("type", "")
    opp_type = None
    if type_str:
        try:
            opp_type = OpportunityType(type_str)
        except ValueError:
            opp_type = None

    try:
        pagination = os_.get_opportunities(
            current_user.id, unit_id,
            opp_type=opp_type, open_only=True, page=page,
        )
    except os_.OpportunityError as exc:
        flash(str(exc), "danger")
        pagination = None

    # Determine whether the viewer can publish (non-student roles only)
    from ...services.rbac_service import get_active_appointment as _appt  # noqa: PLC0415
    can_publish = _appt(current_user.id, "STUDENT", unit_id) is None

    return render_template(
        "opportunities/list.html",
        unit_id=unit_id,
        pagination=pagination,
        opp_types=list(OpportunityType),
        selected_type=type_str,
        can_publish=can_publish,
    )


def _as_utc(dt) -> "datetime":
    """
    Normalise a datetime to UTC-aware regardless of source.

    - None     → None
    - Naive    → interpreted as UTC (SQLite behaviour).
    - Aware    → converted to UTC (PostgreSQL behaviour).

    This helper makes deadline comparisons portable across both databases.
    """
    from datetime import datetime, timezone  # noqa: PLC0415
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@opportunities_bp.route("/<unit_id>/<opp_id>")
@require_active_user
def detail(unit_id: str, opp_id: str):
    _assert_in_unit(unit_id)
    try:
        opp = os_.get_opportunity(opp_id, current_user.id, unit_id)
    except os_.OpportunityError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("opportunities.list_opportunities", unit_id=unit_id))

    is_own = opp.author_id == current_user.id
    # Check if the viewer is a student (can apply for in-app)
    from ...services.rbac_service import get_active_appointment as _appt  # noqa: PLC0415
    is_student = _appt(current_user.id, "STUDENT", unit_id) is not None
    # Determine if user is staff (can publish) — B12 fix
    can_publish = not is_student

    # User's existing application
    user_application = None
    if is_student or not is_own:
        user_application = os_.get_user_application(current_user.id, opp_id)

    from datetime import datetime, timezone  # noqa: PLC0415
    _now_utc = datetime.now(timezone.utc)
    # Compute deadline expiry in Python — avoids any naive/aware comparison in Jinja.
    # Works for both SQLite (naive) and PostgreSQL (aware) returned values.
    deadline_utc = _as_utc(opp.deadline)
    deadline_expired: bool = deadline_utc is not None and deadline_utc < _now_utc

    return render_template(
        "opportunities/detail.html",
        unit_id=unit_id,
        opp=opp,
        is_own=is_own,
        is_student=is_student,
        can_publish=can_publish,
        user_application=user_application,
        deadline_expired=deadline_expired,
    )


@opportunities_bp.route("/<unit_id>/create", methods=["GET", "POST"])
@require_active_user
def create(unit_id: str):
    _assert_in_unit(unit_id)

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        type_str = request.form.get("opp_type", "OTHER")
        eligibility = request.form.get("eligibility", "").strip()
        deadline_str = request.form.get("deadline", "")
        link = request.form.get("link", "").strip()

        try:
            opp_type = OpportunityType(type_str)
        except ValueError:
            opp_type = OpportunityType.OTHER

        deadline = _parse_dt(deadline_str)

        try:
            opp = os_.create_opportunity(
                author_id=current_user.id,
                unit_id=unit_id,
                title=title,
                description=description,
                opp_type=opp_type,
                eligibility=eligibility or None,
                deadline=deadline,
                link=link or None,
            )
            flash(f"Opportunity '{opp.title}' posted.", "success")
            return redirect(url_for("opportunities.detail", unit_id=unit_id, opp_id=opp.id))
        except os_.OpportunityError as exc:
            flash(str(exc), "danger")

    return render_template(
        "opportunities/create.html",
        unit_id=unit_id,
        opp_types=list(OpportunityType),
    )


@opportunities_bp.route("/<unit_id>/<opp_id>/edit", methods=["POST"])
@require_active_user
def edit(unit_id: str, opp_id: str):
    _assert_in_unit(unit_id)
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    eligibility = request.form.get("eligibility", "").strip()
    deadline_str = request.form.get("deadline", "")
    link = request.form.get("link", "").strip()

    try:
        os_.update_opportunity(
            editor_id=current_user.id,
            opp_id=opp_id,
            unit_id=unit_id,
            title=title or None,
            description=description or None,
            eligibility=eligibility or None,
            deadline=_parse_dt(deadline_str),
            link=link or None,
        )
        flash("Opportunity updated.", "success")
    except os_.OpportunityError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("opportunities.detail", unit_id=unit_id, opp_id=opp_id))


@opportunities_bp.route("/<unit_id>/<opp_id>/close", methods=["POST"])
@require_active_user
def close(unit_id: str, opp_id: str):
    _assert_in_unit(unit_id)
    try:
        os_.update_opportunity(
            editor_id=current_user.id,
            opp_id=opp_id,
            unit_id=unit_id,
            status=OpportunityStatus.CLOSED,
        )
        flash("Opportunity closed.", "info")
    except os_.OpportunityError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("opportunities.detail", unit_id=unit_id, opp_id=opp_id))


@opportunities_bp.route("/<unit_id>/<opp_id>/delete", methods=["POST"])
@require_active_user
def delete(unit_id: str, opp_id: str):
    _assert_in_unit(unit_id)
    try:
        os_.delete_opportunity(current_user.id, opp_id, unit_id)
        flash("Opportunity deleted.", "info")
    except os_.OpportunityError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("opportunities.list_opportunities", unit_id=unit_id))


@opportunities_bp.route("/<unit_id>/<opp_id>/apply", methods=["POST"])
@require_active_user
def apply(unit_id: str, opp_id: str):
    """Submit an in-app application for an opportunity."""
    _assert_in_unit(unit_id)
    cover_note = request.form.get("cover_note", "").strip() or None
    try:
        os_.apply_to_opportunity(current_user.id, opp_id, unit_id, cover_note=cover_note)
        flash("Your application has been submitted.", "success")
    except (os_.OpportunityError, os_.ApplicationError) as exc:
        flash(str(exc), "danger")
    return redirect(url_for("opportunities.detail", unit_id=unit_id, opp_id=opp_id))


@opportunities_bp.route("/<unit_id>/<opp_id>/withdraw/<app_id>", methods=["POST"])
@require_active_user
def withdraw(unit_id: str, opp_id: str, app_id: str):
    """Withdraw an in-app application."""
    _assert_in_unit(unit_id)
    try:
        os_.withdraw_application(current_user.id, app_id)
        flash("Your application has been withdrawn.", "info")
    except (os_.OpportunityError, os_.ApplicationError) as exc:
        flash(str(exc), "danger")
    return redirect(url_for("opportunities.detail", unit_id=unit_id, opp_id=opp_id))


@opportunities_bp.route("/<unit_id>/<opp_id>/applications")
@require_active_user
def applications(unit_id: str, opp_id: str):
    """View applications for an opportunity (publisher/Principal only)."""
    _assert_in_unit(unit_id)
    try:
        page = request.args.get("page", 1, type=int)
        pagination = os_.get_opportunity_applications(current_user.id, opp_id, unit_id, page=page)
        opp = os_.get_opportunity(opp_id, current_user.id, unit_id)
    except (os_.OpportunityError, os_.ApplicationError) as exc:
        flash(str(exc), "danger")
        return redirect(url_for("opportunities.list_opportunities", unit_id=unit_id))
    return render_template(
        "opportunities/applications.html",
        unit_id=unit_id,
        opp=opp,
        pagination=pagination,
    )


@opportunities_bp.route("/<unit_id>/<opp_id>/applications/<app_id>/status", methods=["POST"])
@require_active_user
def update_application_status(unit_id: str, opp_id: str, app_id: str):
    """Publisher updates an application's status."""
    _assert_in_unit(unit_id)
    from ...models.activity import ApplicationStatus  # noqa: PLC0415
    status_str = request.form.get("status", "")
    try:
        new_status = ApplicationStatus(status_str)
        os_.update_application_status(current_user.id, app_id, unit_id, new_status)
        flash(f"Application status updated to {new_status.value}.", "success")
    except (ValueError, os_.OpportunityError, os_.ApplicationError) as exc:
        flash(str(exc) if isinstance(exc, (os_.OpportunityError, os_.ApplicationError)) else "Invalid status.", "danger")
    return redirect(url_for("opportunities.applications", unit_id=unit_id, opp_id=opp_id))
