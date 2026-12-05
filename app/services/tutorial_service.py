"""
CampusConnect — app/services/tutorial_service.py

Milestone 10: Onboarding & PWA

Business logic for the per-role onboarding wizard.

Public API
──────────
WIZARD_STEPS — dict mapping WizardRole → ordered list of step IDs

get_or_create_progress(user_id, role_name) → TutorialProgress
    Return (or create) the progress row for (user_id, role_name).
    Validates that role_name is a known WizardRole.
    Does NOT commit — caller must commit after any additional work.

mark_step_seen(progress, step_id) → None
    Record that the user has visited step_id.
    Validates step_id against the role's permitted steps.
    Raises TutorialError if step_id is not valid for the role.
    Does NOT commit.

complete_wizard(progress) → None
    Mark the wizard as complete (wizard_complete=True, completed_at=now).
    Idempotent — safe to call if already complete.
    Does NOT commit.

reset_wizard(progress) → None
    Reset wizard_complete=False, steps_seen="", completed_at=None.
    Does NOT commit.

get_active_wizard_roles(user_id) → list[WizardRole]
    Return the WizardRole values for which the user holds an active
    role_appointment.  Uses role_appointments as sole source of truth.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from ..extensions import db
from ..models.tutorial import TutorialProgress, WizardRole


class TutorialError(Exception):
    """Raised when a tutorial service operation fails."""


# ── Wizard step definitions ───────────────────────────────────────────────────
# Each step ID is a stable string identifier.  The front-end uses these to
# track which step panel to display.

WIZARD_STEPS: dict[WizardRole, list[str]] = {
    WizardRole.STUDENT: [
        "welcome",
        "complete_profile",
        "explore_feed",
        "find_connections",
        "discover_teams",
        "get_help",
    ],
    WizardRole.FACULTY: [
        "welcome",
        "complete_profile",
        "post_opportunity",
        "accept_mentorship",
        "explore_feed",
        "get_help",
    ],
    WizardRole.HOD: [
        "welcome",
        "view_registry",
        "approve_faculty",
        "publish_announcement",
        "get_help",
    ],
    WizardRole.PRINCIPAL: [
        "welcome",
        "view_registry",
        "appoint_hod",
        "approve_faculty",
        "export_data",
        "get_help",
    ],
    WizardRole.PLATFORM_ADMIN: [
        "welcome",
        "review_institutions",
        "manage_users",
        "review_support",
        "get_help",
    ],
}


# ── Service functions ─────────────────────────────────────────────────────────

def get_or_create_progress(user_id: str, role_name: str) -> TutorialProgress:
    """
    Return the existing TutorialProgress row for (user_id, role_name),
    or create a new one if it does not exist.

    Raises TutorialError if role_name is not a valid WizardRole.
    Does NOT commit — caller must commit.
    """
    try:
        wizard_role = WizardRole(role_name)
    except ValueError:
        raise TutorialError(f"'{role_name}' is not a valid wizard role.")

    progress = TutorialProgress.query.filter_by(
        user_id=user_id,
        role_name=wizard_role,
    ).first()

    if progress is None:
        progress = TutorialProgress(
            user_id         = user_id,
            role_name       = wizard_role,
            wizard_complete = False,
            steps_seen      = "",
        )
        db.session.add(progress)

    return progress


def mark_step_seen(progress: TutorialProgress, step_id: str) -> None:
    """
    Record that step_id has been visited.

    Validates step_id against the permitted steps for the role.
    Raises TutorialError for unknown step IDs.
    Idempotent — marking an already-seen step has no effect.
    Does NOT commit.
    """
    permitted = WIZARD_STEPS.get(progress.role_name, [])
    if step_id not in permitted:
        raise TutorialError(
            f"'{step_id}' is not a valid step for role '{progress.role_name.value}'."
        )

    seen = set(progress.steps_seen.split(",")) if progress.steps_seen else set()
    if "" in seen:
        seen.discard("")
    seen.add(step_id)
    progress.steps_seen = ",".join(sorted(seen))
    progress.updated_at = datetime.now(timezone.utc)


def complete_wizard(progress: TutorialProgress) -> None:
    """
    Mark the wizard as complete.  Idempotent.
    Does NOT commit.
    """
    if not progress.wizard_complete:
        progress.wizard_complete = True
        progress.completed_at   = datetime.now(timezone.utc)
    progress.updated_at = datetime.now(timezone.utc)


def reset_wizard(progress: TutorialProgress) -> None:
    """
    Reset the wizard to its initial state (steps_seen cleared, complete=False).
    Does NOT commit.
    """
    progress.wizard_complete = False
    progress.steps_seen      = ""
    progress.completed_at    = None
    progress.updated_at      = datetime.now(timezone.utc)


def get_active_wizard_roles(user_id: str) -> list[WizardRole]:
    """
    Return the WizardRole values for which the user holds at least one
    active role_appointment (status=ACTIVE, not revoked, effective_until valid).

    Uses role_appointments as sole source of truth (no user_roles table).
    """
    from ..models.rbac import Role, RoleAppointment, AppointmentStatus  # noqa: PLC0415
    from ..services.rbac_service import _normalise_dt  # noqa: PLC0415

    now = datetime.now(timezone.utc)
    wizard_role_names = {r.value for r in WizardRole}

    appts = (
        RoleAppointment.query
        .join(Role, RoleAppointment.role_id == Role.id)
        .filter(
            RoleAppointment.user_id    == user_id,
            RoleAppointment.status     == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            Role.name.in_(wizard_role_names),
        )
        .all()
    )

    found: set[WizardRole] = set()
    for appt in appts:
        eff_until = _normalise_dt(appt.effective_until)
        if eff_until is None or eff_until > now:
            role_obj = db.session.get(Role, appt.role_id)
            if role_obj and role_obj.name in wizard_role_names:
                found.add(WizardRole(role_obj.name))

    # Return in a stable order matching WizardRole declaration order
    return [r for r in WizardRole if r in found]
