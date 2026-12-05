"""
CampusConnect — app/models/__init__.py

Imports all models so they are registered with SQLAlchemy's metadata
before Flask-Migrate generates migrations.
"""

from .institution import Institution, InstitutionalUnit, Department
from .college_request import CollegeRequest, CollegeRequestHistory
from .audit import AuditLog
from .principal_invitation import PrincipalInvitation
from .user import User, AccountStatus
from .registry import StudentRegistry, FacultyRegistry, EnrolmentStatus, EmploymentStatus, RecordSource
from .otp import OTPRecord, OTPPurpose, PasswordResetToken
from .rbac import Role, Permission, RoleAppointment, AppointmentPermissionGrant
from .account_deletion import AccountDeletionRequest, DeletionRequestStatus
from .profile import StudentProfile, FacultyProfile, ProfileVisibility
from .social import (
    Connection, ConnectionStatus,
    Block,
    Conversation, ConversationMember, Message,
    Notification, NotifType,
)
from .team import (
    Team, TeamMember, TeamInvitation, TeamJoinRequest, TeamMentorRelationship,
    TeamCategory, RecruitmentStatus, TeamMemberRole,
    InvitationStatus, JoinRequestStatus, MentorRole,
)
from .activity import (
    Post, Comment, Reaction,
    Announcement, Event, Opportunity,
    MentorshipRequest,
    Report, ModerationAction,
    PostVisibility, PostCategory, ModerationStatus,
    AnnouncementVisibility, EventStatus,
    RegistrationMode, RegistrationStatus, EventRegistration,
    OpportunityType, OpportunityStatus, ApplicationStatus, OpportunityApplication,
    MentorshipStatus,
    ReportTargetType, ReportStatus, ModerationActionType,
    PostBookmark,
)
from .support import SupportTicket, TicketReply, TicketStatus, TicketCategory
from .tutorial import TutorialProgress, WizardRole

__all__ = [
    # Milestone 2
    "Institution",
    "InstitutionalUnit",
    "Department",
    "CollegeRequest",
    "CollegeRequestHistory",
    "AuditLog",
    "PrincipalInvitation",
    # Milestone 3
    "User",
    "AccountStatus",
    "StudentRegistry",
    "FacultyRegistry",
    "EnrolmentStatus",
    "EmploymentStatus",
    "RecordSource",
    "OTPRecord",
    "OTPPurpose",
    "PasswordResetToken",
    "Role",
    "Permission",
    "RoleAppointment",
    "AppointmentPermissionGrant",
    # Milestone 4
    "AccountDeletionRequest",
    "DeletionRequestStatus",
    # Milestone 5
    "StudentProfile",
    "FacultyProfile",
    "ProfileVisibility",
    # Milestone 6
    "Connection",
    "ConnectionStatus",
    "Block",
    "Conversation",
    "ConversationMember",
    "Message",
    "Notification",
    "NotifType",
    # Milestone 7
    "Team",
    "TeamMember",
    "TeamInvitation",
    "TeamJoinRequest",
    "TeamMentorRelationship",
    "TeamCategory",
    "RecruitmentStatus",
    "TeamMemberRole",
    "InvitationStatus",
    "JoinRequestStatus",
    "MentorRole",
    # Milestone 8
    "Post",
    "Comment",
    "Reaction",
    "Announcement",
    "Event",
    "Opportunity",
    "MentorshipRequest",
    "Report",
    "ModerationAction",
    "PostVisibility",
    "PostCategory",
    "PostBookmark",
    "ModerationStatus",
    "AnnouncementVisibility",
    "EventStatus",
    "RegistrationMode",
    "RegistrationStatus",
    "EventRegistration",
    "OpportunityType",
    "OpportunityStatus",
    "ApplicationStatus",
    "OpportunityApplication",
    "MentorshipStatus",
    "ReportTargetType",
    "ReportStatus",
    "ModerationActionType",
    # Milestone 9
    "SupportTicket",
    "TicketReply",
    "TicketStatus",
    "TicketCategory",
    # Milestone 10
    "TutorialProgress",
    "WizardRole",
]
