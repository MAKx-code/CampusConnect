"""
CampusConnect — app/models/user.py

The User model is global.  A single User may hold role_appointments at
multiple institutional units (multi-campus faculty, Blocker B4).
There is no unit_id on the User model itself.

Account lifecycle statuses
──────────────────────────
PENDING_PROFILE   — OTP verified; waiting for profile onboarding wizard
PENDING_APPROVAL  — Faculty OTP verified; waiting for Principal approval
ACTIVE            — Full access; role_appointments determine what is allowed
SUSPENDED         — Administrator action; login blocked
DEACTIVATED       — User-requested temporary deactivation; login blocked
DELETION_PENDING  — Reserved for permanent deletion (deferred to M11); login
                    blocked.  Users cannot reach this status through the UI
                    until the deletion feature is re-enabled with an approved
                    institutional data-retention policy.
REJECTED          — Faculty registration rejected by Principal
"""

import enum
from datetime import datetime, timezone
from uuid import uuid4

from flask_login import UserMixin

from ..extensions import db


class AccountStatus(str, enum.Enum):
    PENDING_PROFILE  = "PENDING_PROFILE"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    ACTIVE           = "ACTIVE"
    SUSPENDED        = "SUSPENDED"
    DEACTIVATED      = "DEACTIVATED"
    DELETION_PENDING = "DELETION_PENDING"
    REJECTED         = "REJECTED"


class User(UserMixin, db.Model):
    """
    Global user record.  One row per person across the whole platform.
    Profile data lives in student_profiles / faculty_profiles (Milestone 5).
    """

    __tablename__ = "users"

    id             = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    email          = db.Column(db.String(254), nullable=False, unique=True, index=True)
    password_hash  = db.Column(db.String(512), nullable=True)   # NULL until password set
    account_status = db.Column(
        db.Enum(AccountStatus, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        default=AccountStatus.PENDING_PROFILE,
    )
    display_name   = db.Column(db.String(120), nullable=True)
    created_at     = db.Column(
        db.DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    last_login_at  = db.Column(db.DateTime(timezone=True), nullable=True)

    # relationships (back-references populated by related models)
    role_appointments = db.relationship(
        "RoleAppointment", back_populates="user", lazy="dynamic",
        foreign_keys="RoleAppointment.user_id",
    )
    otp_records = db.relationship(
        "OTPRecord", back_populates="user", lazy="dynamic",
        foreign_keys="OTPRecord.user_id",
    )
    password_reset_tokens = db.relationship(
        "PasswordResetToken", back_populates="user", lazy="dynamic",
    )

    # ── Flask-Login ──────────────────────────────────────────────────────────
    def get_id(self) -> str:
        return self.id

    @property
    def is_active(self) -> bool:  # type: ignore[override]
        """
        Flask-Login calls this to decide whether a session is valid.

        We allow sessions for:
          PENDING_PROFILE   — needs to create a password and complete onboarding
          PENDING_APPROVAL  — needs to see their approval-status page
          ACTIVE            — full access (role_appointments determine what is permitted)
          REJECTED          — needs to reach rejected-status page

        We block sessions for:
          SUSPENDED         — admin-suspended; must not authenticate
          DEACTIVATED       — user-requested deactivation; must not authenticate
          DELETION_PENDING  — permanent deletion is deferred to M11; users cannot
                              reach this status through the UI until deletion is
                              re-enabled with an approved policy.
        """
        return self.account_status in (
            AccountStatus.PENDING_PROFILE,
            AccountStatus.PENDING_APPROVAL,
            AccountStatus.ACTIVE,
            AccountStatus.REJECTED,
        )

    @property
    def is_authenticated(self) -> bool:  # type: ignore[override]
        return True

    @property
    def is_anonymous(self) -> bool:  # type: ignore[override]
        return False

    # ── helpers ──────────────────────────────────────────────────────────────
    def has_active_role(self, role_name: str, unit_id: str) -> bool:
        """
        True when the user holds an ACTIVE role_appointments row for
        the given role name and unit_id that has not expired.
        Used by service-layer RBAC checks.
        """
        from .rbac import Role as _Role, RoleAppointment as _RA
        now = datetime.now(timezone.utc)
        return (
            _RA.query
            .join(_RA.role)
            .filter(
                _RA.user_id   == self.id,
                _RA.unit_id   == unit_id,
                _RA.status    == "ACTIVE",
                _RA.revoked_at.is_(None),
                db.or_(
                    _RA.effective_until.is_(None),
                    _RA.effective_until > now,
                ),
                _Role.name == role_name,
            )
            .first() is not None
        )

    def __repr__(self) -> str:
        return f"<User {self.email} [{self.account_status.value}]>"
