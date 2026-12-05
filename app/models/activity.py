"""
CampusConnect — app/models/activity.py

Milestone 8: Campus Activity models.

Models:
  Post           — campus feed post (unit-scoped)
  Comment        — comment on a post
  Reaction       — emoji reaction to a post or comment
  Announcement   — official announcement (Principal/HOD published)
  Event          — campus or department event
  Opportunity    — internship, project, competition, etc.
  MentorshipRequest — student→faculty mentorship request

All primary keys are UUID strings.
All tables are unit-scoped via unit_id.
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone
from uuid import uuid4

from ..extensions import db


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid4())


# ── Enums ─────────────────────────────────────────────────────────────────────

class PostVisibility(str, enum.Enum):
    PUBLIC_CAMPUS = "PUBLIC_CAMPUS"   # all verified members of institution
    CONNECTIONS   = "CONNECTIONS"     # accepted connections only
    DEPARTMENT    = "DEPARTMENT"      # members of author's department only
    TEAM          = "TEAM"            # team members only


class PostCategory(str, enum.Enum):
    GENERAL         = "GENERAL"
    PROJECT         = "PROJECT"
    DISCUSSION      = "DISCUSSION"
    ACHIEVEMENT     = "ACHIEVEMENT"
    RESEARCH        = "RESEARCH"
    OPPORTUNITY     = "OPPORTUNITY"
    CAMPUS_UPDATE   = "CAMPUS_UPDATE"


class ModerationStatus(str, enum.Enum):
    VISIBLE  = "VISIBLE"
    HIDDEN   = "HIDDEN"    # hidden by moderation action
    REMOVED  = "REMOVED"   # hard-removed by moderator (body cleared)


class AnnouncementVisibility(str, enum.Enum):
    UNIT_WIDE   = "UNIT_WIDE"    # all verified members
    DEPARTMENT  = "DEPARTMENT"  # specific department only


class EventStatus(str, enum.Enum):
    DRAFT     = "DRAFT"
    PUBLISHED = "PUBLISHED"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"


class OpportunityType(str, enum.Enum):
    INTERNSHIP   = "INTERNSHIP"
    PROJECT      = "PROJECT"
    COMPETITION  = "COMPETITION"
    SCHOLARSHIP  = "SCHOLARSHIP"
    JOB          = "JOB"
    OTHER        = "OTHER"


class RegistrationMode(str, enum.Enum):
    DIRECT   = "DIRECT"    # register immediately with no approval
    APPROVAL = "APPROVAL"  # registration requires organiser approval


class RegistrationStatus(str, enum.Enum):
    REGISTERED  = "REGISTERED"   # direct registration confirmed
    PENDING     = "PENDING"      # awaiting approval (approval-mode)
    APPROVED    = "APPROVED"     # organiser approved
    REJECTED    = "REJECTED"     # organiser rejected
    CANCELLED   = "CANCELLED"    # registrant cancelled


class ApplicationStatus(str, enum.Enum):
    SUBMITTED    = "SUBMITTED"
    UNDER_REVIEW = "UNDER_REVIEW"
    SHORTLISTED  = "SHORTLISTED"
    ACCEPTED     = "ACCEPTED"
    REJECTED     = "REJECTED"
    WITHDRAWN    = "WITHDRAWN"


class OpportunityStatus(str, enum.Enum):
    OPEN   = "OPEN"
    CLOSED = "CLOSED"


class MentorshipStatus(str, enum.Enum):
    PENDING  = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"


class ReportTargetType(str, enum.Enum):
    POST         = "POST"
    COMMENT      = "COMMENT"
    ANNOUNCEMENT = "ANNOUNCEMENT"
    USER         = "USER"


class ReportStatus(str, enum.Enum):
    PENDING   = "PENDING"
    REVIEWED  = "REVIEWED"
    DISMISSED = "DISMISSED"
    ACTIONED  = "ACTIONED"


class ModerationActionType(str, enum.Enum):
    HIDE_CONTENT   = "HIDE_CONTENT"
    REMOVE_CONTENT = "REMOVE_CONTENT"
    WARN_USER      = "WARN_USER"
    DISMISS_REPORT = "DISMISS_REPORT"


# ── Post ──────────────────────────────────────────────────────────────────────

class Post(db.Model):
    """
    A campus feed post authored by a verified campus member.

    unit_id:  campus community this post belongs to — never cross-unit.
    author_id: the user who created the post.
    visibility: PUBLIC_CAMPUS (default) | DEPARTMENT | TEAM.
    moderation_status: VISIBLE | HIDDEN | REMOVED.
    is_edited: set True when body is updated.
    """
    __tablename__ = "posts"

    id                 = db.Column(db.String(36), primary_key=True, default=_uuid)
    unit_id            = db.Column(db.String(36), db.ForeignKey("institutional_units.id",
                                   ondelete="CASCADE"), nullable=False, index=True)
    author_id          = db.Column(db.String(36), db.ForeignKey("users.id",
                                   ondelete="SET NULL"), nullable=True, index=True)
    body               = db.Column(db.Text, nullable=False)
    image_url          = db.Column(db.String(500), nullable=True)
    link_url           = db.Column(db.String(500), nullable=True)
    visibility         = db.Column(db.Enum(PostVisibility), nullable=False,
                                   default=PostVisibility.PUBLIC_CAMPUS)
    category           = db.Column(db.Enum(PostCategory), nullable=False,
                                   default=PostCategory.GENERAL)
    moderation_status  = db.Column(db.Enum(ModerationStatus), nullable=False,
                                   default=ModerationStatus.VISIBLE)
    is_edited          = db.Column(db.Boolean, nullable=False, default=False)
    # share_of_id: set when this post is a repost/share of another post
    share_of_id        = db.Column(db.String(36), db.ForeignKey("posts.id",
                                   ondelete="SET NULL"), nullable=True)
    created_at         = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    updated_at         = db.Column(db.DateTime(timezone=True), nullable=False, default=_now,
                                   onupdate=_now)

    author    = db.relationship("User", foreign_keys=[author_id], lazy="select")
    shared_post = db.relationship("Post", foreign_keys=[share_of_id], remote_side="Post.id",
                                  lazy="select")
    comments = db.relationship("Comment", back_populates="post",
                               lazy="dynamic", cascade="all, delete-orphan",
                               order_by="Comment.created_at")
    reactions = db.relationship("Reaction", back_populates="post",
                                lazy="dynamic", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<Post {self.id[:8]} unit={self.unit_id[:8]}>"


# ── Comment ───────────────────────────────────────────────────────────────────

class Comment(db.Model):
    """A comment on a Post."""
    __tablename__ = "comments"

    id                = db.Column(db.String(36), primary_key=True, default=_uuid)
    post_id           = db.Column(db.String(36), db.ForeignKey("posts.id", ondelete="CASCADE"),
                                  nullable=False, index=True)
    author_id         = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="SET NULL"),
                                  nullable=True, index=True)
    body              = db.Column(db.Text, nullable=False)
    moderation_status = db.Column(db.Enum(ModerationStatus), nullable=False,
                                  default=ModerationStatus.VISIBLE)
    is_edited         = db.Column(db.Boolean, nullable=False, default=False)
    created_at        = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    updated_at        = db.Column(db.DateTime(timezone=True), nullable=False, default=_now,
                                  onupdate=_now)

    post   = db.relationship("Post", back_populates="comments")
    author = db.relationship("User", foreign_keys=[author_id], lazy="select")

    def __repr__(self) -> str:
        return f"<Comment {self.id[:8]} on {self.post_id[:8]}>"


# ── Reaction ──────────────────────────────────────────────────────────────────

class Reaction(db.Model):
    """
    A single emoji reaction by a user to a Post.

    UniqueConstraint(post_id, user_id) prevents double-reacting.
    emoji is a short string key (e.g. 'like', 'heart', 'celebrate').
    """
    __tablename__ = "reactions"
    __table_args__ = (
        db.UniqueConstraint("post_id", "user_id", name="uq_post_reaction"),
    )

    id         = db.Column(db.String(36), primary_key=True, default=_uuid)
    post_id    = db.Column(db.String(36), db.ForeignKey("posts.id", ondelete="CASCADE"),
                           nullable=False, index=True)
    user_id    = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                           nullable=False, index=True)
    emoji      = db.Column(db.String(32), nullable=False, default="like")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)

    post = db.relationship("Post", back_populates="reactions")
    user = db.relationship("User", foreign_keys=[user_id], lazy="select")

    def __repr__(self) -> str:
        return f"<Reaction {self.emoji} by {self.user_id[:8]} on {self.post_id[:8]}>"


# ── Announcement ──────────────────────────────────────────────────────────────

class Announcement(db.Model):
    """
    Official announcement published by Principal (UNIT_WIDE) or HOD (DEPARTMENT).

    department_id: required when visibility == DEPARTMENT.
    is_pinned: pinned announcements appear at the top of the board.
    """
    __tablename__ = "announcements"

    id            = db.Column(db.String(36), primary_key=True, default=_uuid)
    unit_id       = db.Column(db.String(36), db.ForeignKey("institutional_units.id",
                               ondelete="CASCADE"), nullable=False, index=True)
    author_id     = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="SET NULL"),
                               nullable=True, index=True)
    department_id = db.Column(db.String(36), db.ForeignKey("departments.id", ondelete="SET NULL"),
                               nullable=True, index=True)
    title         = db.Column(db.String(200), nullable=False)
    body          = db.Column(db.Text, nullable=False)
    visibility    = db.Column(db.Enum(AnnouncementVisibility), nullable=False,
                               default=AnnouncementVisibility.UNIT_WIDE)
    is_pinned     = db.Column(db.Boolean, nullable=False, default=False)
    expires_at    = db.Column(db.DateTime(timezone=True), nullable=True)
    published_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    updated_at    = db.Column(db.DateTime(timezone=True), nullable=False, default=_now,
                               onupdate=_now)

    author     = db.relationship("User", foreign_keys=[author_id], lazy="select")
    department = db.relationship("Department", foreign_keys=[department_id], lazy="select")

    def __repr__(self) -> str:
        return f"<Announcement '{self.title[:30]}' unit={self.unit_id[:8]}>"


# ── Event ─────────────────────────────────────────────────────────────────────

class Event(db.Model):
    """
    A campus or department event.

    organiser_id: the user who created the event.
    department_id: optional — if set, event is scoped to that department.
    event_date: UTC datetime of the event.
    registration_deadline: optional registration cutoff.
    """
    __tablename__ = "events"

    id                    = db.Column(db.String(36), primary_key=True, default=_uuid)
    unit_id               = db.Column(db.String(36), db.ForeignKey("institutional_units.id",
                                       ondelete="CASCADE"), nullable=False, index=True)
    organiser_id          = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="SET NULL"),
                                       nullable=True, index=True)
    department_id         = db.Column(db.String(36), db.ForeignKey("departments.id", ondelete="SET NULL"),
                                       nullable=True)
    title                 = db.Column(db.String(200), nullable=False)
    description           = db.Column(db.Text, nullable=True)
    venue                 = db.Column(db.String(300), nullable=True)
    is_online             = db.Column(db.Boolean, nullable=False, default=False)
    online_link           = db.Column(db.String(500), nullable=True)
    event_date            = db.Column(db.DateTime(timezone=True), nullable=False)
    registration_deadline = db.Column(db.DateTime(timezone=True), nullable=True)
    eligibility           = db.Column(db.String(500), nullable=True)
    registration_link     = db.Column(db.String(500), nullable=True)
    registration_mode     = db.Column(db.Enum(RegistrationMode), nullable=False,
                                       default=RegistrationMode.DIRECT)
    capacity              = db.Column(db.Integer, nullable=True)  # None = unlimited
    status                = db.Column(db.Enum(EventStatus), nullable=False,
                                       default=EventStatus.PUBLISHED)
    created_at            = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    updated_at            = db.Column(db.DateTime(timezone=True), nullable=False, default=_now,
                                       onupdate=_now)

    organiser      = db.relationship("User", foreign_keys=[organiser_id], lazy="select")
    department     = db.relationship("Department", foreign_keys=[department_id], lazy="select")
    registrations  = db.relationship("EventRegistration", back_populates="event",
                                      lazy="dynamic", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<Event '{self.title[:30]}' unit={self.unit_id[:8]}>"


# ── Opportunity ───────────────────────────────────────────────────────────────

class Opportunity(db.Model):
    """
    An opportunity posted by faculty or admin (internship, project, competition, etc.).

    author_id: faculty or admin who posted it.
    deadline: optional application deadline.
    """
    __tablename__ = "opportunities"

    id          = db.Column(db.String(36), primary_key=True, default=_uuid)
    unit_id     = db.Column(db.String(36), db.ForeignKey("institutional_units.id",
                             ondelete="CASCADE"), nullable=False, index=True)
    author_id   = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="SET NULL"),
                             nullable=True, index=True)
    opp_type    = db.Column(db.Enum(OpportunityType), nullable=False,
                             default=OpportunityType.OTHER)
    title       = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    eligibility = db.Column(db.String(500), nullable=True)
    deadline    = db.Column(db.DateTime(timezone=True), nullable=True)
    link        = db.Column(db.String(500), nullable=True)
    status      = db.Column(db.Enum(OpportunityStatus), nullable=False,
                             default=OpportunityStatus.OPEN)
    created_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    updated_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=_now,
                             onupdate=_now)

    author       = db.relationship("User", foreign_keys=[author_id], lazy="select")
    applications = db.relationship("OpportunityApplication", back_populates="opportunity",
                                    lazy="dynamic", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<Opportunity '{self.title[:30]}' unit={self.unit_id[:8]}>"


# ── MentorshipRequest ─────────────────────────────────────────────────────────

class MentorshipRequest(db.Model):
    """
    A student's request to be mentored by a specific faculty member.

    unit_id: the campus community in which the mentorship is requested.
    student_id: the student making the request.
    faculty_id: the target faculty member.
    status: PENDING | ACCEPTED | REJECTED | WITHDRAWN.

    Uniqueness: a student may have at most one PENDING or ACCEPTED request per faculty.
    (Enforced at service layer; a UniqueConstraint on (student_id, faculty_id)
    would prevent resubmission after rejection — service checks status instead.)
    """
    __tablename__ = "mentorship_requests"

    id          = db.Column(db.String(36), primary_key=True, default=_uuid)
    unit_id     = db.Column(db.String(36), db.ForeignKey("institutional_units.id",
                             ondelete="CASCADE"), nullable=False, index=True)
    student_id  = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    faculty_id  = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    message     = db.Column(db.String(1000), nullable=True)
    status      = db.Column(db.Enum(MentorshipStatus), nullable=False,
                             default=MentorshipStatus.PENDING)
    created_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    updated_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=_now,
                             onupdate=_now)

    student = db.relationship("User", foreign_keys=[student_id], lazy="select")
    faculty = db.relationship("User", foreign_keys=[faculty_id], lazy="select")

    def __repr__(self) -> str:
        return f"<MentorshipRequest {self.student_id[:8]}→{self.faculty_id[:8]} {self.status.value}>"


# ── Report ────────────────────────────────────────────────────────────────────

class Report(db.Model):
    """Content or user report submitted by a campus member."""
    __tablename__ = "reports"

    id          = db.Column(db.String(36), primary_key=True, default=_uuid)
    unit_id     = db.Column(db.String(36), db.ForeignKey("institutional_units.id",
                             ondelete="CASCADE"), nullable=False, index=True)
    reporter_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="SET NULL"),
                             nullable=True, index=True)
    target_type = db.Column(db.Enum(ReportTargetType), nullable=False)
    target_id   = db.Column(db.String(36), nullable=False, index=True)
    reason      = db.Column(db.String(100), nullable=False)
    details     = db.Column(db.String(1000), nullable=True)
    status      = db.Column(db.Enum(ReportStatus), nullable=False,
                             default=ReportStatus.PENDING)
    created_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)

    reporter = db.relationship("User", foreign_keys=[reporter_id], lazy="select")

    def __repr__(self) -> str:
        return f"<Report {self.target_type.value}:{self.target_id[:8]} status={self.status.value}>"


# ── ModerationAction ──────────────────────────────────────────────────────────

class ModerationAction(db.Model):
    """
    A moderation action taken on a Report.

    moderator_id: the user (Principal/HOD/admin) who took the action.
    report_id: the report being actioned.
    action_type: HIDE_CONTENT | REMOVE_CONTENT | WARN_USER | DISMISS_REPORT.
    notes: internal notes not shown to the reporter.
    """
    __tablename__ = "moderation_actions"

    id           = db.Column(db.String(36), primary_key=True, default=_uuid)
    report_id    = db.Column(db.String(36), db.ForeignKey("reports.id", ondelete="CASCADE"),
                              nullable=False, index=True)
    moderator_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="SET NULL"),
                              nullable=True, index=True)
    action_type  = db.Column(db.Enum(ModerationActionType), nullable=False)
    notes        = db.Column(db.String(1000), nullable=True)
    created_at   = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)

    report    = db.relationship("Report", foreign_keys=[report_id], lazy="select")
    moderator = db.relationship("User", foreign_keys=[moderator_id], lazy="select")

    def __repr__(self) -> str:
        return f"<ModerationAction {self.action_type.value} on report={self.report_id[:8]}>"


# ── EventRegistration ─────────────────────────────────────────────────────────

class EventRegistration(db.Model):
    """
    A user's registration for an Event.

    Supports two registration modes:
      DIRECT   — registration immediately confirmed (status=REGISTERED).
      APPROVAL — registration requires organiser confirmation (status=PENDING → APPROVED/REJECTED).

    Uniqueness: one registration per (event_id, registrant_id).
    Capacity enforcement: service layer checks before INSERT.
    """
    __tablename__ = "event_registrations"
    __table_args__ = (
        db.UniqueConstraint("event_id", "registrant_id", name="uq_event_registrant"),
    )

    id            = db.Column(db.String(36), primary_key=True, default=_uuid)
    event_id      = db.Column(db.String(36), db.ForeignKey("events.id", ondelete="CASCADE"),
                               nullable=False, index=True)
    registrant_id = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                               nullable=False, index=True)
    status        = db.Column(db.Enum(RegistrationStatus), nullable=False,
                               default=RegistrationStatus.REGISTERED)
    created_at    = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    updated_at    = db.Column(db.DateTime(timezone=True), nullable=False, default=_now,
                               onupdate=_now)

    event      = db.relationship("Event", back_populates="registrations")
    registrant = db.relationship("User", foreign_keys=[registrant_id], lazy="select")

    def __repr__(self) -> str:
        return f"<EventRegistration event={self.event_id[:8]} user={self.registrant_id[:8]} status={self.status.value}>"


# ── OpportunityApplication ────────────────────────────────────────────────────

class OpportunityApplication(db.Model):
    """
    An in-app application for an Opportunity.

    Only created for in-app applications (Opportunity.link is None or publisher
    chose in-app mode).  External-link opportunities redirect to Opportunity.link.

    Uniqueness: one application per (opportunity_id, applicant_id).
    """
    __tablename__ = "opportunity_applications"
    __table_args__ = (
        db.UniqueConstraint("opportunity_id", "applicant_id", name="uq_opp_applicant"),
    )

    id               = db.Column(db.String(36), primary_key=True, default=_uuid)
    opportunity_id   = db.Column(db.String(36), db.ForeignKey("opportunities.id", ondelete="CASCADE"),
                                  nullable=False, index=True)
    applicant_id     = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                                  nullable=False, index=True)
    cover_note       = db.Column(db.String(2000), nullable=True)
    status           = db.Column(db.Enum(ApplicationStatus), nullable=False,
                                  default=ApplicationStatus.SUBMITTED)
    created_at       = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    updated_at       = db.Column(db.DateTime(timezone=True), nullable=False, default=_now,
                                  onupdate=_now)

    opportunity = db.relationship("Opportunity", back_populates="applications")
    applicant   = db.relationship("User", foreign_keys=[applicant_id], lazy="select")

    def __repr__(self) -> str:
        return f"<OppApplication opp={self.opportunity_id[:8]} user={self.applicant_id[:8]} status={self.status.value}>"


# ── PostBookmark ──────────────────────────────────────────────────────────────

class PostBookmark(db.Model):
    """A user's saved/bookmarked post."""
    __tablename__ = "post_bookmarks"
    __table_args__ = (
        db.UniqueConstraint("post_id", "user_id", name="uq_bookmark_post_user"),
    )

    id         = db.Column(db.String(36), primary_key=True, default=_uuid)
    post_id    = db.Column(db.String(36), db.ForeignKey("posts.id", ondelete="CASCADE"),
                            nullable=False, index=True)
    user_id    = db.Column(db.String(36), db.ForeignKey("users.id", ondelete="CASCADE"),
                            nullable=False, index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)

    post = db.relationship("Post", foreign_keys=[post_id], lazy="select")
    user = db.relationship("User", foreign_keys=[user_id], lazy="select")

    def __repr__(self) -> str:
        return f"<PostBookmark post={self.post_id[:8]} user={self.user_id[:8]}>"
