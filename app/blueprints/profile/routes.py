"""
CampusConnect — app/blueprints/profile/routes.py

Profile view, edit, photo upload, photo serve routes.

URL scheme (explicit unit_id in every path):
  GET  /profile/<unit_id>/<user_uuid>          view profile
  GET  /profile/<unit_id>/<user_uuid>/edit      edit form
  POST /profile/<unit_id>/<user_uuid>/edit      submit edit
  POST /profile/<unit_id>/<user_uuid>/photo     upload photo
  GET  /profile/photo/<filename>                serve photo (access-controlled)
  GET  /profile/me                              redirect to own profile
"""

from __future__ import annotations

import os
import re

from flask import (
    abort, current_app, flash, redirect, render_template,
    request, send_file, url_for,
)
from flask_login import current_user

from . import profile_bp
from ...extensions import db
from ...models.profile import StudentProfile, FacultyProfile, ProfileVisibility
from ...models.user import User, AccountStatus
from ...services import profile_service
from ...services.rbac_service import (
    require_active_user, get_active_appointment_any_role,
)

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_PHOTO_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.jpg$",
    re.IGNORECASE,
)


def _resolve_profile(unit_id: str, user_uuid: str):
    """Return the StudentProfile or FacultyProfile for (unit, user), or None."""
    sp = StudentProfile.query.filter_by(user_id=user_uuid, unit_id=unit_id).first()
    if sp:
        return sp
    fp = FacultyProfile.query.filter_by(user_id=user_uuid, unit_id=unit_id).first()
    return fp


# ── /profile/me ───────────────────────────────────────────────────────────────

@profile_bp.route("/me")
@require_active_user
def profile_me():
    """Redirect to own profile, or show unit selector for multi-unit faculty."""
    uid = current_user.id

    # Student: one profile, one unit
    sp = StudentProfile.query.filter_by(user_id=uid).first()
    if sp:
        return redirect(url_for("profile.view_profile", unit_id=sp.unit_id, user_uuid=uid))

    # Faculty: may have multiple unit profiles
    fps = FacultyProfile.query.filter_by(user_id=uid).all()
    if len(fps) == 1:
        return redirect(url_for("profile.view_profile", unit_id=fps[0].unit_id, user_uuid=uid))
    if len(fps) > 1:
        return render_template("profile/unit_selector.html", profiles=fps)

    # No profile at all — redirect to appropriate onboarding
    from ...services.profile_service import get_viewer_unit_ids  # noqa: PLC0415
    unit_ids = get_viewer_unit_ids(uid)
    if unit_ids:
        return redirect(url_for("auth.faculty_profiles_dashboard"))
    return redirect(url_for("auth.onboarding"))


# ── View profile ──────────────────────────────────────────────────────────────

@profile_bp.route("/<unit_id>/<user_uuid>")
@require_active_user
def view_profile(unit_id: str, user_uuid: str):
    if not _UUID_RE.match(unit_id) or not _UUID_RE.match(user_uuid):
        abort(404)

    profile = _resolve_profile(unit_id, user_uuid)
    if profile is None:
        abort(404)

    # Profile owner must be ACTIVE (unconditional, no owner exception)
    owner = db.session.get(User, profile.user_id)
    if owner is None or owner.account_status != AccountStatus.ACTIVE:
        abort(404)

    # Viewer must have an active appointment in this unit
    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)

    view = profile_service.build_profile_view(profile, current_user.id)
    template = "profile/faculty.html" if isinstance(profile, FacultyProfile) else "profile/student.html"

    # --- Relationship state for action buttons on other users' profiles ---
    from ...models.social import Block, Connection, ConnectionStatus  # noqa: PLC0415
    rel = {
        "is_blocked_by_me": False,     # current_user blocked profile owner
        "is_blocking_me": False,        # profile owner blocked current_user
        "connection": None,             # Connection row or None
        "connection_state": None,       # 'connected'|'pending_sent'|'pending_received'|None
        "can_message": False,
    }
    if not view.is_own_profile:
        # Block state
        rel["is_blocked_by_me"] = Block.query.filter_by(
            blocker_id=current_user.id, blocked_id=user_uuid
        ).first() is not None
        rel["is_blocking_me"] = Block.query.filter_by(
            blocker_id=user_uuid, blocked_id=current_user.id
        ).first() is not None

        # Connection state
        from ...services.connection_service import canonical_pair  # noqa: PLC0415
        a, b = canonical_pair(current_user.id, user_uuid)
        conn = Connection.query.filter_by(user_a_id=a, user_b_id=b).first()
        rel["connection"] = conn
        if conn:
            if conn.status == ConnectionStatus.ACCEPTED:
                rel["connection_state"] = "connected"
            elif conn.status == ConnectionStatus.PENDING:
                if conn.initiator_id == current_user.id:
                    rel["connection_state"] = "pending_sent"
                else:
                    rel["connection_state"] = "pending_received"

        # Messaging eligibility
        if not rel["is_blocked_by_me"] and not rel["is_blocking_me"]:
            from ...services.connection_service import check_eligibility, EligibilityResult  # noqa: PLC0415
            eligibility = check_eligibility(current_user.id, user_uuid, unit_id)
            rel["can_message"] = eligibility == EligibilityResult.ALLOWED

    # M8: messaging eligibility and mentorship state for faculty profiles
    can_message = rel["can_message"]
    mentorship_state = None  # None | 'pending' | 'accepted' | 'can_request'
    if isinstance(profile, FacultyProfile) and not view.is_own_profile:
        # Determine mentorship state for the student viewer
        from ...services.rbac_service import get_active_appointment as _get_appt  # noqa: PLC0415
        viewer_is_student = _get_appt(current_user.id, "STUDENT", unit_id) is not None
        if viewer_is_student:
            from ...models.activity import MentorshipRequest, MentorshipStatus  # noqa: PLC0415
            existing = MentorshipRequest.query.filter_by(
                unit_id=unit_id,
                student_id=current_user.id,
                faculty_id=user_uuid,
            ).filter(
                MentorshipRequest.status.in_([
                    MentorshipStatus.PENDING, MentorshipStatus.ACCEPTED
                ])
            ).first()
            if existing:
                mentorship_state = existing.status.value.lower()
            else:
                mentorship_state = "can_request"

    return render_template(
        template,
        view=view,
        unit_id=unit_id,
        rel=rel,
        can_message=can_message,
        mentorship_state=mentorship_state,
    )


# ── Edit profile ──────────────────────────────────────────────────────────────

@profile_bp.route("/<unit_id>/<user_uuid>/edit", methods=["GET", "POST"])
@require_active_user
def edit_profile(unit_id: str, user_uuid: str):
    if not _UUID_RE.match(unit_id) or not _UUID_RE.match(user_uuid):
        abort(404)

    profile = _resolve_profile(unit_id, user_uuid)
    if profile is None:
        abort(404)

    # Only the owner may edit
    if profile.user_id != current_user.id:
        abort(403)

    # Viewer must have an active appointment in this unit
    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)

    error = None
    if request.method == "POST":
        display_name = request.form.get("display_name", "")
        name, err = profile_service.validate_display_name(display_name)
        if err:
            error = err
        else:
            try:
                if isinstance(profile, StudentProfile):
                    profile.display_name  = name
                    profile.bio           = profile_service._clean_text(request.form.get("bio", ""))
                    profile.skills        = profile_service._clean_csv(request.form.get("skills", ""))
                    profile.interests     = profile_service._clean_csv(request.form.get("interests", ""))
                    profile.portfolio_url = profile_service._clean_url(request.form.get("portfolio_url", ""))
                    profile.visibility_bio       = _vis(request.form.get("visibility_bio"))
                    profile.visibility_skills    = _vis(request.form.get("visibility_skills"))
                    profile.visibility_interests = _vis(request.form.get("visibility_interests"))
                    profile.visibility_portfolio = _vis(request.form.get("visibility_portfolio"))
                    profile.visibility_photo     = _vis(request.form.get("visibility_photo"))
                elif isinstance(profile, FacultyProfile):
                    profile.display_name              = name
                    profile.professional_bio          = profile_service._clean_text(request.form.get("professional_bio", ""))
                    profile.expertise                 = profile_service._clean_csv(request.form.get("expertise", ""))
                    profile.research_interests        = profile_service._clean_csv(request.form.get("research_interests", ""))
                    profile.portfolio_url             = profile_service._clean_url(request.form.get("portfolio_url", ""))
                    profile.self_reported_designation = profile_service._clean_text(
                        request.form.get("self_reported_designation", ""), max_len=120
                    )
                    profile.visibility_bio       = _vis(request.form.get("visibility_bio"))
                    profile.visibility_expertise = _vis(request.form.get("visibility_expertise"))
                    profile.visibility_research  = _vis(request.form.get("visibility_research"))
                    profile.visibility_portfolio = _vis(request.form.get("visibility_portfolio"))
                    profile.visibility_photo     = _vis(request.form.get("visibility_photo"))
                db.session.commit()
                flash("Profile updated.", "success")
                return redirect(url_for("profile.view_profile", unit_id=unit_id, user_uuid=current_user.id))
            except Exception as exc:
                db.session.rollback()
                error = f"Update failed: {exc}"

    view = profile_service.build_profile_view(profile, current_user.id)
    template = "profile/edit_faculty.html" if isinstance(profile, FacultyProfile) else "profile/edit_student.html"
    return render_template(template, view=view, profile=profile, unit_id=unit_id, error=error)


def _vis(val: str | None) -> ProfileVisibility:
    try:
        return ProfileVisibility(val)
    except (ValueError, TypeError):
        return ProfileVisibility.UNIT_ONLY


# ── Photo upload ──────────────────────────────────────────────────────────────

@profile_bp.route("/<unit_id>/<user_uuid>/photo", methods=["POST"])
@require_active_user
def upload_photo(unit_id: str, user_uuid: str):
    if not _UUID_RE.match(unit_id) or not _UUID_RE.match(user_uuid):
        abort(404)

    profile = _resolve_profile(unit_id, user_uuid)
    if profile is None:
        abort(404)

    if profile.user_id != current_user.id:
        abort(403)

    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)

    file = request.files.get("photo")
    if not file or not file.filename:
        flash("No file selected.", "warning")
        return redirect(url_for("profile.edit_profile", unit_id=unit_id, user_uuid=current_user.id))

    try:
        image_bytes = profile_service.validate_and_process_image(file)
        profile_service.replace_profile_photo(profile, image_bytes)
        flash("Photo updated.", "success")
    except ValueError as exc:
        flash(str(exc), "danger")

    return redirect(url_for("profile.view_profile", unit_id=unit_id, user_uuid=current_user.id))


# ── Serve photo ───────────────────────────────────────────────────────────────

@profile_bp.route("/photo/<filename>")
@require_active_user
def serve_photo(filename: str):
    safe = os.path.basename(filename)
    if not _PHOTO_RE.match(safe):
        abort(400)

    profile = (
        StudentProfile.query.filter_by(photo_filename=safe).first()
        or FacultyProfile.query.filter_by(photo_filename=safe).first()
    )
    if profile is None:
        abort(404)

    # Owner must be ACTIVE — unconditional
    owner = db.session.get(User, profile.user_id)
    if owner is None or owner.account_status != AccountStatus.ACTIVE:
        abort(404)

    # Viewer must have an appointment in the photo owner's unit
    if get_active_appointment_any_role(current_user.id, profile.unit_id) is None:
        abort(403)

    # Visibility check
    if profile.user_id != current_user.id:
        if profile.visibility_photo == ProfileVisibility.PRIVATE:
            abort(403)

    upload_folder = current_app.config.get("UPLOAD_FOLDER", "uploads")
    filepath = os.path.join(upload_folder, "profile_photos", safe)
    if not os.path.isfile(filepath):
        abort(404)

    response = send_file(filepath, mimetype="image/jpeg")
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
