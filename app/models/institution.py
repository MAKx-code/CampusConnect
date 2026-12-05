"""
CampusConnect — app/models/institution.py

Institution, InstitutionalUnit, Department models.

Plan §4 Institutional Hierarchy Design, §5 Core Identity Tables.

Key rules from the plan:
- All primary keys use UUID (str length 36).
- InstitutionalUnit is the hard campus-community boundary.
- Departments belong to exactly one InstitutionalUnit.
- academic_calendar_start_month (1–12, default 6) is on InstitutionalUnit.
- An Institution may have a parent Institution (self-referential FK for
  university → constituent college hierarchies).
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone

from ..extensions import db


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class InstitutionType(str, enum.Enum):
    INDEPENDENT_COLLEGE  = "INDEPENDENT_COLLEGE"
    UNIVERSITY           = "UNIVERSITY"
    CONSTITUENT_COLLEGE  = "CONSTITUENT_COLLEGE"
    SCHOOL               = "SCHOOL"
    FACULTY_UNIT         = "FACULTY_UNIT"


class InstitutionStatus(str, enum.Enum):
    PENDING    = "PENDING"      # newly requested / awaiting activation
    ACTIVE     = "ACTIVE"       # live on the platform
    SUSPENDED  = "SUSPENDED"    # temporarily disabled
    INACTIVE   = "INACTIVE"     # permanently closed


# ---------------------------------------------------------------------------
# Institution
# ---------------------------------------------------------------------------

class Institution(db.Model):
    """
    A legal institutional entity (university, independent college, etc.).

    The Institution table holds the legal entity.  InstitutionalUnit (below)
    holds the campus-community boundary.  For a simple independent college
    these map one-to-one; for a university they diverge.
    """

    __tablename__ = "institutions"

    id: str = db.Column(db.String(36), primary_key=True, default=_uuid)

    # Core identity
    name:    str = db.Column(db.String(255), nullable=False)
    type:    str = db.Column(
        db.Enum(InstitutionType, name="institution_type"),
        nullable=False,
        default=InstitutionType.INDEPENDENT_COLLEGE,
    )

    # Self-referential parent (university → constituent college)
    parent_id: str | None = db.Column(
        db.String(36),
        db.ForeignKey("institutions.id", name="fk_institution_parent"),
        nullable=True,
    )

    # Contact / verification info
    official_website:      str | None = db.Column(db.String(512), nullable=True)
    official_contact_email: str | None = db.Column(db.String(255), nullable=True)
    official_contact_phone: str | None = db.Column(db.String(50),  nullable=True)
    address:               str | None = db.Column(db.Text,         nullable=True)
    city:                  str | None = db.Column(db.String(100),  nullable=True)
    state:                 str | None = db.Column(db.String(100),  nullable=True)
    country:               str = db.Column(db.String(100), nullable=False, default="India")

    # Status
    status: str = db.Column(
        db.Enum(InstitutionStatus, name="institution_status"),
        nullable=False,
        default=InstitutionStatus.PENDING,
    )
    verified:     bool = db.Column(db.Boolean, nullable=False, default=False)
    verified_at:  datetime | None = db.Column(db.DateTime(timezone=True), nullable=True)
    verified_by:  str | None = db.Column(db.String(36), nullable=True)  # admin user id
    activated_at: datetime | None = db.Column(db.DateTime(timezone=True), nullable=True)
    activated_by: str | None = db.Column(db.String(36), nullable=True)  # admin user id

    # Audit
    created_at: datetime = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_now
    )
    updated_at: datetime = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    # Notes (internal admin use)
    admin_notes: str | None = db.Column(db.Text, nullable=True)

    # Relationships
    parent = db.relationship(
        "Institution",
        remote_side="Institution.id",
        foreign_keys=[parent_id],
        backref="children",
    )
    units = db.relationship(
        "InstitutionalUnit",
        back_populates="institution",
        cascade="all, delete-orphan",
    )

    # Indexes
    __table_args__ = (
        db.Index("ix_institutions_name", "name"),
        db.Index("ix_institutions_status", "status"),
    )

    @property
    def is_active(self) -> bool:
        return self.status == InstitutionStatus.ACTIVE

    def __repr__(self) -> str:
        return f"<Institution {self.name!r} [{self.type}]>"


# ---------------------------------------------------------------------------
# InstitutionalUnit
# ---------------------------------------------------------------------------

class InstitutionalUnit(db.Model):
    """
    The hard campus-community boundary.

    Every piece of private campus data (feed posts, connections, team rooms,
    conversations, registry records) is scoped to an InstitutionalUnit.
    Cross-unit access is never permitted without an explicit future feature.

    academic_calendar_start_month: month number (1=Jan … 12=Dec) when the
    academic year begins for this unit.  Default is 6 (June).  This is a
    code-level default — institutions must configure this during onboarding.
    """

    __tablename__ = "institutional_units"

    id: str = db.Column(db.String(36), primary_key=True, default=_uuid)

    institution_id: str = db.Column(
        db.String(36),
        db.ForeignKey("institutions.id", name="fk_unit_institution"),
        nullable=False,
    )
    name: str = db.Column(db.String(255), nullable=False)
    short_name: str | None = db.Column(db.String(50), nullable=True)

    # Academic calendar — configurable per unit
    academic_calendar_start_month: int = db.Column(
        db.Integer, nullable=False, default=6
    )

    # Status
    active: bool = db.Column(db.Boolean, nullable=False, default=True)

    # Audit
    created_at: datetime = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_now
    )
    updated_at: datetime = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    # Relationships
    institution = db.relationship("Institution", back_populates="units")
    departments = db.relationship(
        "Department",
        back_populates="unit",
        cascade="all, delete-orphan",
    )

    # Indexes
    __table_args__ = (
        db.Index("ix_units_institution_id", "institution_id"),
        db.CheckConstraint(
            "academic_calendar_start_month >= 1 AND academic_calendar_start_month <= 12",
            name="ck_unit_calendar_month",
        ),
    )

    def __repr__(self) -> str:
        return f"<InstitutionalUnit {self.name!r}>"


# ---------------------------------------------------------------------------
# Department
# ---------------------------------------------------------------------------

class Department(db.Model):
    """
    An academic department within an InstitutionalUnit.

    HOD scope is exactly one department.
    """

    __tablename__ = "departments"

    id: str = db.Column(db.String(36), primary_key=True, default=_uuid)

    unit_id: str = db.Column(
        db.String(36),
        db.ForeignKey("institutional_units.id", name="fk_dept_unit"),
        nullable=False,
    )
    name: str  = db.Column(db.String(255), nullable=False)
    code: str | None = db.Column(db.String(20), nullable=True)   # e.g. "CSE", "ECE"
    active: bool = db.Column(db.Boolean, nullable=False, default=True)

    # Audit
    created_at: datetime = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_now
    )
    updated_at: datetime = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    # Relationships
    unit = db.relationship("InstitutionalUnit", back_populates="departments")

    # Constraints and indexes
    __table_args__ = (
        db.UniqueConstraint("unit_id", "code", name="uq_dept_unit_code"),
        db.Index("ix_dept_unit_id", "unit_id"),
    )

    def __repr__(self) -> str:
        return f"<Department {self.code or self.name!r}>"
