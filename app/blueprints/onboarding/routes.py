"""
CampusConnect — app/blueprints/onboarding/routes.py

Milestone 10: Onboarding & PWA

URL prefix: /onboarding

Routes
──────
GET  /onboarding/                         — role selector (if multiple wizard roles)
GET  /onboarding/wizard/<role_name>       — render wizard for a specific role
POST /onboarding/wizard/<role_name>/step  — mark a step seen (CSRF protected)
POST /onboarding/wizard/<role_name>/complete — mark wizard complete (CSRF protected)
POST /onboarding/wizard/<role_name>/skip  — skip wizard = also marks complete
POST /onboarding/wizard/<role_name>/reset — reset wizard progress (replay)
GET  /onboarding/help                     — tutorial centre (all roles, replay)

Security
────────
- @require_active_user on all routes — ACTIVE account required
- Wizard role validated against user's actual role_appointments
- Step IDs validated against WIZARD_STEPS for the role
- User can only modify their own progress
- Reset/replay only affects current user's selected role
"""

from __future__ import annotations

from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import current_user

from . import onboarding_bp
from ...extensions import db
from ...services.rbac_service import require_active_user
from ...services.tutorial_service import (
    TutorialError,
    WIZARD_STEPS,
    WizardRole,
    get_or_create_progress,
    get_active_wizard_roles,
    mark_step_seen,
    complete_wizard,
    reset_wizard,
)


# ── Role-selector / entry point ───────────────────────────────────────────────

@onboarding_bp.route("/")
@require_active_user
def index():
    """
    If the user has only one wizard role, redirect to that wizard immediately.
    If multiple, show a role-selector page.
    """
    roles = get_active_wizard_roles(current_user.id)
    if not roles:
        flash("No onboarding wizard is available for your current role.", "info")
        return redirect(url_for("auth.dashboard_redirect"))
    if len(roles) == 1:
        return redirect(url_for("onboarding.wizard", role_name=roles[0].value))
    return render_template("onboarding/role_select.html", roles=roles)


# ── Wizard ────────────────────────────────────────────────────────────────────

@onboarding_bp.route("/wizard/<role_name>")
@require_active_user
def wizard(role_name: str):
    """Render the step-by-step wizard for the given role."""
    _validate_role_access(role_name)
    try:
        progress = get_or_create_progress(current_user.id, role_name)
        db.session.commit()
    except TutorialError:
        abort(404)

    steps   = WIZARD_STEPS[WizardRole(role_name)]
    seen    = set(progress.steps_seen.split(",")) if progress.steps_seen else set()
    seen.discard("")

    # Determine the first unseen step (or last if all seen)
    current_step = steps[0]
    for s in steps:
        if s not in seen:
            current_step = s
            break

    return render_template(
        f"onboarding/wizard_{role_name.lower()}.html",
        progress     = progress,
        steps        = steps,
        seen         = seen,
        current_step = current_step,
        role_name    = role_name,
    )


@onboarding_bp.route("/wizard/<role_name>/step", methods=["POST"])
@require_active_user
def mark_step(role_name: str):
    """Mark a step as seen.  CSRF protected via Flask-WTF global protection."""
    _validate_role_access(role_name)
    step_id = request.form.get("step_id", "").strip()
    if not step_id:
        abort(400)
    try:
        progress = get_or_create_progress(current_user.id, role_name)
        mark_step_seen(progress, step_id)
        db.session.commit()
    except TutorialError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("onboarding.wizard", role_name=role_name))


@onboarding_bp.route("/wizard/<role_name>/complete", methods=["POST"])
@require_active_user
def complete(role_name: str):
    """Mark the wizard as complete."""
    _validate_role_access(role_name)
    try:
        progress = get_or_create_progress(current_user.id, role_name)
        complete_wizard(progress)
        db.session.commit()
        flash("Onboarding complete! You can replay it anytime from the Help Centre.", "success")
    except TutorialError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("auth.dashboard_redirect"))


@onboarding_bp.route("/wizard/<role_name>/skip", methods=["POST"])
@require_active_user
def skip(role_name: str):
    """Skip the wizard — equivalent to completing it."""
    _validate_role_access(role_name)
    try:
        progress = get_or_create_progress(current_user.id, role_name)
        complete_wizard(progress)
        db.session.commit()
        flash("Onboarding skipped. You can replay it anytime from the Help Centre.", "info")
    except TutorialError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("auth.dashboard_redirect"))


@onboarding_bp.route("/defer", methods=["POST"])
@require_active_user
def defer():
    """
    Defer the onboarding wizard for the current session.

    Sets a session flag so that dashboard_redirect does not intercept with
    the wizard until the user logs out and back in.  Does NOT mark any
    wizard as complete — the user is simply reminded on next login.
    """
    from flask import session  # noqa: PLC0415
    session["wizard_deferred"] = True
    flash("Onboarding deferred. You can start it anytime from the Help Centre.", "info")
    return redirect(url_for("auth.dashboard_redirect"))


@onboarding_bp.route("/wizard/<role_name>/reset", methods=["POST"])
@require_active_user
def reset(role_name: str):
    """Reset (replay) wizard progress for the given role."""
    _validate_role_access(role_name)
    try:
        progress = get_or_create_progress(current_user.id, role_name)
        reset_wizard(progress)
        db.session.commit()
        flash("Wizard progress reset. Starting from the beginning.", "info")
    except TutorialError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("onboarding.help"))
    return redirect(url_for("onboarding.wizard", role_name=role_name))


# ── Help / tutorial centre ────────────────────────────────────────────────────

@onboarding_bp.route("/help")
@require_active_user
def help():
    """
    Tutorial centre — shows all wizard roles the user has, their completion
    status, and replay/reset links.  Authenticated ACTIVE users only.
    """
    roles = get_active_wizard_roles(current_user.id)
    progress_map = {}
    for role in roles:
        prog = get_or_create_progress(current_user.id, role.value)
        db.session.commit()
        seen = set(prog.steps_seen.split(",")) if prog.steps_seen else set()
        seen.discard("")
        progress_map[role.value] = {
            "progress": prog,
            "steps"   : WIZARD_STEPS[role],
            "seen"    : seen,
            "total"   : len(WIZARD_STEPS[role]),
            "done"    : len(seen),
        }
    return render_template("onboarding/help.html", roles=roles, progress_map=progress_map)


# ── Helper ────────────────────────────────────────────────────────────────────

def _validate_role_access(role_name: str) -> None:
    """
    Abort 403 if the current user does not hold an active appointment for
    the requested wizard role.  Also aborts 404 for unknown role names.
    """
    # Validate role_name is a known WizardRole
    try:
        WizardRole(role_name)
    except ValueError:
        abort(404)

    # Validate user actually holds this role
    active_roles = get_active_wizard_roles(current_user.id)
    active_role_values = {r.value for r in active_roles}
    if role_name not in active_role_values:
        abort(403)
