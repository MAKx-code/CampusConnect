"""
CampusConnect — app/blueprints/teams/routes.py

Team Rooms routes.

Routes
──────
GET  /teams/<unit_id>/                            — dashboard: my teams + invitations
GET  /teams/<unit_id>/discover                    — team discovery / search
GET  /teams/<unit_id>/create                      — create form
POST /teams/<unit_id>/create                      — submit create
GET  /teams/<unit_id>/search-students             — AJAX: student search for invite autocomplete
GET  /teams/<unit_id>/poll-dashboard              — AJAX: dashboard live-update state token
GET  /teams/<unit_id>/<team_id>                   — team detail
GET  /teams/<unit_id>/<team_id>/poll-state        — AJAX: team detail live-update state token
POST /teams/<unit_id>/<team_id>/edit              — update team info
POST /teams/<unit_id>/<team_id>/invite            — send invitation
POST /teams/<unit_id>/<team_id>/invitation/<inv_id>/accept   — accept
POST /teams/<unit_id>/<team_id>/invitation/<inv_id>/reject   — reject
POST /teams/<unit_id>/<team_id>/join              — submit join request
POST /teams/<unit_id>/<team_id>/request/<req_id>/approve     — approve
POST /teams/<unit_id>/<team_id>/request/<req_id>/reject      — reject
POST /teams/<unit_id>/<team_id>/member/<member_id>/remove    — remove member
POST /teams/<unit_id>/<team_id>/leave             — leave team
POST /teams/<unit_id>/<team_id>/transfer          — transfer leadership
POST /teams/<unit_id>/<team_id>/mentor/assign     — assign mentor
POST /teams/<unit_id>/<team_id>/mentor/<rel_id>/remove       — remove mentor
POST /teams/<unit_id>/<team_id>/delete            — soft-delete team (leader only)

Security:
  - @require_active_user on every route.
  - Unit boundary: viewer must have an active appointment in unit_id.
  - All sensitive operations re-validated in team_service.
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timezone

from flask import render_template, redirect, url_for, request, flash, abort, current_app, jsonify
from flask_login import current_user

from . import teams_bp
from ...services.rbac_service import require_active_user, get_active_appointment_any_role
from ...services import team_service as ts
from ...services.profile_service import validate_and_process_image
from ...models.team import TeamCategory, RecruitmentStatus, MentorRole, TeamMemberRole
from ...extensions import db


def _to_utc_aware(dt: datetime) -> datetime:
    """
    Return a timezone-aware UTC datetime regardless of whether *dt* is
    timezone-aware (PostgreSQL behaviour with DateTime(timezone=True)) or
    timezone-naive (SQLite behaviour where tzinfo is stripped on write).

    - Naive datetime  → assumed UTC; attach timezone.utc (no conversion).
    - Aware datetime  → convert to UTC via astimezone(timezone.utc).

    Used to produce a consistent aware-UTC value for server-side comparisons so
    that ``team.recruitment_deadline`` comparisons are always aware-vs-aware
    on both SQLite and PostgreSQL.
    """
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

_log = logging.getLogger(__name__)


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


BANNER_SUBDIR = "team_banners"
MAX_BANNER_BYTES = 2 * 1024 * 1024  # 2 MB (reuse profile limit)


def _save_banner(image_bytes: bytes) -> str:
    """Write validated banner bytes to disk. Returns safe filename."""
    upload_folder = current_app.config.get("UPLOAD_FOLDER", "uploads")
    subdir = os.path.join(upload_folder, BANNER_SUBDIR)
    os.makedirs(subdir, exist_ok=True)
    filename = f"{uuid.uuid4()}.jpg"
    filepath = os.path.join(subdir, filename)
    with open(filepath, "wb") as fh:
        fh.write(image_bytes)
    return filename


def _try_delete_banner(filename: str) -> None:
    """Attempt to delete a banner file from disk; log failure, do not raise."""
    upload_folder = current_app.config.get("UPLOAD_FOLDER", "uploads")
    filepath = os.path.join(upload_folder, BANNER_SUBDIR, filename)
    try:
        os.remove(filepath)
    except OSError as exc:
        _log.warning("Could not delete old banner %s: %s", filename, exc)


def _assert_in_unit(unit_id: str) -> None:
    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)


def _is_student_in_unit(user_id: str, unit_id: str) -> bool:
    from ...services.rbac_service import get_active_appointment  # noqa: PLC0415
    return get_active_appointment(user_id, "STUDENT", unit_id) is not None


def _get_display_name(user_id: str) -> str:
    from ...models.profile import StudentProfile, FacultyProfile  # noqa: PLC0415
    sp = StudentProfile.query.filter_by(user_id=user_id).first()
    if sp and sp.display_name:
        return sp.display_name
    fp = FacultyProfile.query.filter_by(user_id=user_id).first()
    if fp and fp.display_name:
        return fp.display_name
    return user_id[:8]


# ── Dashboard ─────────────────────────────────────────────────────────────────

@teams_bp.route("/<unit_id>/")
@require_active_user
def dashboard(unit_id: str):
    _assert_in_unit(unit_id)
    my_teams = ts.get_my_teams(current_user.id, unit_id)
    invitations = ts.get_my_invitations(current_user.id, unit_id)
    my_requests = ts.get_my_join_requests(current_user.id, unit_id)
    is_student = _is_student_in_unit(current_user.id, unit_id)

    # Enrich invitations with team names
    inv_data = []
    for inv in invitations:
        team = db.session.get(ts.Team, inv.team_id)
        inv_data.append({"inv": inv, "team": team})

    # Enrich join requests with team names
    req_data = []
    for req in my_requests:
        team = db.session.get(ts.Team, req.team_id)
        req_data.append({"req": req, "team": team})

    return render_template(
        "teams/dashboard.html",
        unit_id=unit_id,
        my_teams=my_teams,
        invitations=inv_data,
        my_requests=req_data,
        is_student=is_student,
    )


# ── Discover ──────────────────────────────────────────────────────────────────

@teams_bp.route("/<unit_id>/discover")
@require_active_user
def discover(unit_id: str):
    _assert_in_unit(unit_id)
    q = request.args.get("q", "").strip()
    category_str = request.args.get("category", "")
    skills = request.args.get("skills", "").strip()
    open_only = request.args.get("open_only", "1") == "1"

    category = None
    if category_str:
        try:
            category = TeamCategory(category_str)
        except ValueError:
            category = None

    try:
        teams = ts.discover_teams(
            viewer_id=current_user.id,
            unit_id=unit_id,
            category=category,
            skills=skills or None,
            open_only=open_only,
            q=q or None,
        )
    except ts.TeamError as exc:
        flash(str(exc), "danger")
        teams = []

    return render_template(
        "teams/discover.html",
        unit_id=unit_id,
        teams=teams,
        q=q,
        category=category_str,
        skills=skills,
        open_only=open_only,
        categories=list(TeamCategory),
        # `now` and `utc_aware` are injected by the app context processor
    )


# ── Create ────────────────────────────────────────────────────────────────────

@teams_bp.route("/<unit_id>/create", methods=["GET", "POST"])
@require_active_user
def create_team(unit_id: str):
    _assert_in_unit(unit_id)
    if not _is_student_in_unit(current_user.id, unit_id):
        flash("Only verified students can create Team Rooms.", "danger")
        return redirect(url_for("teams.dashboard", unit_id=unit_id))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()
        category_str = request.form.get("category", "OTHER")
        skills = request.form.get("skills_required", "").strip()
        deadline = _parse_dt(request.form.get("recruitment_deadline", ""))
        try:
            max_members = int(request.form.get("max_members", "10"))
        except ValueError:
            max_members = 10
        try:
            category = TeamCategory(category_str)
        except ValueError:
            category = TeamCategory.OTHER
        try:
            team = ts.create_team(
                creator_id=current_user.id,
                unit_id=unit_id,
                name=name,
                description=description or None,
                category=category,
                skills_required=skills or None,
                max_members=max_members,
                recruitment_deadline=deadline,
            )
            flash(f"Team '{team.name}' created successfully!", "success")
            return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team.id))
        except ts.TeamError as exc:
            flash(str(exc), "danger")

    return render_template(
        "teams/create.html",
        unit_id=unit_id,
        categories=list(TeamCategory),
    )


# ── Team detail ───────────────────────────────────────────────────────────────

@teams_bp.route("/<unit_id>/<team_id>")
@require_active_user
def team_detail(unit_id: str, team_id: str):
    _assert_in_unit(unit_id)
    try:
        team = ts.get_team(team_id, unit_id, current_user.id)
    except ts.TeamError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("teams.dashboard", unit_id=unit_id))

    members = list(team.members.all())
    mentors = list(team.mentor_relationships.all())
    is_leader = any(
        m.user_id == current_user.id and m.role == TeamMemberRole.LEADER
        for m in members
    )
    is_member = any(m.user_id == current_user.id for m in members)
    is_student = _is_student_in_unit(current_user.id, unit_id)

    # For leader: pending join requests
    pending_requests = []
    if is_leader:
        pending_requests = ts.TeamJoinRequest.query.filter_by(
            team_id=team_id, status=ts.JoinRequestStatus.PENDING
        ).all()

    # Enrich member list with display names
    member_data = []
    for m in members:
        member_data.append({
            "member": m,
            "display_name": _get_display_name(m.user_id),
        })

    mentor_data = []
    for rel in mentors:
        mentor_data.append({
            "rel": rel,
            "display_name": _get_display_name(rel.faculty_id),
        })

    request_data = []
    for r in pending_requests:
        request_data.append({
            "req": r,
            "display_name": _get_display_name(r.requester_id),
        })

    # Check if current user has a pending join request for this team
    existing_request = None
    if is_student and not is_member:
        existing_request = ts.TeamJoinRequest.query.filter_by(
            team_id=team_id,
            requester_id=current_user.id,
            status=ts.JoinRequestStatus.PENDING,
        ).first()

    # Check if current user has a pending invitation for this team
    existing_invitation = None
    if is_student and not is_member:
        existing_invitation = ts.TeamInvitation.query.filter_by(
            team_id=team_id,
            invitee_id=current_user.id,
            status=ts.InvitationStatus.PENDING,
        ).first()

    return render_template(
        "teams/detail.html",
        unit_id=unit_id,
        team=team,
        member_data=member_data,
        mentor_data=mentor_data,
        request_data=request_data,
        is_leader=is_leader,
        is_member=is_member,
        is_student=is_student,
        existing_request=existing_request,
        existing_invitation=existing_invitation,
        categories=list(TeamCategory),
        MentorRole=MentorRole,
        # `now` and `utc_aware` are injected by the app context processor
    )


# ── Edit team ─────────────────────────────────────────────────────────────────

@teams_bp.route("/<unit_id>/<team_id>/edit", methods=["POST"])
@require_active_user
def edit_team(unit_id: str, team_id: str):
    _assert_in_unit(unit_id)
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()
    category_str = request.form.get("category", "")
    skills = request.form.get("skills_required", "").strip()
    recruitment_str = request.form.get("recruitment_status", "")
    try:
        max_members = int(request.form.get("max_members", "10"))
    except ValueError:
        max_members = None

    category = None
    if category_str:
        try:
            category = TeamCategory(category_str)
        except ValueError:
            pass

    recruitment_status = None
    if recruitment_str:
        try:
            recruitment_status = RecruitmentStatus(recruitment_str)
        except ValueError:
            pass

    deadline_str = request.form.get("recruitment_deadline", "")
    clear_deadline = request.form.get("clear_deadline") == "on"
    deadline = _parse_dt(deadline_str) if not clear_deadline else None

    try:
        ts.update_team(
            leader_id=current_user.id,
            team_id=team_id,
            unit_id=unit_id,
            name=name or None,
            description=description or None,
            category=category,
            skills_required=skills or None,
            max_members=max_members,
            recruitment_status=recruitment_status,
            recruitment_deadline=deadline,
            clear_deadline=clear_deadline,
        )
        flash("Team updated.", "success")
    except ts.TeamError as exc:
        flash(str(exc), "danger")

    return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


# ── Student search (AJAX) ─────────────────────────────────────────────────────

@teams_bp.route("/<unit_id>/search-students")
@require_active_user
def search_students(unit_id: str):
    """
    Return up to 10 active students in unit_id whose display_name or email
    matches the ``q`` query parameter (case-insensitive substring).

    Excludes the current user from results.

    Response: JSON array of {user_id, display_name, email} objects.
    Restricted to authenticated unit members only (leader gate enforced by
    the invite form; this endpoint only requires unit membership).
    """
    _assert_in_unit(unit_id)
    q = request.args.get("q", "").strip()
    if not q or len(q) < 2:
        return jsonify([])

    from ...models.profile import StudentProfile  # noqa: PLC0415
    from ...models.user import User, AccountStatus  # noqa: PLC0415
    from ...models.rbac import RoleAppointment, AppointmentStatus, Role  # noqa: PLC0415
    from datetime import datetime, timezone as _tz  # noqa: PLC0415
    now = datetime.now(_tz.utc)

    # Subquery: user_ids that have an ACTIVE STUDENT appointment in this unit
    eligible = (
        db.session.query(RoleAppointment.user_id)
        .join(Role, RoleAppointment.role_id == Role.id)
        .filter(
            RoleAppointment.unit_id == unit_id,
            RoleAppointment.status == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            Role.name == "STUDENT",
        )
        .filter(
            (RoleAppointment.effective_until.is_(None))
            | (RoleAppointment.effective_until > now)
        )
        .subquery()
    )

    pattern = f"%{q}%"
    rows = (
        db.session.query(StudentProfile.user_id, StudentProfile.display_name, User.email)
        .join(User, StudentProfile.user_id == User.id)
        .filter(
            StudentProfile.unit_id == unit_id,
            StudentProfile.user_id.in_(db.select(eligible.c.user_id)),
            User.account_status == AccountStatus.ACTIVE,
            StudentProfile.user_id != current_user.id,
            db.or_(
                StudentProfile.display_name.ilike(pattern),
                User.email.ilike(pattern),
            ),
        )
        .order_by(StudentProfile.display_name)
        .limit(10)
        .all()
    )

    return jsonify([
        {"user_id": r[0], "display_name": r[1], "email": r[2]}
        for r in rows
    ])


# ── Live-update polling endpoints ─────────────────────────────────────────────

@teams_bp.route("/<unit_id>/poll-dashboard")
@require_active_user
def poll_dashboard(unit_id: str):
    """
    AJAX: return state data for the Teams dashboard live-update.

    Returns a token (change-detection) plus the full invitation and
    my-teams data needed for targeted DOM updates — no page reload required.

    Response: JSON {token, invitations: [...], my_teams: [...]}
    """
    _assert_in_unit(unit_id)
    invitations = ts.get_my_invitations(current_user.id, unit_id)
    my_teams = ts.get_my_teams(current_user.id, unit_id)

    # Token: pipe-delimited invitation count + each team's member count
    parts = [str(len(invitations))]
    for t in sorted(my_teams, key=lambda t: t.id):
        parts.append(f"{t.id}:{t.members.count()}")
    token = "|".join(parts)

    inv_data = []
    for inv in invitations:
        team = db.session.get(ts.Team, inv.team_id)
        if team:
            inv_data.append({
                "inv_id":    inv.id,
                "team_id":   team.id,
                "team_name": team.name,
                "category":  team.category.value,
                "accept_url": url_for("teams.accept_invitation",
                                      unit_id=unit_id, team_id=team.id,
                                      inv_id=inv.id),
                "reject_url": url_for("teams.reject_invitation",
                                      unit_id=unit_id, team_id=team.id,
                                      inv_id=inv.id),
            })

    teams_data = []
    for t in my_teams:
        mc = t.members.count()
        teams_data.append({
            "team_id":      t.id,
            "name":         t.name,
            "category":     t.category.value,
            "status":       t.recruitment_status.value,
            "member_count": mc,
            "detail_url":   url_for("teams.team_detail",
                                    unit_id=unit_id, team_id=t.id),
        })

    return jsonify({"token": token, "invitations": inv_data, "my_teams": teams_data})


@teams_bp.route("/<unit_id>/<team_id>/poll-state")
@require_active_user
def poll_team_state(unit_id: str, team_id: str):
    """
    AJAX: return state data for a Team detail page live-update.

    Returns a token plus member list and pending join-request list for
    targeted DOM updates — no page reload required.

    Returns 404 JSON {error: "deleted"} if the team is soft-deleted.

    Response: JSON {token, members: [...], pending_requests: [...]}
    """
    _assert_in_unit(unit_id)
    team = db.session.get(ts.Team, team_id)
    if team is None or team.is_deleted or team.unit_id != unit_id:
        return jsonify({"error": "deleted"}), 404

    members = list(ts.TeamMember.query.filter_by(team_id=team_id).all())
    member_count = len(members)

    pending_reqs = ts.TeamJoinRequest.query.filter_by(
        team_id=team_id,
        status=ts.JoinRequestStatus.PENDING,
    ).all()
    pending_req_count = len(pending_reqs)

    has_pending_inv = ts.TeamInvitation.query.filter_by(
        team_id=team_id,
        invitee_id=current_user.id,
        status=ts.InvitationStatus.PENDING,
    ).count() > 0

    token = f"{member_count}|{pending_req_count}|{int(has_pending_inv)}|{team.recruitment_status.value}"

    members_data = [
        {
            "user_id":      m.user_id,
            "display_name": _get_display_name(m.user_id),
            "is_leader":    m.role == TeamMemberRole.LEADER,
            "remove_url":   url_for("teams.remove_member",
                                    unit_id=unit_id, team_id=team_id,
                                    member_id=m.user_id),
        }
        for m in members
    ]

    requests_data = [
        {
            "req_id":       r.id,
            "display_name": _get_display_name(r.requester_id),
            "message":      r.message or "",
            "approve_url":  url_for("teams.approve_join_request",
                                    unit_id=unit_id, team_id=team_id,
                                    req_id=r.id),
            "reject_url":   url_for("teams.reject_join_request",
                                    unit_id=unit_id, team_id=team_id,
                                    req_id=r.id),
        }
        for r in pending_reqs
    ]

    return jsonify({
        "token":           token,
        "members":         members_data,
        "pending_requests": requests_data,
    })


# ── Invite ────────────────────────────────────────────────────────────────────

@teams_bp.route("/<unit_id>/<team_id>/invite", methods=["POST"])
@require_active_user
def send_invitation(unit_id: str, team_id: str):
    _assert_in_unit(unit_id)
    invitee_id = request.form.get("invitee_id", "").strip()
    if not invitee_id:
        flash("Please specify a user to invite.", "danger")
        return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))
    try:
        ts.send_invitation(current_user.id, team_id, unit_id, invitee_id)
        flash("Invitation sent.", "success")
    except ts.TeamError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


@teams_bp.route("/<unit_id>/<team_id>/invitation/<inv_id>/accept", methods=["POST"])
@require_active_user
def accept_invitation(unit_id: str, team_id: str, inv_id: str):
    _assert_in_unit(unit_id)
    # Verify the invitation actually belongs to the team_id in the URL
    inv = db.session.get(ts.TeamInvitation, inv_id)
    if inv is None or inv.team_id != team_id:
        abort(404)
    try:
        ts.accept_invitation(current_user.id, inv_id, unit_id)
        flash("You have joined the team!", "success")
    except ts.TeamError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


@teams_bp.route("/<unit_id>/<team_id>/invitation/<inv_id>/reject", methods=["POST"])
@require_active_user
def reject_invitation(unit_id: str, team_id: str, inv_id: str):
    _assert_in_unit(unit_id)
    # Verify the invitation actually belongs to the team_id in the URL
    inv = db.session.get(ts.TeamInvitation, inv_id)
    if inv is None or inv.team_id != team_id:
        abort(404)
    try:
        ts.reject_invitation(current_user.id, inv_id, unit_id)
        flash("Invitation declined.", "info")
    except ts.TeamError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("teams.dashboard", unit_id=unit_id))


# ── Join requests ─────────────────────────────────────────────────────────────

@teams_bp.route("/<unit_id>/<team_id>/join", methods=["POST"])
@require_active_user
def submit_join_request(unit_id: str, team_id: str):
    _assert_in_unit(unit_id)
    message = request.form.get("message", "").strip()
    try:
        ts.submit_join_request(current_user.id, team_id, unit_id, message or None)
        flash("Join request submitted.", "success")
    except ts.TeamError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


@teams_bp.route("/<unit_id>/<team_id>/request/<req_id>/approve", methods=["POST"])
@require_active_user
def approve_join_request(unit_id: str, team_id: str, req_id: str):
    _assert_in_unit(unit_id)
    # Verify the join request actually belongs to the team_id in the URL
    jreq = db.session.get(ts.TeamJoinRequest, req_id)
    if jreq is None or jreq.team_id != team_id:
        abort(404)
    try:
        ts.approve_join_request(current_user.id, req_id, unit_id)
        flash("Join request approved.", "success")
    except ts.TeamError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


@teams_bp.route("/<unit_id>/<team_id>/request/<req_id>/reject", methods=["POST"])
@require_active_user
def reject_join_request(unit_id: str, team_id: str, req_id: str):
    _assert_in_unit(unit_id)
    # Verify the join request actually belongs to the team_id in the URL
    jreq = db.session.get(ts.TeamJoinRequest, req_id)
    if jreq is None or jreq.team_id != team_id:
        abort(404)
    try:
        ts.reject_join_request(current_user.id, req_id, unit_id)
        flash("Join request rejected.", "info")
    except ts.TeamError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


# ── Membership management ─────────────────────────────────────────────────────

@teams_bp.route("/<unit_id>/<team_id>/member/<member_id>/remove", methods=["POST"])
@require_active_user
def remove_member(unit_id: str, team_id: str, member_id: str):
    _assert_in_unit(unit_id)
    try:
        ts.remove_member(current_user.id, team_id, unit_id, member_id)
        flash("Member removed.", "info")
    except ts.TeamError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


@teams_bp.route("/<unit_id>/<team_id>/leave", methods=["POST"])
@require_active_user
def leave_team(unit_id: str, team_id: str):
    _assert_in_unit(unit_id)
    try:
        ts.leave_team(current_user.id, team_id, unit_id)
        flash("You have left the team.", "info")
        return redirect(url_for("teams.dashboard", unit_id=unit_id))
    except ts.TeamError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


@teams_bp.route("/<unit_id>/<team_id>/delete", methods=["POST"])
@require_active_user
def delete_team(unit_id: str, team_id: str):
    """
    Soft-delete a Team Room.  Only the team leader may delete, and only when
    they are the sole remaining member.  Redirects to the Teams dashboard on
    success; flashes an error and stays on the team detail page on failure.
    """
    _assert_in_unit(unit_id)
    try:
        ts.delete_team(current_user.id, team_id, unit_id)
        flash("Team has been deleted.", "info")
        return redirect(url_for("teams.dashboard", unit_id=unit_id))
    except ts.TeamError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


@teams_bp.route("/<unit_id>/<team_id>/transfer", methods=["POST"])
@require_active_user
def transfer_leadership(unit_id: str, team_id: str):
    _assert_in_unit(unit_id)
    new_leader_id = request.form.get("new_leader_id", "").strip()
    if not new_leader_id:
        flash("Please specify the new leader.", "danger")
        return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))
    try:
        ts.transfer_leadership(current_user.id, team_id, unit_id, new_leader_id)
        flash("Leadership transferred.", "success")
    except ts.TeamError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


# ── Faculty mentor assignment ─────────────────────────────────────────────────

@teams_bp.route("/<unit_id>/<team_id>/mentor/assign", methods=["POST"])
@require_active_user
def assign_mentor(unit_id: str, team_id: str):
    _assert_in_unit(unit_id)
    faculty_id = request.form.get("faculty_id", "").strip()
    mentor_role_str = request.form.get("mentor_role", "MENTOR")
    if not faculty_id:
        flash("Please specify a faculty member.", "danger")
        return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))
    try:
        mentor_role = MentorRole(mentor_role_str)
    except ValueError:
        mentor_role = MentorRole.MENTOR
    try:
        ts.assign_mentor(current_user.id, team_id, unit_id, faculty_id, mentor_role)
        flash("Faculty mentor assigned.", "success")
    except ts.TeamError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


@teams_bp.route("/<unit_id>/<team_id>/mentor/<rel_id>/remove", methods=["POST"])
@require_active_user
def remove_mentor(unit_id: str, team_id: str, rel_id: str):
    _assert_in_unit(unit_id)
    try:
        ts.remove_mentor(current_user.id, team_id, unit_id, rel_id)
        flash("Mentor relationship removed.", "info")
    except ts.TeamError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


# ── Banner upload ─────────────────────────────────────────────────────────────

@teams_bp.route("/<unit_id>/<team_id>/banner", methods=["POST"])
@require_active_user
def upload_banner(unit_id: str, team_id: str):
    """
    Upload or replace the team recruitment banner image.
    Only the team leader may upload.
    Uses write-new / commit / delete-old ordering to avoid data loss on failure.
    """
    _assert_in_unit(unit_id)
    try:
        team = ts.get_team(team_id, unit_id, current_user.id)
    except ts.TeamError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("teams.dashboard", unit_id=unit_id))

    # Only the leader may upload a banner
    from ...models.team import TeamMember, TeamMemberRole  # noqa: PLC0415
    is_leader = TeamMember.query.filter_by(
        team_id=team_id, user_id=current_user.id, role=TeamMemberRole.LEADER
    ).first() is not None
    if not is_leader:
        flash("Only the team leader can upload a banner.", "danger")
        return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))

    file = request.files.get("banner")
    if not file or not file.filename:
        flash("No file selected.", "warning")
        return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))

    try:
        # Reuse profile_service image validation (Pillow, MIME, size, re-encode to JPEG)
        image_bytes = validate_and_process_image(file)
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))

    # Write-new / commit / delete-old — same ordering as replace_profile_photo
    new_filename = _save_banner(image_bytes)
    old_filename = team.banner_url  # may be None or prior filename
    team.banner_url = new_filename
    db.session.commit()
    if old_filename:
        _try_delete_banner(old_filename)

    flash("Team banner updated.", "success")
    return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


@teams_bp.route("/<unit_id>/<team_id>/banner/remove", methods=["POST"])
@require_active_user
def remove_banner(unit_id: str, team_id: str):
    """Remove the team banner image. Only the team leader may remove."""
    _assert_in_unit(unit_id)
    try:
        team = ts.get_team(team_id, unit_id, current_user.id)
    except ts.TeamError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("teams.dashboard", unit_id=unit_id))

    from ...models.team import TeamMember, TeamMemberRole  # noqa: PLC0415
    is_leader = TeamMember.query.filter_by(
        team_id=team_id, user_id=current_user.id, role=TeamMemberRole.LEADER
    ).first() is not None
    if not is_leader:
        flash("Only the team leader can remove the banner.", "danger")
        return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))

    old_filename = team.banner_url
    if old_filename:
        team.banner_url = None
        db.session.commit()
        _try_delete_banner(old_filename)
        flash("Banner removed.", "info")
    return redirect(url_for("teams.team_detail", unit_id=unit_id, team_id=team_id))


@teams_bp.route("/banner/<filename>")
@require_active_user
def serve_banner(filename: str):
    """
    Serve a team banner file.
    Access-controlled: viewer must have an appointment in the same unit as the team.
    Path-traversal safe: basename extraction + UUID pattern check.
    """
    import re  # noqa: PLC0415
    _BANNER_RE = re.compile(
        r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.jpg$",
        re.IGNORECASE,
    )
    safe = os.path.basename(filename)
    if not _BANNER_RE.match(safe):
        abort(400)

    # Find the team that owns this banner
    from ...models.team import Team  # noqa: PLC0415
    team = Team.query.filter_by(banner_url=safe).first()
    if team is None:
        abort(404)

    # Viewer must have an appointment in the team's unit
    if get_active_appointment_any_role(current_user.id, team.unit_id) is None:
        abort(403)

    upload_folder = current_app.config.get("UPLOAD_FOLDER", "uploads")
    filepath = os.path.join(upload_folder, BANNER_SUBDIR, safe)
    if not os.path.isfile(filepath):
        abort(404)

    from flask import send_file  # noqa: PLC0415
    response = send_file(filepath, mimetype="image/jpeg")
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
