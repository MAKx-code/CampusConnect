"""
CampusConnect — app/cli.py

Flask CLI commands registered on the application.

cleanup
───────
Idempotent maintenance command for expired OTPs and stale registry claims.
Designed to be run by an external cron job or deployment scheduler.
Does NOT use APScheduler or any in-process background thread.

Usage:
    flask cleanup          — dry-run (shows counts, makes no changes)
    flask cleanup --apply  — apply the changes
    flask cleanup --apply --quiet  — apply silently (for cron)

Exit codes:
    0 — completed (whether or not anything was deleted)
    1 — error during execution
"""

from __future__ import annotations

import click
from flask import Flask
from flask.cli import with_appcontext


def register_commands(app: Flask) -> None:
    """Register all custom CLI commands on the Flask app."""
    app.cli.add_command(cleanup_command)


@click.command("cleanup")
@click.option("--apply",  is_flag=True, default=False, help="Apply changes (default: dry-run)")
@click.option("--quiet",  is_flag=True, default=False, help="Suppress output (for cron use)")
@with_appcontext
def cleanup_command(apply: bool, quiet: bool) -> None:
    """
    Clean up expired OTP records and stale registry claims.

    PATH 1 — Expired otp_records rows (crash after Phase B):
      Find otp_records WHERE expires_at < now AND used_at IS NULL.
      For each:
        - Load the matching registry row by (purpose, registry_uuid).
        - If otp_records.claim_token == registry.claim_token → release claim.
        - If tokens differ → registry has a newer active claim → only delete otp row.
        - Delete the expired otp_records row.

    PATH 2 — Orphaned registry claims with no otp_records row:
      Find student_registry + faculty_registry WHERE claim_in_progress=True
      AND claim_expires_at < now AND linked_user_id IS NULL.
      Reset claim columns.  No otp_records check needed.

    PATH 3 — Expired deletion requests:
      DEFERRED to M11.  Permanent account deletion requires policy approval.
      This path counts pending expired deletion requests for reporting but
      does NOT execute anonymisation regardless of whether --apply is passed.

    Idempotent: running twice produces the same outcome.
    """
    from datetime import datetime, timezone
    from .extensions import db
    from .models.otp import OTPRecord, OTPPurpose
    from .models.registry import StudentRegistry, FacultyRegistry
    from .models.account_deletion import AccountDeletionRequest, DeletionRequestStatus

    now = datetime.now(timezone.utc)

    # ── PATH 1: Expired OTP rows ──────────────────────────────────────────
    expired_otps = (
        OTPRecord.query
        .filter(
            OTPRecord.expires_at < now,
            OTPRecord.used_at.is_(None),
        )
        .all()
    )

    path1_otp_deleted   = 0
    path1_claim_released = 0

    for otp in expired_otps:
        reg = None
        if otp.purpose == OTPPurpose.REGISTRATION:
            reg = StudentRegistry.query.filter_by(id=otp.registry_uuid).first()
        elif otp.purpose == OTPPurpose.FACULTY_REGISTRATION:
            reg = FacultyRegistry.query.filter_by(id=otp.registry_uuid).first()

        if reg and reg.claim_token == otp.claim_token:
            if apply:
                reg.claim_in_progress = False
                reg.claim_token       = None
                reg.claim_expires_at  = None
            path1_claim_released += 1

        if apply:
            db.session.delete(otp)
        path1_otp_deleted += 1

    if apply:
        db.session.commit()

    # ── PATH 2: Orphaned student claims with no otp row ───────────────────
    orphan_students = (
        StudentRegistry.query
        .filter(
            StudentRegistry.claim_in_progress.is_(True),
            StudentRegistry.claim_expires_at < now,
            StudentRegistry.linked_user_id.is_(None),
        )
        .all()
    )
    path2_student = len(orphan_students)

    if apply:
        for reg in orphan_students:
            reg.claim_in_progress = False
            reg.claim_token       = None
            reg.claim_expires_at  = None
        db.session.commit()

    # ── PATH 2: Orphaned faculty claims ──────────────────────────────────
    orphan_faculty = (
        FacultyRegistry.query
        .filter(
            FacultyRegistry.claim_in_progress.is_(True),
            FacultyRegistry.claim_expires_at < now,
            FacultyRegistry.linked_user_id.is_(None),
        )
        .all()
    )
    path2_faculty = len(orphan_faculty)

    if apply:
        for reg in orphan_faculty:
            reg.claim_in_progress = False
            reg.claim_token       = None
            reg.claim_expires_at  = None
        db.session.commit()

    # ── PATH 3: Expired deletion requests (DEFERRED — count only) ─────────
    # Permanent deletion is deferred to M11 pending policy approval.
    # We count these for operational visibility but do NOT anonymise users.
    path3_pending = (
        AccountDeletionRequest.query
        .filter(
            AccountDeletionRequest.status == DeletionRequestStatus.PENDING,
            AccountDeletionRequest.cancel_before < now,
        )
        .count()
    )

    if not quiet:
        mode = "APPLIED" if apply else "DRY-RUN"
        click.echo(f"[cleanup {mode}]")
        click.echo(f"  PATH 1 — expired OTP rows deleted:            {path1_otp_deleted}")
        click.echo(f"  PATH 1 — registry claims released:            {path1_claim_released}")
        click.echo(f"  PATH 2 — orphaned student claims cleared:     {path2_student}")
        click.echo(f"  PATH 2 — orphaned faculty claims cleared:     {path2_faculty}")
        click.echo(f"  PATH 3 — expired deletion requests (DEFERRED, not executed): {path3_pending}")
        if not apply:
            click.echo("  (No changes made — pass --apply to apply)")
