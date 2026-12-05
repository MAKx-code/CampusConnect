"""
CampusConnect — app/models/team.py

Milestone 7: Team Rooms.

Schema notes:
  - Team membership is STUDENT-only.  Faculty interact via team_mentor_relationships.
  - Teams are campus-scoped via unit_id; cross-unit access is never permitted.
  - Canonical enums use str-based Enum for SQLite compatibility.
  - All PKs are UUIDs.
  - Unique constraints prevent duplicate memberships, invitations and join requests.
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone
from uuid import uuid4

from ..extensions import db


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid4())


# ── Enums ─────────────────────────────────────────────────────────────────────

class TeamCategory(str, enum.Enum):
    HACKATHON    = "HACKATHON"
    ACADEMIC     = "ACADEMIC"
    COMPETITION  = "COMPETITION"
    SPORTS       = "SPORTS"
    CULTURAL     = "CULTURAL"
    CREATIVE     = "CREATIVE"
    OTHER        = "OTHER"


class RecruitmentStatus(str, enum.Enum):
    OPEN   = "OPEN"
    CLOSED = "CLOSED"


class TeamMemberRole(str, enum.Enum):
    LEADER = "LEADER"
    MEMBER = "MEMBER"


class InvitationStatus(str, enum.Enum):
    PENDING  = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    EXPIRED  = "EXPIRED"


class JoinRequestStatus(str, enum.Enum):
    PENDING  = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class MentorRole(str, enum.Enum):
    MENTOR     = "MENTOR"
    SUPERVISOR = "SUPERVISOR"


# ── Team ──────────────────────────────────────────────────────────────────────

class Team(db.Model):
    """A Team Room created by a verified student within an institutional unit."""
    __tablename__ = "teams"

    id                = db.Column(db.String(36), primary_key=True, default=_uuid)
    unit_id           = db.Column(db.String(36), db.ForeignKey("institutional_units.id",
                                  ondelete="CASCADE"), nullable=False, index=True)
    name              = db.Column(db.String(120), nullable=False)
    description       = db.Column(db.Text, nullable=True)
    category          = db.Column(db.Enum(TeamCategory), nullable=False,
                                  default=TeamCategory.OTHER)
    skills_required      = db.Column(db.String(500), nullable=True)   # comma-separated tags
    max_members          = db.Column(db.Integer, nullable=False, default=10)
    recruitment_status   = db.Column(db.Enum(RecruitmentStatus), nullable=False,
                                     default=RecruitmentStatus.OPEN)
    recruitment_deadline = db.Column(db.DateTime(timezone=True), nullable=True)
    banner_url           = db.Column(db.String(500), nullable=True)
    is_deleted           = db.Column(db.Boolean, nullable=False, default=False)
    created_by           = db.Column(db.String(36), db.ForeignKey("users.id",
                                     ondelete="SET NULL"), nullable=True)
    created_at           = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    updated_at           = db.Column(db.DateTime(timezone=True), nullable=False, default=_now,
                                     onupdate=_now)

    members           = db.relationship("TeamMember",         back_populates="team",
                                        cascade="all, delete-orphan", lazy="dynamic")
    invitations       = db.relationship("TeamInvitation",     back_populates="team",
                                        cascade="all, delete-orphan", lazy="dynamic")
    join_requests     = db.relationship("TeamJoinRequest",    back_populates="team",
                                        cascade="all, delete-orphan", lazy="dynamic")
    mentor_relationships = db.relationship("TeamMentorRelationship", back_populates="team",
                                           cascade="all, delete-orphan", lazy="dynamic")

    def __repr__(self) -> str:
        return f"<Team {self.name!r} ({self.id[:8]})>"


# ── TeamMember ─────────────────────────────────────────────────────────────────

class TeamMember(db.Model):
    """
    Student membership in a Team Room.
    Faculty must NOT appear here; use TeamMentorRelationship instead.
    """
    __tablename__ = "team_members"
    __table_args__ = (
        db.UniqueConstraint("team_id", "user_id", name="uq_team_member"),
    )

    id         = db.Column(db.String(36), primary_key=True, default=_uuid)
    team_id    = db.Column(db.String(36), db.ForeignKey("teams.id", ondelete="CASCADE"),
                           nullable=False, index=True)
    user_id    = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                           nullable=False, index=True)
    role       = db.Column(db.Enum(TeamMemberRole), nullable=False,
                           default=TeamMemberRole.MEMBER)
    joined_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)

    team       = db.relationship("Team", back_populates="members")
    user       = db.relationship("User", foreign_keys=[user_id])

    def __repr__(self) -> str:
        return f"<TeamMember team={self.team_id[:8]} user={self.user_id[:8]} role={self.role.value}>"


# ── TeamInvitation ─────────────────────────────────────────────────────────────

class TeamInvitation(db.Model):
    """An invitation sent by a team leader to a prospective student member."""
    __tablename__ = "team_invitations"
    __table_args__ = (
        db.UniqueConstraint("team_id", "invitee_id", name="uq_team_invitation"),
    )

    id           = db.Column(db.String(36), primary_key=True, default=_uuid)
    team_id      = db.Column(db.String(36), db.ForeignKey("teams.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    inviter_id   = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="SET NULL"),
                             nullable=True)
    invitee_id   = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    status       = db.Column(db.Enum(InvitationStatus), nullable=False,
                             default=InvitationStatus.PENDING)
    created_at   = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    responded_at = db.Column(db.DateTime(timezone=True), nullable=True)

    team         = db.relationship("Team", back_populates="invitations")
    invitee      = db.relationship("User", foreign_keys=[invitee_id])

    def __repr__(self) -> str:
        return f"<TeamInvitation team={self.team_id[:8]} invitee={self.invitee_id[:8]} {self.status.value}>"


# ── TeamJoinRequest ────────────────────────────────────────────────────────────

class TeamJoinRequest(db.Model):
    """A join request submitted by a student to a Team Room."""
    __tablename__ = "team_join_requests"
    __table_args__ = (
        db.UniqueConstraint("team_id", "requester_id", name="uq_team_join_request"),
    )

    id           = db.Column(db.String(36), primary_key=True, default=_uuid)
    team_id      = db.Column(db.String(36), db.ForeignKey("teams.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    requester_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    message      = db.Column(db.String(500), nullable=True)
    status       = db.Column(db.Enum(JoinRequestStatus), nullable=False,
                             default=JoinRequestStatus.PENDING)
    created_at   = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    responded_at = db.Column(db.DateTime(timezone=True), nullable=True)

    team         = db.relationship("Team", back_populates="join_requests")
    requester    = db.relationship("User", foreign_keys=[requester_id])

    def __repr__(self) -> str:
        return f"<TeamJoinRequest team={self.team_id[:8]} requester={self.requester_id[:8]} {self.status.value}>"


# ── TeamMentorRelationship ─────────────────────────────────────────────────────

class TeamMentorRelationship(db.Model):
    """
    Faculty mentor or supervisor relationship with a Team Room.
    Faculty must NOT be inserted into team_members.
    Both the team and the faculty member must belong to the same unit_id.
    """
    __tablename__ = "team_mentor_relationships"
    __table_args__ = (
        db.UniqueConstraint("team_id", "faculty_id", name="uq_team_mentor"),
    )

    id           = db.Column(db.String(36), primary_key=True, default=_uuid)
    team_id      = db.Column(db.String(36), db.ForeignKey("teams.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    faculty_id   = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    mentor_role  = db.Column(db.Enum(MentorRole), nullable=False, default=MentorRole.MENTOR)
    assigned_by  = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="SET NULL"),
                             nullable=True)
    assigned_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)

    team         = db.relationship("Team", back_populates="mentor_relationships")
    faculty      = db.relationship("User", foreign_keys=[faculty_id])

    def __repr__(self) -> str:
        return f"<TeamMentorRelationship team={self.team_id[:8]} faculty={self.faculty_id[:8]} {self.mentor_role.value}>"
