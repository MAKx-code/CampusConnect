"""
CampusConnect — app/services/moderation_service.py

Milestone 8: Content moderation business logic.

Moderation roles:
  - Principal and HOD may review and action reports in their unit.
  - PLATFORM_ADMIN may review platform-wide.
  - Ordinary faculty and students may submit reports; they cannot action them.

Audit: every moderation action is recorded in the audit_logs table.
Content integrity: REMOVE_CONTENT clears the body but retains the row for audit.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from ..extensions import db
from ..models.activity import (
    Report, ModerationAction, ReportStatus, ModerationActionType,
    Post, Comment, ModerationStatus,
    ReportTargetType,
)


# ── Errors ────────────────────────────────────────────────────────────────────

class ModerationError(Exception):
    """Raised for invalid moderation operations."""


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _assert_in_unit(user_id: str, unit_id: str) -> None:
    from ..services.rbac_service import get_active_appointment_any_role  # noqa: PLC0415
    if get_active_appointment_any_role(user_id, unit_id) is None:
        raise ModerationError("You do not have an active campus membership in this unit.")


def _assert_can_moderate(user_id: str, unit_id: str) -> None:
    """Raise ModerationError if user cannot moderate content in this unit."""
    from ..services.rbac_service import (  # noqa: PLC0415
        get_active_appointment, user_is_platform_admin,
    )
    if user_is_platform_admin(user_id):
        return
    is_principal = get_active_appointment(user_id, "PRINCIPAL", unit_id) is not None
    is_hod = get_active_appointment(user_id, "HOD", unit_id) is not None
    if not (is_principal or is_hod):
        raise ModerationError(
            "Only a Principal, HOD, or Platform Administrator can moderate content."
        )


# ── Report submission ─────────────────────────────────────────────────────────

VALID_REASONS = frozenset({
    "HARASSMENT",
    "SPAM",
    "MISINFORMATION",
    "INAPPROPRIATE_CONTENT",
    "HATE_SPEECH",
    "IMPERSONATION",
    "OTHER",
})


def submit_report(
    reporter_id: str,
    unit_id: str,
    target_type: ReportTargetType,
    target_id: str,
    reason: str,
    details: Optional[str] = None,
) -> Report:
    """
    Submit a content or user report.

    Reporter must be an active campus member.
    Target must exist within the unit (checked for POST and COMMENT).
    Duplicate reports (same reporter, same target) are allowed
    (they create new rows; moderators can see multiple reports).
    """
    _assert_in_unit(reporter_id, unit_id)

    reason = reason.upper().strip()
    if reason not in VALID_REASONS:
        reason = "OTHER"

    # Validate target exists in unit for content types
    if target_type == ReportTargetType.POST:
        target = db.session.get(Post, target_id)
        if target is None or target.unit_id != unit_id:
            raise ModerationError("Post not found in this campus unit.")
    elif target_type == ReportTargetType.COMMENT:
        target = db.session.get(Comment, target_id)
        if target is None:
            raise ModerationError("Comment not found.")
        post = db.session.get(Post, target.post_id)
        if post is None or post.unit_id != unit_id:
            raise ModerationError("Comment's post is not in this campus unit.")

    report = Report(
        unit_id=unit_id,
        reporter_id=reporter_id,
        target_type=target_type,
        target_id=target_id,
        reason=reason,
        details=details.strip()[:1000] if details else None,
    )
    db.session.add(report)
    db.session.commit()
    return report


# ── Moderation queue ──────────────────────────────────────────────────────────

def get_pending_reports(moderator_id: str, unit_id: str) -> List[Report]:
    """Return all PENDING reports for the unit. Moderator access required."""
    _assert_can_moderate(moderator_id, unit_id)
    return (
        Report.query
        .filter_by(unit_id=unit_id, status=ReportStatus.PENDING)
        .order_by(Report.created_at.asc())
        .all()
    )


def get_all_reports(moderator_id: str, unit_id: str, page: int = 1, per_page: int = 30):
    """Return all reports (paginated). Moderator access required."""
    _assert_can_moderate(moderator_id, unit_id)
    return (
        Report.query
        .filter_by(unit_id=unit_id)
        .order_by(Report.created_at.desc())
        .paginate(page=page, per_page=per_page, error_out=False)
    )


def get_report(moderator_id: str, report_id: str, unit_id: str) -> Report:
    """Get a single report. Moderator access required."""
    _assert_can_moderate(moderator_id, unit_id)
    report = db.session.get(Report, report_id)
    if report is None or report.unit_id != unit_id:
        raise ModerationError("Report not found.")
    return report


# ── Moderation actions ────────────────────────────────────────────────────────

def take_action(
    moderator_id: str,
    report_id: str,
    unit_id: str,
    action_type: ModerationActionType,
    notes: Optional[str] = None,
) -> ModerationAction:
    """
    Take a moderation action on a report.

    Action effects:
      HIDE_CONTENT:   Set post/comment moderation_status = HIDDEN.
      REMOVE_CONTENT: Set post/comment moderation_status = REMOVED; body = '[removed]'.
      WARN_USER:      No content change; audit log records the warning.
      DISMISS_REPORT: Mark report as DISMISSED; no content change.

    Report status is updated to ACTIONED (or DISMISSED for DISMISS_REPORT).
    Audit log entry is created.
    """
    _assert_can_moderate(moderator_id, unit_id)

    report = db.session.get(Report, report_id)
    if report is None or report.unit_id != unit_id:
        raise ModerationError("Report not found.")
    if report.status != ReportStatus.PENDING:
        raise ModerationError(f"Report has already been reviewed (status: {report.status.value}).")

    # Apply content change
    if action_type in (ModerationActionType.HIDE_CONTENT, ModerationActionType.REMOVE_CONTENT):
        _apply_content_action(report, action_type)

    # Create action record
    action = ModerationAction(
        report_id=report_id,
        moderator_id=moderator_id,
        action_type=action_type,
        notes=notes.strip()[:1000] if notes else None,
    )
    db.session.add(action)

    # Update report status
    if action_type == ModerationActionType.DISMISS_REPORT:
        report.status = ReportStatus.DISMISSED
    else:
        report.status = ReportStatus.ACTIONED

    # Audit log
    from ..services.audit_service import record as audit_record  # noqa: PLC0415
    audit_record(
        action=f"MODERATION_{action_type.value}",
        target_type=report.target_type.value,
        target_id=report.target_id,
        actor_id=moderator_id,
        metadata={
            "report_id": report_id,
            "action_type": action_type.value,
            "unit_id": unit_id,
        },
    )

    db.session.commit()
    return action


def _apply_content_action(report: Report, action_type: ModerationActionType) -> None:
    """Apply HIDE or REMOVE to the reported content."""
    if report.target_type == ReportTargetType.POST:
        post = db.session.get(Post, report.target_id)
        if post:
            if action_type == ModerationActionType.HIDE_CONTENT:
                post.moderation_status = ModerationStatus.HIDDEN
            elif action_type == ModerationActionType.REMOVE_CONTENT:
                post.moderation_status = ModerationStatus.REMOVED
                post.body = "[removed]"

    elif report.target_type == ReportTargetType.COMMENT:
        comment = db.session.get(Comment, report.target_id)
        if comment:
            if action_type == ModerationActionType.HIDE_CONTENT:
                comment.moderation_status = ModerationStatus.HIDDEN
            elif action_type == ModerationActionType.REMOVE_CONTENT:
                comment.moderation_status = ModerationStatus.REMOVED
                comment.body = "[removed]"
