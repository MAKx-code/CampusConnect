"""
CampusConnect — app/models/rbac.py

Role, Permission, RolePermission, RoleAppointment, AppointmentPermissionGrant

CRITICAL: role_appointments is the SOLE source of truth for all RBAC decisions.
There is no user_roles table.  (Blocker B5)

Effective-role resolution
─────────────────────────
A user holds role R scoped to unit U when:

  role_appointments WHERE
    user_id        = ?
    AND role_id    = R
    AND unit_id    = U
    AND status     = 'ACTIVE'
    AND revoked_at IS NULL
    AND (effective_until IS NULL OR effective_until > now())

exists.  The same query is used by every RBAC check.

Core roles seeded at startup (see seed/seed_roles.py):
  PLATFORM_ADMIN, PRINCIPAL, HOD, FACULTY, STUDENT
"""

import enum
from datetime import datetime, timezone
from uuid import uuid4

from ..extensions import db


class AppointmentStatus(str, enum.Enum):
    ACTIVE   = "ACTIVE"
    REVOKED  = "REVOKED"
    EXPIRED  = "EXPIRED"
    PENDING  = "PENDING"   # used during invitation acceptance flow


class Role(db.Model):
    __tablename__ = "roles"

    id          = db.Column(db.String(36),  primary_key=True, default=lambda: str(uuid4()))
    name        = db.Column(db.String(60),  nullable=False, unique=True)
    description = db.Column(db.String(255), nullable=True)

    # relationships
    permissions  = db.relationship("Permission",   secondary="role_permissions", back_populates="roles", lazy="dynamic")
    appointments = db.relationship("RoleAppointment", back_populates="role", lazy="dynamic")

    def __repr__(self) -> str:
        return f"<Role {self.name}>"


class Permission(db.Model):
    __tablename__ = "permissions"

    id          = db.Column(db.String(36),  primary_key=True, default=lambda: str(uuid4()))
    code        = db.Column(db.String(80),  nullable=False, unique=True)
    description = db.Column(db.String(255), nullable=True)

    # relationships
    roles = db.relationship("Role", secondary="role_permissions", back_populates="permissions", lazy="dynamic")

    def __repr__(self) -> str:
        return f"<Permission {self.code}>"


# Association table for default role → permission grants
role_permissions = db.Table(
    "role_permissions",
    db.Column("role_id",       db.String(36), db.ForeignKey("roles.id"),       nullable=False, primary_key=True),
    db.Column("permission_id", db.String(36), db.ForeignKey("permissions.id"), nullable=False, primary_key=True),
)


class RoleAppointment(db.Model):
    """
    Single source of truth for all role assignments (Blocker B5).
    No user_roles table exists.
    """

    __tablename__ = "role_appointments"

    id                  = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id             = db.Column(db.String(36), db.ForeignKey("users.id"),               nullable=False, index=True)
    role_id             = db.Column(db.String(36), db.ForeignKey("roles.id"),               nullable=False, index=True)
    unit_id             = db.Column(db.String(36), db.ForeignKey("institutional_units.id"), nullable=True,  index=True)
    department_id       = db.Column(db.String(36), db.ForeignKey("departments.id"),         nullable=True)
    appointed_by        = db.Column(db.String(36), db.ForeignKey("users.id"),               nullable=True)
    effective_from      = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    effective_until     = db.Column(db.DateTime(timezone=True), nullable=True)
    revoked_at          = db.Column(db.DateTime(timezone=True), nullable=True)
    revoked_by          = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=True)
    status              = db.Column(
        db.Enum(AppointmentStatus, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        default=AppointmentStatus.ACTIVE,
    )
    verification_evidence = db.Column(db.Text, nullable=True)
    created_at          = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))

    # relationships
    user       = db.relationship("User",              back_populates="role_appointments", foreign_keys=[user_id])
    role       = db.relationship("Role",              back_populates="appointments")
    unit       = db.relationship("InstitutionalUnit", foreign_keys=[unit_id])
    department = db.relationship("Department",        foreign_keys=[department_id])
    appointer  = db.relationship("User",              foreign_keys=[appointed_by])
    revoker    = db.relationship("User",              foreign_keys=[revoked_by])
    permission_grants = db.relationship("AppointmentPermissionGrant", back_populates="appointment", lazy="dynamic")

    @property
    def is_active(self) -> bool:
        now = datetime.now(timezone.utc)
        eff_until = self.effective_until
        if eff_until is not None and eff_until.tzinfo is None:
            eff_until = eff_until.replace(tzinfo=timezone.utc)
        return (
            self.status == AppointmentStatus.ACTIVE
            and self.revoked_at is None
            and (eff_until is None or eff_until > now)
        )

    def __repr__(self) -> str:
        return f"<RoleAppointment user={self.user_id} role={self.role_id} unit={self.unit_id} [{self.status.value}]>"


class AppointmentPermissionGrant(db.Model):
    """
    Appointment-scoped delegated permission grants.  Used for HOD delegation
    by the Principal (Blocker B1 / Item 2).
    Only a hardcoded allowlist of HOD permissions may be delegated.
    """

    __tablename__ = "appointment_permission_grants"

    id             = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    appointment_id = db.Column(db.String(36), db.ForeignKey("role_appointments.id"), nullable=False, index=True)
    permission_id  = db.Column(db.String(36), db.ForeignKey("permissions.id"),       nullable=False)
    granted_by     = db.Column(db.String(36), db.ForeignKey("users.id"),             nullable=False)
    granted_at     = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    revoked_at     = db.Column(db.DateTime(timezone=True), nullable=True)
    revoked_by     = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=True)

    # relationships
    appointment = db.relationship("RoleAppointment", back_populates="permission_grants")
    permission  = db.relationship("Permission")
    grantor     = db.relationship("User", foreign_keys=[granted_by])
    revoker     = db.relationship("User", foreign_keys=[revoked_by])

    def __repr__(self) -> str:
        return f"<AppointmentPermissionGrant appt={self.appointment_id} perm={self.permission_id}>"
