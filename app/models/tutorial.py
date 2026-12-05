"""
CampusConnect — app/models/tutorial.py

Milestone 10: Onboarding & PWA

TutorialProgress tracks the per-user, per-role onboarding wizard state.
Progress is independent for each (user_id, role_name) pair — a user who
holds both FACULTY and HOD roles has two independent wizard states.

The model intentionally stores only the wizard_complete flag and a list
of step IDs that the user has already seen.  It does NOT store contextual
tip dismissal state (that lives in localStorage client-side).
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone
from uuid import uuid4

from ..extensions import db


class WizardRole(str, enum.Enum):
    """
    Roles that have a defined onboarding wizard.
    Maps 1-to-1 with the role names in role_appointments.
    """
    STUDENT        = "STUDENT"
    FACULTY        = "FACULTY"
    HOD            = "HOD"
    PRINCIPAL      = "PRINCIPAL"
    PLATFORM_ADMIN = "PLATFORM_ADMIN"


class TutorialProgress(db.Model):
    """
    Per-user, per-role onboarding wizard state.

    One row per (user_id, role_name) pair.  Created on first wizard access.

    Columns
    ───────
    id              UUID PK
    user_id         FK → users.id  (cascade delete)
    role_name       The WizardRole enum value (matches role_appointments.role.name)
    wizard_complete Boolean — True only after the user finishes or explicitly skips
    steps_seen      Comma-separated list of step IDs already visited; empty string = none
    completed_at    Timestamp set when wizard_complete is first set to True
    created_at      Row creation timestamp
    updated_at      Updated on every state change
    """

    __tablename__ = "tutorial_progress"

    id              = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id         = db.Column(
        db.String(36),
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role_name       = db.Column(
        db.Enum(WizardRole, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
    )
    wizard_complete = db.Column(db.Boolean, nullable=False, default=False)
    steps_seen      = db.Column(db.Text, nullable=False, default="")
    completed_at    = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at      = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at      = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        db.UniqueConstraint("user_id", "role_name", name="uq_tutorial_progress_user_role"),
    )

    def __repr__(self) -> str:
        return f"<TutorialProgress user={self.user_id} role={self.role_name} complete={self.wizard_complete}>"
