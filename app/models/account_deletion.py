"""
CampusConnect — app/models/account_deletion.py

AccountDeletionRequest — tracks permanent account deletion requests.

Implementation status
─────────────────────
Permanent account deletion is DEFERRED to Milestone 11 pending institutional
data-retention policy approval.

The model and database table exist so that future migrations are not needed
when the feature is re-enabled.  No deletion is performed at any point in
the current codebase — the UI routes are no-op stubs that redirect to the
dashboard.

The `cancel_before`, `cancelled_at`, and `executed_at` columns are preserved
in the database schema for forward compatibility but are not interpreted by
any live business logic.  Properties `is_cancellable` and `is_ready_for_execution`
are retained as inert stubs so that any future M11 code can be added without
a model-layer schema change.

A user may only have one active (PENDING) deletion request at a time.
See campusconnect-plan.md §R11 for the full deferred-feature rationale.
"""

import enum
from datetime import datetime, timezone
from uuid import uuid4

from ..extensions import db


class DeletionRequestStatus(str, enum.Enum):
    PENDING   = "PENDING"    # created — no execution takes place until M11 policy approval
    CANCELLED = "CANCELLED"  # cancelled by user or admin
    EXECUTED  = "EXECUTED"   # reserved for future M11 implementation; never set currently


class AccountDeletionRequest(db.Model):
    __tablename__ = "account_deletion_requests"

    id           = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id      = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False, index=True)
    status       = db.Column(
        db.Enum(DeletionRequestStatus, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        default=DeletionRequestStatus.PENDING,
    )
    requested_at = db.Column(
        db.DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    # Preserved for schema forward-compatibility; not used for any live execution.
    cancel_before = db.Column(db.DateTime(timezone=True), nullable=False,
                              default=lambda: datetime.now(timezone.utc))
    cancelled_at  = db.Column(db.DateTime(timezone=True), nullable=True)
    executed_at   = db.Column(db.DateTime(timezone=True), nullable=True)
    # Who initiated: 'user' or 'admin'
    initiated_by  = db.Column(db.String(20), nullable=False, default="user")
    reason        = db.Column(db.Text, nullable=True)

    # relationships
    user = db.relationship("User", backref=db.backref("deletion_requests", lazy="dynamic"))

    @classmethod
    def create_for_user(
        cls,
        user_id: str,
        reason: str | None = None,
        initiated_by: str = "user",
    ) -> "AccountDeletionRequest":
        """
        Create a new deletion request row.
        Permanent deletion is deferred to M11; this record is informational only.
        """
        return cls(
            user_id      = user_id,
            status       = DeletionRequestStatus.PENDING,
            requested_at = datetime.now(timezone.utc),
            cancel_before = datetime.now(timezone.utc),   # placeholder — no real window
            initiated_by = initiated_by,
            reason       = reason,
        )

    @property
    def is_cancellable(self) -> bool:
        """Inert stub — permanent deletion is deferred to M11."""
        return False

    @property
    def is_ready_for_execution(self) -> bool:
        """Inert stub — permanent deletion is deferred to M11."""
        return False

    def __repr__(self) -> str:
        return (
            f"<AccountDeletionRequest user={self.user_id} "
            f"status={self.status}>"
        )
