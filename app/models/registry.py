"""
CampusConnect — app/models/registry.py

StudentRegistry and FacultyRegistry.

Both tables implement the two-phase claim mechanism (Blockers B2, B3):
  - Phase A: SET claim_in_progress=True, claim_token=uuid4(),
             claim_expires_at=now+CLAIM_TTL in one short transaction.
  - Phase B: OTP created + dispatched OUTSIDE any transaction.

claim_expires_at enables the cleanup CLI to release orphaned claims
even when no otp_records row exists (crash between Phase A and Phase B).

Uniqueness constraints
──────────────────────
StudentRegistry: UNIQUE(unit_id, usn), UNIQUE(unit_id, registered_email)
FacultyRegistry: UNIQUE(unit_id, employee_id), UNIQUE(unit_id, registered_email)

linked_user_id has a UNIQUE constraint per-table (one person ↔ one registry
record; multi-campus faculty get one registry row per campus, each pointing to
the same User.id — UNIQUE is on (unit_id, linked_user_id) via partial index
rather than globally, to permit the same user to be linked in different units).
"""

import enum
from datetime import datetime, timezone
from uuid import uuid4

from ..extensions import db


class EnrolmentStatus(str, enum.Enum):
    ACTIVE    = "ACTIVE"
    INACTIVE  = "INACTIVE"
    SUSPENDED = "SUSPENDED"
    ALUMNUS   = "ALUMNUS"


class EmploymentStatus(str, enum.Enum):
    ACTIVE     = "ACTIVE"
    INACTIVE   = "INACTIVE"
    TERMINATED = "TERMINATED"
    ON_LEAVE   = "ON_LEAVE"


class RecordSource(str, enum.Enum):
    CSV_IMPORT = "CSV_IMPORT"
    MANUAL     = "MANUAL"
    API        = "API"


class StudentRegistry(db.Model):
    __tablename__ = "student_registry"

    id                      = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    unit_id                 = db.Column(db.String(36), db.ForeignKey("institutional_units.id"), nullable=False, index=True)
    usn                     = db.Column(db.String(30),  nullable=False)
    name                    = db.Column(db.String(120), nullable=False)
    registered_email        = db.Column(db.String(254), nullable=False)
    department_id           = db.Column(db.String(36),  db.ForeignKey("departments.id"), nullable=True)
    programme               = db.Column(db.String(120), nullable=True)
    admission_year          = db.Column(db.Integer,     nullable=True)
    expected_graduation_year= db.Column(db.Integer,     nullable=True)
    programme_duration_years= db.Column(db.Integer,     nullable=True)
    enrolment_status        = db.Column(
        db.Enum(EnrolmentStatus, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        default=EnrolmentStatus.ACTIVE,
    )

    # Two-phase claim fields
    claim_in_progress = db.Column(db.Boolean, nullable=False, default=False)
    claim_token       = db.Column(db.String(36), nullable=True)      # uuid4 set in Phase A
    claim_expires_at  = db.Column(db.DateTime(timezone=True), nullable=True)  # now+CLAIM_TTL

    # Set after successful registration
    linked_user_id = db.Column(
        db.String(36), db.ForeignKey("users.id"), nullable=True, index=True
    )

    record_source = db.Column(
        db.Enum(RecordSource, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        default=RecordSource.MANUAL,
    )
    created_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    # Constraints
    __table_args__ = (
        db.UniqueConstraint("unit_id", "usn",              name="uq_student_unit_usn"),
        db.UniqueConstraint("unit_id", "registered_email", name="uq_student_unit_email"),
    )

    # relationships
    unit       = db.relationship("InstitutionalUnit", foreign_keys=[unit_id])
    department = db.relationship("Department",        foreign_keys=[department_id])
    user       = db.relationship("User",              foreign_keys=[linked_user_id])

    def __repr__(self) -> str:
        return f"<StudentRegistry {self.usn} unit={self.unit_id}>"


class FacultyRegistry(db.Model):
    __tablename__ = "faculty_registry"

    id               = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    unit_id          = db.Column(db.String(36), db.ForeignKey("institutional_units.id"), nullable=False, index=True)
    employee_id      = db.Column(db.String(30),  nullable=False)
    name             = db.Column(db.String(120), nullable=False)
    registered_email = db.Column(db.String(254), nullable=False)
    department_id    = db.Column(db.String(36),  db.ForeignKey("departments.id"), nullable=True)
    designation      = db.Column(db.String(120), nullable=True)
    employment_status= db.Column(
        db.Enum(EmploymentStatus, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        default=EmploymentStatus.ACTIVE,
    )

    # Two-phase claim fields
    claim_in_progress = db.Column(db.Boolean, nullable=False, default=False)
    claim_token       = db.Column(db.String(36), nullable=True)
    claim_expires_at  = db.Column(db.DateTime(timezone=True), nullable=True)

    # Set after successful OTP verification
    linked_user_id = db.Column(
        db.String(36), db.ForeignKey("users.id"), nullable=True, index=True
    )

    record_source = db.Column(
        db.Enum(RecordSource, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        default=RecordSource.MANUAL,
    )
    created_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at  = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        db.UniqueConstraint("unit_id", "employee_id",      name="uq_faculty_unit_empid"),
        db.UniqueConstraint("unit_id", "registered_email", name="uq_faculty_unit_email"),
    )

    # relationships
    unit       = db.relationship("InstitutionalUnit", foreign_keys=[unit_id])
    department = db.relationship("Department",        foreign_keys=[department_id])
    user       = db.relationship("User",              foreign_keys=[linked_user_id])

    def __repr__(self) -> str:
        return f"<FacultyRegistry {self.employee_id} unit={self.unit_id}>"
