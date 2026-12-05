"""
CampusConnect — app/models/audit.py

AuditLog model.

Plan §5 Operational Tables: audit_logs.
Sensitive administrative actions (institution activation, principal
appointment, delegation grants, etc.) must produce an audit record.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from ..extensions import db


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class AuditLog(db.Model):
    """
    Immutable platform-wide audit log.

    actor_id: the user who performed the action (NULL = system/anonymous).
    action:   machine-readable action code, e.g. "INSTITUTION_ACTIVATED".
    target_type / target_id: the affected entity (e.g. "Institution", "<uuid>").
    metadata_json: optional JSON string for additional structured context.
    """

    __tablename__ = "audit_logs"

    id: str = db.Column(db.String(36), primary_key=True, default=_uuid)

    actor_id:    str | None = db.Column(db.String(36), nullable=True)  # future User.id FK
    action:      str = db.Column(db.String(100), nullable=False)
    target_type: str | None = db.Column(db.String(100), nullable=True)
    target_id:   str | None = db.Column(db.String(36),  nullable=True)
    metadata_json: str | None = db.Column(db.Text, nullable=True)  # JSON string

    ip_address: str | None = db.Column(db.String(45), nullable=True)  # IPv4/IPv6

    created_at: datetime = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_now
    )

    __table_args__ = (
        db.Index("ix_audit_logs_actor_id",    "actor_id"),
        db.Index("ix_audit_logs_action",      "action"),
        db.Index("ix_audit_logs_target",      "target_type", "target_id"),
        db.Index("ix_audit_logs_created_at",  "created_at"),
    )

    def __repr__(self) -> str:
        return f"<AuditLog {self.action!r} by {self.actor_id}>"
