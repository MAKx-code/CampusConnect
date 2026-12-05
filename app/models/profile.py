"""
CampusConnect — app/models/profile.py

StudentProfile and FacultyProfile.

Uniqueness constraints
──────────────────────
StudentProfile: UNIQUE(user_id)        — one student = one institutional unit
FacultyProfile: UNIQUE(user_id, unit_id) — faculty may have profiles at multiple units

Profile URLs use the User's UUID: /profile/<unit_id>/<user_uuid>

Privacy
───────
display_name is always visible within the unit (no visibility column).
All other optional fields have a corresponding visibility_* column.
  UNIT_ONLY — visible to all verified members of the same InstitutionalUnit
  PRIVATE   — hidden from all other users (owner always sees their own data)

Private fields are excluded from both discovery queries (at the DB level) and
from the template context via profile_service.build_profile_view() /
build_card_view().

Designation (faculty)
─────────────────────
verified_designation   — read-only; populated from FacultyRegistry.designation
                         at profile creation; never updated by a route handler.
self_reported_designation — editable; stored separately; always displayed with
                            an explicit "unverified" label.  Never implied as
                            institutionally verified.
"""

import enum
from datetime import datetime, timezone
from uuid import uuid4

from ..extensions import db


class ProfileVisibility(str, enum.Enum):
    UNIT_ONLY = "UNIT_ONLY"   # visible to all verified members of the same unit
    PRIVATE   = "PRIVATE"     # hidden from all other users


class StudentProfile(db.Model):
    __tablename__ = "student_profiles"

    id           = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id      = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False, unique=True, index=True)
    unit_id      = db.Column(db.String(36), db.ForeignKey("institutional_units.id"), nullable=False, index=True)

    display_name = db.Column(db.String(120), nullable=False)
    bio          = db.Column(db.Text, nullable=True)
    skills       = db.Column(db.Text, nullable=True)    # comma-separated
    interests    = db.Column(db.Text, nullable=True)    # comma-separated
    portfolio_url = db.Column(db.String(500), nullable=True)
    photo_filename = db.Column(db.String(255), nullable=True)
    profile_complete = db.Column(db.Boolean, nullable=False, default=False)

    visibility_bio       = db.Column(
        db.Enum(ProfileVisibility, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=ProfileVisibility.UNIT_ONLY,
    )
    visibility_skills    = db.Column(
        db.Enum(ProfileVisibility, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=ProfileVisibility.UNIT_ONLY,
    )
    visibility_interests = db.Column(
        db.Enum(ProfileVisibility, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=ProfileVisibility.UNIT_ONLY,
    )
    visibility_portfolio = db.Column(
        db.Enum(ProfileVisibility, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=ProfileVisibility.UNIT_ONLY,
    )
    visibility_photo     = db.Column(
        db.Enum(ProfileVisibility, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=ProfileVisibility.UNIT_ONLY,
    )

    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False,
                           default=lambda: datetime.now(timezone.utc),
                           onupdate=lambda: datetime.now(timezone.utc))

    # relationships
    user = db.relationship("User", foreign_keys=[user_id],
                           backref=db.backref("student_profile", uselist=False))
    unit = db.relationship("InstitutionalUnit", foreign_keys=[unit_id])

    @property
    def skills_list(self) -> list[str]:
        if not self.skills:
            return []
        return [s.strip() for s in self.skills.split(",") if s.strip()]

    @property
    def interests_list(self) -> list[str]:
        if not self.interests:
            return []
        return [s.strip() for s in self.interests.split(",") if s.strip()]

    def __repr__(self) -> str:
        return f"<StudentProfile user={self.user_id} unit={self.unit_id}>"


class FacultyProfile(db.Model):
    __tablename__ = "faculty_profiles"

    id            = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id       = db.Column(db.String(36), db.ForeignKey("users.id"),               nullable=False, index=True)
    unit_id       = db.Column(db.String(36), db.ForeignKey("institutional_units.id"), nullable=False, index=True)
    department_id = db.Column(db.String(36), db.ForeignKey("departments.id"),         nullable=True)

    display_name             = db.Column(db.String(120), nullable=False)
    # verified_designation: read-only; sourced from FacultyRegistry at creation; never editable
    verified_designation     = db.Column(db.String(120), nullable=True)
    # self_reported_designation: editable; always displayed with "unverified" label
    self_reported_designation = db.Column(db.String(120), nullable=True)

    expertise          = db.Column(db.Text, nullable=True)   # comma-separated
    research_interests = db.Column(db.Text, nullable=True)   # comma-separated
    professional_bio   = db.Column(db.Text, nullable=True)
    portfolio_url      = db.Column(db.String(500), nullable=True)
    photo_filename     = db.Column(db.String(255), nullable=True)
    profile_complete   = db.Column(db.Boolean, nullable=False, default=False)

    visibility_bio       = db.Column(
        db.Enum(ProfileVisibility, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=ProfileVisibility.UNIT_ONLY,
    )
    visibility_expertise = db.Column(
        db.Enum(ProfileVisibility, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=ProfileVisibility.UNIT_ONLY,
    )
    visibility_research  = db.Column(
        db.Enum(ProfileVisibility, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=ProfileVisibility.UNIT_ONLY,
    )
    visibility_portfolio = db.Column(
        db.Enum(ProfileVisibility, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=ProfileVisibility.UNIT_ONLY,
    )
    visibility_photo     = db.Column(
        db.Enum(ProfileVisibility, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=ProfileVisibility.UNIT_ONLY,
    )

    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False,
                           default=lambda: datetime.now(timezone.utc),
                           onupdate=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        db.UniqueConstraint("user_id", "unit_id", name="uq_faculty_profile_user_unit"),
    )

    # relationships
    user       = db.relationship("User",              foreign_keys=[user_id],
                                  backref=db.backref("faculty_profiles", lazy="dynamic"))
    unit       = db.relationship("InstitutionalUnit", foreign_keys=[unit_id])
    department = db.relationship("Department",        foreign_keys=[department_id])

    @property
    def expertise_list(self) -> list[str]:
        if not self.expertise:
            return []
        return [s.strip() for s in self.expertise.split(",") if s.strip()]

    @property
    def research_list(self) -> list[str]:
        if not self.research_interests:
            return []
        return [s.strip() for s in self.research_interests.split(",") if s.strip()]

    def __repr__(self) -> str:
        return f"<FacultyProfile user={self.user_id} unit={self.unit_id}>"
