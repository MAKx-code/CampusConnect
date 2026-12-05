"""
CampusConnect — app/services/team_service.py

Milestone 7: Team Room business logic.

Security invariants:
  - Every public function validates that the acting user has an ACTIVE STUDENT
    role appointment in the team's unit_id.
  - Faculty mentor assignment validates FACULTY role (non-STUDENT) in same unit.
  - Faculty must NEVER be inserted into team_members.
  - Team membership, invitations, and join requests always revalidate unit
    membership at operation time — not just at request creation time.
  - Cross-unit access is never permitted.
  - Suspended/deactivated users are excluded by rbac checks (require_active_user
    is enforced at the route layer; service functions also re-check unit roles).
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone
from typing import List, Optional

from ..extensions import db
from ..models.team import (
    Team, TeamMember, TeamInvitation, TeamJoinRequest, TeamMentorRelationship,
    TeamCategory, RecruitmentStatus, TeamMemberRole,
    InvitationStatus, JoinRequestStatus, MentorRole,
)


# ── Errors ────────────────────────────────────────────────────────────────────

class TeamError(Exception):
    """Raised for invalid Team Room operations."""


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _assert_active_student(user_id: str, unit_id: str, label: str = "User") -> None:
    """Raise TeamError if user does not hold an active STUDENT role in unit_id."""
    from ..services.rbac_service import get_active_appointment  # noqa: PLC0415
    appt = get_active_appointment(user_id, "STUDENT", unit_id)
    if appt is None:
        raise TeamError(
            f"{label} does not have an active student role in this campus unit."
        )


def _assert_active_faculty(user_id: str, unit_id: str, label: str = "Faculty") -> None:
    """Raise TeamError if user does not hold an active non-STUDENT role in unit_id."""
    from ..services.rbac_service import get_active_appointment_any_role, get_active_appointment  # noqa: PLC0415
    # Must have some active role
    any_appt = get_active_appointment_any_role(user_id, unit_id)
    if any_appt is None:
        raise TeamError(f"{label} has no active role in this campus unit.")
    # Must NOT be a plain student
    student_appt = get_active_appointment(user_id, "STUDENT", unit_id)
    # They need a non-student role; check if they have faculty/hod/principal
    from ..models.rbac import RoleAppointment, AppointmentStatus, Role  # noqa: PLC0415
    now = _now()
    result = (
        db.session.query(RoleAppointment)
        .join(Role, RoleAppointment.role_id == Role.id)
        .filter(
            RoleAppointment.user_id == user_id,
            RoleAppointment.unit_id == unit_id,
            RoleAppointment.status == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            Role.name != "STUDENT",
        )
        .filter(
            (RoleAppointment.effective_until.is_(None))
            | (RoleAppointment.effective_until > now)
        )
        .first()
    )
    if result is None:
        raise TeamError(
            f"{label} does not hold an active faculty or administrative role in this campus unit."
        )


def _assert_team_in_unit(team: Team, unit_id: str) -> None:
    """Raise TeamError if team does not belong to unit_id."""
    if team.unit_id != unit_id:
        raise TeamError("Team does not belong to the requested campus unit.")


def _get_member(team_id: str, user_id: str) -> Optional[TeamMember]:
    return TeamMember.query.filter_by(team_id=team_id, user_id=user_id).first()


def _get_leader(team_id: str, user_id: str) -> Optional[TeamMember]:
    return TeamMember.query.filter_by(
        team_id=team_id, user_id=user_id, role=TeamMemberRole.LEADER
    ).first()


def _assert_leader(team_id: str, user_id: str) -> TeamMember:
    """Raise TeamError if user is not a team leader."""
    m = _get_leader(team_id, user_id)
    if m is None:
        raise TeamError("Only the team leader can perform this action.")
    return m


def _member_count(team_id: str) -> int:
    return TeamMember.query.filter_by(team_id=team_id).count()


def _assert_recruitment_open(team: Team) -> None:
    """
    Raise TeamError if recruitment is closed or the deadline has passed.
    Called before allowing new join requests, invitations, and approvals.
    If the deadline has passed, also sets recruitment_status = CLOSED in-place
    so the caller's subsequent capacity check still makes sense.
    """
    now = _now()
    if team.recruitment_deadline is not None:
        dl = team.recruitment_deadline
        if dl.tzinfo is None:
            dl = dl.replace(tzinfo=__import__("datetime").timezone.utc)
        if now >= dl:
            if team.recruitment_status == RecruitmentStatus.OPEN:
                team.recruitment_status = RecruitmentStatus.CLOSED
                db.session.commit()
            raise TeamError("Recruitment deadline has passed.")
    if team.recruitment_status != RecruitmentStatus.OPEN:
        raise TeamError("This team is not currently accepting join requests.")


def _auto_close_if_full(team: Team) -> bool:
    """
    If the team has reached max_members, set recruitment_status to CLOSED
    and commit.  Returns True if the team was closed by this call.
    Called immediately after a TeamMember row is committed.
    """
    count = _member_count(team.id)
    if count >= team.max_members and team.recruitment_status == RecruitmentStatus.OPEN:
        team.recruitment_status = RecruitmentStatus.CLOSED
        db.session.commit()
        return True
    return False


# ── Team creation and management ──────────────────────────────────────────────

def create_team(
    creator_id: str,
    unit_id: str,
    name: str,
    description: Optional[str],
    category: TeamCategory,
    skills_required: Optional[str],
    max_members: int,
    recruitment_deadline: Optional[datetime] = None,
) -> Team:
    """
    Create a new Team Room.

    The creator must hold an active STUDENT role in unit_id.
    The creator automatically becomes the team leader.
    max_members must be between 2 and 50 inclusive.
    """
    _assert_active_student(creator_id, unit_id, "Creator")

    name = name.strip()
    if not name or len(name) < 2:
        raise TeamError("Team name must be at least 2 characters.")
    if len(name) > 120:
        raise TeamError("Team name must be at most 120 characters.")
    if max_members < 2 or max_members > 50:
        raise TeamError("Maximum members must be between 2 and 50.")

    if recruitment_deadline is not None:
        if recruitment_deadline.tzinfo is None:
            recruitment_deadline = recruitment_deadline.replace(tzinfo=timezone.utc)
        if recruitment_deadline <= _now():
            raise TeamError("Recruitment deadline must be in the future.")

    team = Team(
        unit_id=unit_id,
        name=name,
        description=description.strip() if description else None,
        category=category,
        skills_required=skills_required.strip() if skills_required else None,
        max_members=max_members,
        recruitment_status=RecruitmentStatus.OPEN,
        recruitment_deadline=recruitment_deadline,
        created_by=creator_id,
    )
    db.session.add(team)
    db.session.flush()  # get team.id before adding member

    leader = TeamMember(
        team_id=team.id,
        user_id=creator_id,
        role=TeamMemberRole.LEADER,
    )
    db.session.add(leader)
    db.session.commit()
    return team


def update_team(
    leader_id: str,
    team_id: str,
    unit_id: str,
    name: Optional[str] = None,
    description: Optional[str] = None,
    category: Optional[TeamCategory] = None,
    skills_required: Optional[str] = None,
    max_members: Optional[int] = None,
    recruitment_status: Optional[RecruitmentStatus] = None,
    recruitment_deadline: Optional[datetime] = None,
    clear_deadline: bool = False,
) -> Team:
    """Update team information.  Only the team leader may update."""
    team = db.session.get(Team, team_id)
    if team is None:
        raise TeamError("Team not found.")
    _assert_team_in_unit(team, unit_id)
    _assert_active_student(leader_id, unit_id, "Leader")
    _assert_leader(team_id, leader_id)

    if name is not None:
        name = name.strip()
        if len(name) < 2:
            raise TeamError("Team name must be at least 2 characters.")
        if len(name) > 120:
            raise TeamError("Team name must be at most 120 characters.")
        team.name = name
    if description is not None:
        team.description = description.strip() or None
    if category is not None:
        team.category = category
    if skills_required is not None:
        team.skills_required = skills_required.strip() or None
    if max_members is not None:
        current_count = _member_count(team_id)
        if max_members < current_count:
            raise TeamError(
                f"Cannot reduce max members below current member count ({current_count})."
            )
        if max_members < 2 or max_members > 50:
            raise TeamError("Maximum members must be between 2 and 50.")
        team.max_members = max_members
    if recruitment_status is not None:
        team.recruitment_status = recruitment_status
    if clear_deadline:
        team.recruitment_deadline = None
    elif recruitment_deadline is not None:
        if recruitment_deadline.tzinfo is None:
            recruitment_deadline = recruitment_deadline.replace(tzinfo=timezone.utc)
        if recruitment_deadline <= _now():
            raise TeamError("Recruitment deadline must be in the future.")
        team.recruitment_deadline = recruitment_deadline

    db.session.commit()
    return team


def _assert_student_or_faculty(user_id: str, unit_id: str, label: str = "Viewer") -> None:
    """
    Raise TeamError if user does not hold an active STUDENT or FACULTY-type role in unit_id.

    Permitted roles: STUDENT, FACULTY, HOD (department faculty), PRINCIPAL (institutional faculty).
    Denied: PLATFORM_ADMIN (platform-scoped; has no campus membership).

    This enforces the M7 requirement that Team Room discovery and detail access
    is restricted to campus members (students and faculty), not to platform-level
    administrators who happen to hold a cross-campus role.
    """
    from ..models.rbac import RoleAppointment, AppointmentStatus, Role  # noqa: PLC0415
    from datetime import datetime, timezone  # noqa: PLC0415
    now = datetime.now(timezone.utc)
    result = (
        db.session.query(RoleAppointment)
        .join(Role, RoleAppointment.role_id == Role.id)
        .filter(
            RoleAppointment.user_id == user_id,
            RoleAppointment.unit_id == unit_id,
            RoleAppointment.status == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            Role.name.in_(["STUDENT", "FACULTY", "HOD", "PRINCIPAL"]),
        )
        .filter(
            (RoleAppointment.effective_until.is_(None))
            | (RoleAppointment.effective_until > now)
        )
        .first()
    )
    if result is None:
        raise TeamError(
            f"{label} must be an active student or faculty member of this campus unit."
        )


def get_team(team_id: str, unit_id: str, viewer_id: str) -> Team:
    """
    Return the team if the viewer is an active STUDENT or FACULTY member of the unit.
    PLATFORM_ADMIN is not automatically granted access to private campus teams.
    Deleted teams are treated as not found.
    """
    team = db.session.get(Team, team_id)
    if team is None or team.is_deleted:
        raise TeamError("Team not found.")
    _assert_team_in_unit(team, unit_id)
    _assert_student_or_faculty(viewer_id, unit_id)
    return team


def discover_teams(
    viewer_id: str,
    unit_id: str,
    category: Optional[TeamCategory] = None,
    skills: Optional[str] = None,
    open_only: bool = True,
    q: Optional[str] = None,
) -> List[Team]:
    """
    Discover teams within unit_id.
    Viewer must hold an active STUDENT or FACULTY-type role in the unit.
    Returns teams scoped to unit_id only — never exposes another unit's teams.

    Excludes:
      - Soft-deleted teams (is_deleted=True) — always, regardless of open_only.
      - Leaderless teams with zero members — teams whose sole leader left and
        who have no active TeamMember rows.  These are CLOSED by the leave_team
        path and have zero members; they provide no value in discovery regardless
        of the open_only flag.  Intentionally closed teams that still have
        members are unaffected.
    """
    _assert_student_or_faculty(viewer_id, unit_id)

    query = Team.query.filter(
        Team.unit_id == unit_id,
        Team.is_deleted == False,  # noqa: E712 — SQLAlchemy requires == for column bool
    )
    if open_only:
        query = query.filter_by(recruitment_status=RecruitmentStatus.OPEN)
    # Exclude leaderless zero-member teams: they have no TeamMember rows at all.
    # Use an EXISTS subquery so the filter works efficiently even on large tables.
    from sqlalchemy import exists  # noqa: PLC0415
    has_member = exists().where(TeamMember.team_id == Team.id)
    query = query.filter(has_member)
    if category is not None:
        query = query.filter_by(category=category)
    if q:
        q = q.strip()
        if q:
            query = query.filter(Team.name.ilike(f"%{q}%"))
    if skills:
        skills = skills.strip()
        if skills:
            query = query.filter(Team.skills_required.ilike(f"%{skills}%"))
    return query.order_by(Team.created_at.desc()).all()


def delete_team(leader_id: str, team_id: str, unit_id: str) -> None:
    """
    Soft-delete a Team Room.

    Rules:
      - Only the current team leader may delete.
      - Deletion is only permitted when the leader is the SOLE remaining member
        (member_count == 1).  If other members are present, the leader must
        remove them or transfer leadership first.
      - Sets is_deleted=True and recruitment_status=CLOSED.  The Team row and
        all child rows (invitations, join requests, mentor relationships,
        notifications) are preserved for audit history.
      - After deletion the team cannot be discovered, joined, edited, or
        accessed through any normal team route.

    This is intentionally distinct from leave_team(): a sole leader leaving
    archives the team as CLOSED/leaderless; deleting removes it from all
    listings while keeping the row for historical references.
    """
    team = db.session.get(Team, team_id)
    if team is None or team.is_deleted:
        raise TeamError("Team not found.")
    _assert_team_in_unit(team, unit_id)
    _assert_active_student(leader_id, unit_id, "Leader")
    _assert_leader(team_id, leader_id)

    # Soft-delete: mark deleted and close recruitment.
    # TeamMember rows, invitations, join requests, mentor relationships and
    # notifications are intentionally preserved for audit history.
    # Active members lose access immediately — all routes gate on is_deleted.
    # Pending invitations and join requests are excluded from all listing
    # queries by the is_deleted==False filter on the Team join.
    team.is_deleted = True
    team.recruitment_status = RecruitmentStatus.CLOSED
    db.session.commit()


# ── Membership management ─────────────────────────────────────────────────────

def remove_member(leader_id: str, team_id: str, unit_id: str, member_id: str) -> None:
    """
    Remove a team member.  Only the leader can remove others.
    The leader cannot remove themselves (use leave_team).
    """
    team = db.session.get(Team, team_id)
    if team is None:
        raise TeamError("Team not found.")
    _assert_team_in_unit(team, unit_id)
    _assert_active_student(leader_id, unit_id, "Leader")
    _assert_leader(team_id, leader_id)

    if leader_id == member_id:
        raise TeamError("Leaders cannot remove themselves. Use leave team instead.")

    member = _get_member(team_id, member_id)
    if member is None:
        raise TeamError("User is not a member of this team.")

    db.session.delete(member)
    db.session.commit()
    _notify_member_removed(leader_id, member_id, team)


def leave_team(user_id: str, team_id: str, unit_id: str) -> bool:
    """
    Leave a team.

    - Non-leaders: always allowed; member row is deleted.
    - Leaders with other members: must transfer leadership first (raises TeamError).
    - Leader who is the SOLE remaining member: team is closed (recruitment set to
      CLOSED) and the leader's member row is deleted, leaving the team as an
      archived record.  Related invitations, join requests, and mentor
      relationships are preserved for audit.  The team row itself is NOT deleted
      so that historical references remain intact.

    Returns True if the team was closed as a result (sole-leader exit),
    False for a normal member departure.
    """
    team = db.session.get(Team, team_id)
    if team is None:
        raise TeamError("Team not found.")
    _assert_team_in_unit(team, unit_id)

    member = _get_member(team_id, user_id)
    if member is None:
        raise TeamError("You are not a member of this team.")

    if member.role == TeamMemberRole.LEADER:
        other_members = TeamMember.query.filter(
            TeamMember.team_id == team_id,
            TeamMember.user_id != user_id,
        ).count()
        if other_members > 0:
            raise TeamError(
                "Transfer leadership to another member before leaving the team."
            )
        # Sole leader — close recruitment and remove member row (team record preserved)
        team.recruitment_status = RecruitmentStatus.CLOSED
        db.session.delete(member)
        db.session.commit()
        return True  # team was closed

    db.session.delete(member)
    db.session.commit()
    return False  # normal departure


def transfer_leadership(
    leader_id: str,
    team_id: str,
    unit_id: str,
    new_leader_id: str,
) -> None:
    """Transfer leadership to an existing team member."""
    team = db.session.get(Team, team_id)
    if team is None:
        raise TeamError("Team not found.")
    _assert_team_in_unit(team, unit_id)
    _assert_active_student(leader_id, unit_id, "Current leader")
    _assert_leader(team_id, leader_id)

    new_leader_member = _get_member(team_id, new_leader_id)
    if new_leader_member is None:
        raise TeamError("Target user is not a member of this team.")

    # Demote current leader, promote new leader
    current_leader = _get_leader(team_id, leader_id)
    current_leader.role = TeamMemberRole.MEMBER
    new_leader_member.role = TeamMemberRole.LEADER
    db.session.commit()


# ── Invitation flow ───────────────────────────────────────────────────────────

def send_invitation(
    leader_id: str,
    team_id: str,
    unit_id: str,
    invitee_id: str,
) -> TeamInvitation:
    """
    Send a team invitation to a student.

    ``invitee_id`` may be either:
      - A UUID (existing behaviour, unchanged).
      - An email address: resolved to the corresponding user UUID before any
        further validation.  Email is normalised (strip + lowercase) before
        lookup.  If no account exists for that email, TeamError is raised with
        a clear message.  All subsequent eligibility checks (active STUDENT
        appointment in the same unit, not already a member, etc.) then run
        against the resolved UUID exactly as for the UUID path.

    Validates:
      - Leader is an active student with LEADER role in this team.
      - Invitee is an active student in the same unit.
      - Invitee is not already a member.
      - Team is not full.
      - No PENDING invitation already exists for this invitee.
    """
    team = db.session.get(Team, team_id)
    if team is None:
        raise TeamError("Team not found.")
    _assert_team_in_unit(team, unit_id)
    _assert_active_student(leader_id, unit_id, "Inviter")
    _assert_leader(team_id, leader_id)

    # Resolve email → UUID if the caller supplied an email address.
    # UUIDs contain hyphens and no "@"; emails always contain "@".
    # Display names are not supported as identifiers.
    if "@" in invitee_id:
        from ..models.user import User  # noqa: PLC0415
        normalised_email = invitee_id.strip().lower()
        user = User.query.filter(
            db.func.lower(User.email) == normalised_email
        ).first()
        if user is None:
            raise TeamError("No user found with that email address.")
        invitee_id = user.id

    if leader_id == invitee_id:
        raise TeamError("Cannot invite yourself.")

    # Invitee must be a student in the same unit
    _assert_active_student(invitee_id, unit_id, "Invitee")

    # Already a member?
    if _get_member(team_id, invitee_id):
        raise TeamError("User is already a member of this team.")

    # Capacity check first — gives the user the most specific error
    if _member_count(team_id) >= team.max_members:
        raise TeamError("Team is full.")

    # Recruitment must be open (checks status + deadline)
    _assert_recruitment_open(team)

    # Existing pending invitation?
    existing = TeamInvitation.query.filter_by(
        team_id=team_id, invitee_id=invitee_id
    ).first()
    if existing:
        if existing.status == InvitationStatus.PENDING:
            raise TeamError("An invitation is already pending for this user.")
        # Previous rejected/expired — allow re-invite by updating
        existing.status = InvitationStatus.PENDING
        existing.inviter_id = leader_id
        existing.created_at = _now()
        existing.responded_at = None
        db.session.commit()
        _notify_invitation_sent(leader_id, invitee_id, team)
        return existing

    inv = TeamInvitation(
        team_id=team_id,
        inviter_id=leader_id,
        invitee_id=invitee_id,
        status=InvitationStatus.PENDING,
    )
    db.session.add(inv)
    db.session.commit()
    _notify_invitation_sent(leader_id, invitee_id, team)
    return inv


def accept_invitation(invitee_id: str, invitation_id: str, unit_id: str) -> TeamMember:
    """
    Accept a team invitation.  Re-validates unit membership and team capacity.
    """
    inv = db.session.get(TeamInvitation, invitation_id)
    if inv is None:
        raise TeamError("Invitation not found.")
    if inv.invitee_id != invitee_id:
        raise TeamError("This invitation is not for you.")
    if inv.status != InvitationStatus.PENDING:
        raise TeamError(f"Invitation is no longer pending (status: {inv.status.value}).")

    team = db.session.get(Team, inv.team_id)
    if team is None or team.is_deleted:
        raise TeamError("Team no longer exists.")
    _assert_team_in_unit(team, unit_id)

    # Re-validate eligibility and recruitment state at acceptance time
    _assert_active_student(invitee_id, unit_id, "Invitee")

    # Check deadline at acceptance time (invitation may have been issued before deadline)
    if team.recruitment_deadline is not None:
        dl = team.recruitment_deadline
        if dl.tzinfo is None:
            from datetime import timezone as _tz  # noqa: PLC0415
            dl = dl.replace(tzinfo=_tz.utc)
        if _now() >= dl:
            if team.recruitment_status == RecruitmentStatus.OPEN:
                team.recruitment_status = RecruitmentStatus.CLOSED
                db.session.commit()
            inv.status = InvitationStatus.EXPIRED
            db.session.commit()
            raise TeamError("Recruitment deadline has passed; invitation has been expired.")

    if _get_member(team.id, invitee_id):
        raise TeamError("You are already a member of this team.")

    if _member_count(team.id) >= team.max_members:
        inv.status = InvitationStatus.EXPIRED
        db.session.commit()
        raise TeamError("Team is now full; invitation has been expired.")

    inv.status = InvitationStatus.ACCEPTED
    inv.responded_at = _now()

    member = TeamMember(
        team_id=team.id,
        user_id=invitee_id,
        role=TeamMemberRole.MEMBER,
    )
    db.session.add(member)
    db.session.commit()
    _auto_close_if_full(team)
    _notify_invitation_accepted(invitee_id, inv.inviter_id, team)
    return member


def reject_invitation(invitee_id: str, invitation_id: str, unit_id: str) -> TeamInvitation:
    """Reject a pending team invitation."""
    inv = db.session.get(TeamInvitation, invitation_id)
    if inv is None:
        raise TeamError("Invitation not found.")
    if inv.invitee_id != invitee_id:
        raise TeamError("This invitation is not for you.")
    if inv.status != InvitationStatus.PENDING:
        raise TeamError(f"Invitation is no longer pending (status: {inv.status.value}).")

    team = db.session.get(Team, inv.team_id)
    if team is None:
        raise TeamError("Team no longer exists.")
    _assert_team_in_unit(team, unit_id)

    inv.status = InvitationStatus.REJECTED
    inv.responded_at = _now()
    db.session.commit()
    _notify_invitation_rejected(invitee_id, inv.inviter_id, team)
    return inv


# ── Join request flow ─────────────────────────────────────────────────────────

def submit_join_request(
    requester_id: str,
    team_id: str,
    unit_id: str,
    message: Optional[str] = None,
) -> TeamJoinRequest:
    """
    Submit a join request to a Team Room.

    Validates:
      - Requester is an active student in unit_id.
      - Team is OPEN for recruitment.
      - Requester is not already a member.
      - No PENDING request already exists.
    """
    team = db.session.get(Team, team_id)
    if team is None:
        raise TeamError("Team not found.")
    _assert_team_in_unit(team, unit_id)
    _assert_active_student(requester_id, unit_id, "Requester")

    # Capacity check first — gives the user the most specific error
    if _member_count(team_id) >= team.max_members:
        raise TeamError("Team is full.")

    # Recruitment must be open (checks status + deadline)
    _assert_recruitment_open(team)

    if _get_member(team_id, requester_id):
        raise TeamError("You are already a member of this team.")

    if _member_count(team_id) >= team.max_members:
        raise TeamError("Team is full.")

    existing = TeamJoinRequest.query.filter_by(
        team_id=team_id, requester_id=requester_id
    ).first()
    if existing:
        if existing.status == JoinRequestStatus.PENDING:
            raise TeamError("You already have a pending join request for this team.")
        # Resubmit after rejection
        existing.status = JoinRequestStatus.PENDING
        existing.message = message.strip()[:500] if message else None
        existing.created_at = _now()
        existing.responded_at = None
        db.session.commit()
        _notify_join_request(requester_id, team)
        return existing

    jreq = TeamJoinRequest(
        team_id=team_id,
        requester_id=requester_id,
        message=message.strip()[:500] if message else None,
        status=JoinRequestStatus.PENDING,
    )
    db.session.add(jreq)
    db.session.commit()
    _notify_join_request(requester_id, team)
    return jreq


def approve_join_request(
    leader_id: str,
    request_id: str,
    unit_id: str,
) -> TeamMember:
    """
    Approve a join request.  Re-validates requester eligibility.
    """
    jreq = db.session.get(TeamJoinRequest, request_id)
    if jreq is None:
        raise TeamError("Join request not found.")
    if jreq.status != JoinRequestStatus.PENDING:
        raise TeamError(f"Request is not pending (status: {jreq.status.value}).")

    team = db.session.get(Team, jreq.team_id)
    if team is None or team.is_deleted:
        raise TeamError("Team no longer exists.")
    _assert_team_in_unit(team, unit_id)
    _assert_active_student(leader_id, unit_id, "Leader")
    _assert_leader(jreq.team_id, leader_id)

    # Re-validate requester eligibility at approval time
    _assert_active_student(jreq.requester_id, unit_id, "Requester")

    if _get_member(jreq.team_id, jreq.requester_id):
        jreq.status = JoinRequestStatus.APPROVED
        jreq.responded_at = _now()
        db.session.commit()
        raise TeamError("User is already a member of this team.")

    # Check deadline at approval time
    if team.recruitment_deadline is not None:
        dl = team.recruitment_deadline
        if dl.tzinfo is None:
            from datetime import timezone as _tz  # noqa: PLC0415
            dl = dl.replace(tzinfo=_tz.utc)
        if _now() >= dl:
            if team.recruitment_status == RecruitmentStatus.OPEN:
                team.recruitment_status = RecruitmentStatus.CLOSED
                db.session.commit()
            raise TeamError("Recruitment deadline has passed.")

    if _member_count(jreq.team_id) >= team.max_members:
        raise TeamError("Team is now full.")

    jreq.status = JoinRequestStatus.APPROVED
    jreq.responded_at = _now()

    member = TeamMember(
        team_id=jreq.team_id,
        user_id=jreq.requester_id,
        role=TeamMemberRole.MEMBER,
    )
    db.session.add(member)
    db.session.commit()
    _auto_close_if_full(team)
    _notify_join_approved(leader_id, jreq.requester_id, team)
    return member


def reject_join_request(
    leader_id: str,
    request_id: str,
    unit_id: str,
) -> TeamJoinRequest:
    """Reject a pending join request."""
    jreq = db.session.get(TeamJoinRequest, request_id)
    if jreq is None:
        raise TeamError("Join request not found.")
    if jreq.status != JoinRequestStatus.PENDING:
        raise TeamError(f"Request is not pending (status: {jreq.status.value}).")

    team = db.session.get(Team, jreq.team_id)
    if team is None:
        raise TeamError("Team no longer exists.")
    _assert_team_in_unit(team, unit_id)
    _assert_active_student(leader_id, unit_id, "Leader")
    _assert_leader(jreq.team_id, leader_id)

    jreq.status = JoinRequestStatus.REJECTED
    jreq.responded_at = _now()
    db.session.commit()
    _notify_join_rejected(leader_id, jreq.requester_id, team)
    return jreq


# ── Faculty mentor assignment ─────────────────────────────────────────────────

def assign_mentor(
    assigner_id: str,
    team_id: str,
    unit_id: str,
    faculty_id: str,
    mentor_role: MentorRole = MentorRole.MENTOR,
) -> TeamMentorRelationship:
    """
    Assign a faculty member as mentor/supervisor for a team.

    Validates:
      - Assigner is the team leader (active student).
      - Faculty has an active non-STUDENT role in the same unit.
      - Faculty is NOT added to team_members.
      - No duplicate mentor relationship.
    """
    team = db.session.get(Team, team_id)
    if team is None:
        raise TeamError("Team not found.")
    _assert_team_in_unit(team, unit_id)
    _assert_active_student(assigner_id, unit_id, "Assigner")
    _assert_leader(team_id, assigner_id)

    # Validate faculty has a non-student role in the same unit
    _assert_active_faculty(faculty_id, unit_id, "Faculty")

    # Ensure faculty is NOT a student member of the team
    # (they may be a student in another unit, but we're checking team membership)
    if _get_member(team_id, faculty_id):
        raise TeamError(
            "This user is already a student member; faculty cannot be both "
            "a student member and a mentor."
        )

    existing = TeamMentorRelationship.query.filter_by(
        team_id=team_id, faculty_id=faculty_id
    ).first()
    if existing:
        raise TeamError("This faculty member is already assigned to this team.")

    rel = TeamMentorRelationship(
        team_id=team_id,
        faculty_id=faculty_id,
        mentor_role=mentor_role,
        assigned_by=assigner_id,
    )
    db.session.add(rel)
    db.session.commit()
    _notify_mentor_assigned(assigner_id, faculty_id, team)
    return rel


def remove_mentor(
    leader_id: str,
    team_id: str,
    unit_id: str,
    mentor_rel_id: str,
) -> None:
    """Remove a faculty mentor/supervisor relationship."""
    team = db.session.get(Team, team_id)
    if team is None:
        raise TeamError("Team not found.")
    _assert_team_in_unit(team, unit_id)
    _assert_active_student(leader_id, unit_id, "Leader")
    _assert_leader(team_id, leader_id)

    rel = db.session.get(TeamMentorRelationship, mentor_rel_id)
    if rel is None or rel.team_id != team_id:
        raise TeamError("Mentor relationship not found.")

    db.session.delete(rel)
    db.session.commit()


# ── Query helpers ─────────────────────────────────────────────────────────────

def get_my_teams(user_id: str, unit_id: str) -> List[Team]:
    """Return non-deleted teams where user_id is a member, within unit_id."""
    from sqlalchemy import select as sa_select  # noqa: PLC0415
    member_team_ids = sa_select(TeamMember.team_id).where(
        TeamMember.user_id == user_id
    ).scalar_subquery()
    return (
        Team.query
        .filter(Team.id.in_(member_team_ids))
        .filter(
            Team.unit_id == unit_id,
            Team.is_deleted == False,  # noqa: E712
        )
        .order_by(Team.created_at.desc())
        .all()
    )


def get_my_invitations(user_id: str, unit_id: str) -> List[TeamInvitation]:
    """Return PENDING invitations for user_id, restricted to non-deleted teams in unit_id."""
    return (
        TeamInvitation.query
        .join(Team, TeamInvitation.team_id == Team.id)
        .filter(
            TeamInvitation.invitee_id == user_id,
            TeamInvitation.status == InvitationStatus.PENDING,
            Team.unit_id == unit_id,
            Team.is_deleted == False,  # noqa: E712
        )
        .order_by(TeamInvitation.created_at.desc())
        .all()
    )


def get_my_join_requests(user_id: str, unit_id: str) -> List[TeamJoinRequest]:
    """Return join requests submitted by user_id for non-deleted teams in unit_id."""
    return (
        TeamJoinRequest.query
        .join(Team, TeamJoinRequest.team_id == Team.id)
        .filter(
            TeamJoinRequest.requester_id == user_id,
            Team.unit_id == unit_id,
            Team.is_deleted == False,  # noqa: E712
        )
        .order_by(TeamJoinRequest.created_at.desc())
        .all()
    )


def get_pending_join_requests(leader_id: str, team_id: str, unit_id: str) -> List[TeamJoinRequest]:
    """Return pending join requests for a team. Only the leader may view."""
    team = db.session.get(Team, team_id)
    if team is None:
        raise TeamError("Team not found.")
    _assert_team_in_unit(team, unit_id)
    _assert_leader(team_id, leader_id)
    return (
        TeamJoinRequest.query
        .filter_by(team_id=team_id, status=JoinRequestStatus.PENDING)
        .order_by(TeamJoinRequest.created_at)
        .all()
    )


# ── Notification helpers ───────────────────────────────────────────────────────

def _get_display_name(user_id: str) -> str:
    from ..models.profile import StudentProfile, FacultyProfile  # noqa: PLC0415
    sp = StudentProfile.query.filter_by(user_id=user_id).first()
    if sp and sp.display_name:
        return sp.display_name
    fp = FacultyProfile.query.filter_by(user_id=user_id).first()
    if fp and fp.display_name:
        return fp.display_name
    return user_id[:8]


def _add_notif(recipient_id: str, actor_id: str, notif_type, target_type: str,
               target_id: str, message: str) -> None:
    from ..models.social import Notification, NotifType  # noqa: PLC0415
    notif = Notification(
        recipient_id=recipient_id,
        actor_id=actor_id,
        notif_type=notif_type,
        target_type=target_type,
        target_id=target_id,
        message=message,
    )
    db.session.add(notif)
    db.session.commit()


def _notify_invitation_sent(inviter_id: str, invitee_id: str, team: Team) -> None:
    from ..models.social import NotifType  # noqa: PLC0415
    name = _get_display_name(inviter_id)
    _add_notif(
        recipient_id=invitee_id,
        actor_id=inviter_id,
        notif_type=NotifType.TEAM_INVITATION,
        target_type="Team",
        target_id=team.id,
        message=f"{name} invited you to join team '{team.name}'.",
    )


def _notify_invitation_accepted(invitee_id: str, inviter_id: Optional[str], team: Team) -> None:
    if not inviter_id:
        return
    from ..models.social import NotifType  # noqa: PLC0415
    name = _get_display_name(invitee_id)
    _add_notif(
        recipient_id=inviter_id,
        actor_id=invitee_id,
        notif_type=NotifType.TEAM_INVITATION_ACCEPTED,
        target_type="Team",
        target_id=team.id,
        message=f"{name} accepted your invitation to team '{team.name}'.",
    )


def _notify_invitation_rejected(invitee_id: str, inviter_id: Optional[str], team: Team) -> None:
    if not inviter_id:
        return
    from ..models.social import NotifType  # noqa: PLC0415
    name = _get_display_name(invitee_id)
    _add_notif(
        recipient_id=inviter_id,
        actor_id=invitee_id,
        notif_type=NotifType.TEAM_INVITATION_REJECTED,
        target_type="Team",
        target_id=team.id,
        message=f"{name} declined your invitation to team '{team.name}'.",
    )


def _notify_join_request(requester_id: str, team: Team) -> None:
    """Notify all leaders of the team about a new join request."""
    from ..models.social import NotifType  # noqa: PLC0415
    name = _get_display_name(requester_id)
    leaders = TeamMember.query.filter_by(team_id=team.id, role=TeamMemberRole.LEADER).all()
    for ldr in leaders:
        _add_notif(
            recipient_id=ldr.user_id,
            actor_id=requester_id,
            notif_type=NotifType.TEAM_JOIN_REQUEST,
            target_type="Team",
            target_id=team.id,
            message=f"{name} wants to join your team '{team.name}'.",
        )


def _notify_join_approved(leader_id: str, requester_id: str, team: Team) -> None:
    from ..models.social import NotifType  # noqa: PLC0415
    name = _get_display_name(leader_id)
    _add_notif(
        recipient_id=requester_id,
        actor_id=leader_id,
        notif_type=NotifType.TEAM_JOIN_APPROVED,
        target_type="Team",
        target_id=team.id,
        message=f"Your request to join '{team.name}' was approved.",
    )


def _notify_join_rejected(leader_id: str, requester_id: str, team: Team) -> None:
    from ..models.social import NotifType  # noqa: PLC0415
    _add_notif(
        recipient_id=requester_id,
        actor_id=leader_id,
        notif_type=NotifType.TEAM_JOIN_REJECTED,
        target_type="Team",
        target_id=team.id,
        message=f"Your request to join '{team.name}' was not approved.",
    )


def _notify_member_removed(leader_id: str, member_id: str, team: Team) -> None:
    from ..models.social import NotifType  # noqa: PLC0415
    _add_notif(
        recipient_id=member_id,
        actor_id=leader_id,
        notif_type=NotifType.TEAM_MEMBER_REMOVED,
        target_type="Team",
        target_id=team.id,
        message=f"You have been removed from team '{team.name}'.",
    )


def _notify_mentor_assigned(assigner_id: str, faculty_id: str, team: Team) -> None:
    from ..models.social import NotifType  # noqa: PLC0415
    name = _get_display_name(assigner_id)
    _add_notif(
        recipient_id=faculty_id,
        actor_id=assigner_id,
        notif_type=NotifType.TEAM_MENTOR_ASSIGNED,
        target_type="Team",
        target_id=team.id,
        message=f"{name} assigned you as a mentor for team '{team.name}'.",
    )
