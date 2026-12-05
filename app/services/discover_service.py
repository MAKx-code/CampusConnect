"""
CampusConnect — app/services/discover_service.py

Discovery queries for students and faculty within an Institution.

Architecture change (Stage 1):
  The social community boundary is now the Institution, not the
  InstitutionalUnit.  All verified members of any unit within the same
  institution can discover each other.  Administrative restrictions (HOD
  department scope, etc.) are preserved separately.

Privacy enforcement
───────────────────
Visibility-controlled fields are filtered AT THE QUERY LEVEL, not just
post-retrieval.  A profile with visibility_skills=PRIVATE is excluded from
skills keyword results entirely — it cannot be discovered through that field.

Query semantics
───────────────
• q         — searches display_name only (always visible, no visibility gate)
• skills    — matched only when visibility_skills == UNIT_ONLY
• interests — matched only when visibility_interests == UNIT_ONLY
• expertise — matched only when visibility_expertise == UNIT_ONLY (faculty)
• research  — matched only when visibility_research  == UNIT_ONLY (faculty)
• department, year — structural fields, no visibility gate

Post-query, build_card_view() strips private fields from result cards.
Both layers (in-query + post-query) are required and serve different purposes.
"""

from __future__ import annotations

from typing import Optional

from flask import abort
from flask_login import current_user

from ..extensions import db
from ..models.profile import StudentProfile, FacultyProfile, ProfileVisibility
from ..models.registry import StudentRegistry, FacultyRegistry
from ..models.user import User, AccountStatus
from .rbac_service import (
    get_active_appointment_any_role,
    get_institution_id_for_user,
    get_institution_id_for_unit,
    get_unit_ids_for_institution,
)
from .profile_service import build_card_view

PER_PAGE = 20


# ── Institution-access guard ───────────────────────────────────────────────────

def assert_viewer_in_unit(viewer_id: str, unit_id: str) -> None:
    """Abort 403 if the viewer holds no active appointment in unit_id.
    Kept for backward compatibility with existing tests and routes that
    pass a unit_id.  Institution-level access is enforced by the caller
    passing any unit_id belonging to their institution."""
    if get_active_appointment_any_role(viewer_id, unit_id) is None:
        abort(403)


def assert_viewer_in_institution_of_unit(viewer_id: str, unit_id: str) -> str:
    """
    Abort 403 if the viewer does not belong to the same institution as unit_id.
    Returns the institution_id for further use.
    """
    # Viewer must have SOME active unit appointment first
    if get_active_appointment_any_role(viewer_id, unit_id) is None:
        # Fallback: check if viewer is in the same institution as the unit
        unit_institution = get_institution_id_for_unit(unit_id)
        viewer_institution = get_institution_id_for_user(viewer_id)
        if (unit_institution is None or viewer_institution is None
                or unit_institution != viewer_institution):
            abort(403)
        return unit_institution
    return get_institution_id_for_unit(unit_id) or ""


# ── Student discovery ─────────────────────────────────────────────────────────

def discover_students(
    unit_id:    str,
    viewer_id:  str,
    q:          Optional[str] = None,
    department: Optional[str] = None,
    year:       Optional[int] = None,
    skills_q:   Optional[str] = None,
    interests_q: Optional[str] = None,
    page:       int = 1,
):
    """
    Return (cards, pagination_object) for student discovery.

    Institution-level scope: discovers students from all units within the
    viewer's institution, not just the requested unit.

    Privacy:
      - skills_q applied only when visibility_skills == UNIT_ONLY
      - interests_q applied only when visibility_interests == UNIT_ONLY
      - q searches display_name only (no visibility restriction)
    """
    # Must have an active appointment somewhere in this institution
    institution_id = assert_viewer_in_institution_of_unit(viewer_id, unit_id)
    page = max(1, page)

    # Get all unit_ids in the institution
    if institution_id:
        unit_ids = get_unit_ids_for_institution(institution_id)
    else:
        # Fallback: unit-scoped (for backwards compatibility in tests with no institution)
        unit_ids = [unit_id]
    if not unit_ids:
        unit_ids = [unit_id]

    query = (
        StudentProfile.query
        .filter(
            StudentProfile.unit_id.in_(unit_ids),
            StudentProfile.profile_complete == True,  # noqa: E712
        )
        .join(User, StudentProfile.user_id == User.id)
        .filter(User.account_status == AccountStatus.ACTIVE)
    )

    # --- q: display_name only; no visibility gate ---
    if q and q.strip():
        query = query.filter(StudentProfile.display_name.ilike(f"%{q.strip()}%"))

    # --- skills: visibility-gated ---
    if skills_q and skills_q.strip():
        query = query.filter(
            StudentProfile.visibility_skills == ProfileVisibility.UNIT_ONLY,
            StudentProfile.skills.ilike(f"%{skills_q.strip()}%"),
        )

    # --- interests: visibility-gated ---
    if interests_q and interests_q.strip():
        query = query.filter(
            StudentProfile.visibility_interests == ProfileVisibility.UNIT_ONLY,
            StudentProfile.interests.ilike(f"%{interests_q.strip()}%"),
        )

    # --- department: structural, no visibility gate ---
    if department and department.strip():
        query = (
            query
            .join(StudentRegistry, StudentRegistry.linked_user_id == StudentProfile.user_id)
            .filter(
                StudentRegistry.unit_id.in_(unit_ids),
                StudentRegistry.department_id == department.strip(),
            )
        )

    # --- admission year: structural ---
    if year is not None:
        if not _has_registry_join(query):
            query = (
                query
                .join(StudentRegistry, StudentRegistry.linked_user_id == StudentProfile.user_id)
                .filter(StudentRegistry.unit_id.in_(unit_ids))
            )
        query = query.filter(StudentRegistry.admission_year == year)

    query = query.order_by(StudentProfile.display_name)
    pagination = query.paginate(page=page, per_page=PER_PAGE, error_out=False)

    cards = [build_card_view(p, viewer_id) for p in pagination.items]
    return cards, pagination


# ── Faculty discovery ─────────────────────────────────────────────────────────

def discover_faculty(
    unit_id:    str,
    viewer_id:  str,
    q:          Optional[str] = None,
    department: Optional[str] = None,
    expertise_q: Optional[str] = None,
    research_q:  Optional[str] = None,
    page:       int = 1,
):
    """
    Return (cards, pagination_object) for faculty discovery.

    Institution-level scope: discovers faculty from all units within the
    viewer's institution.

    Privacy:
      - expertise_q applied only when visibility_expertise == UNIT_ONLY
      - research_q  applied only when visibility_research  == UNIT_ONLY
      - q searches display_name only
    """
    institution_id = assert_viewer_in_institution_of_unit(viewer_id, unit_id)
    page = max(1, page)

    if institution_id:
        unit_ids = get_unit_ids_for_institution(institution_id)
    else:
        unit_ids = [unit_id]
    if not unit_ids:
        unit_ids = [unit_id]

    query = (
        FacultyProfile.query
        .filter(
            FacultyProfile.unit_id.in_(unit_ids),
            FacultyProfile.profile_complete == True,  # noqa: E712
        )
        .join(User, FacultyProfile.user_id == User.id)
        .filter(User.account_status == AccountStatus.ACTIVE)
    )

    # --- q: display_name only ---
    if q and q.strip():
        query = query.filter(FacultyProfile.display_name.ilike(f"%{q.strip()}%"))

    # --- expertise: visibility-gated ---
    if expertise_q and expertise_q.strip():
        query = query.filter(
            FacultyProfile.visibility_expertise == ProfileVisibility.UNIT_ONLY,
            FacultyProfile.expertise.ilike(f"%{expertise_q.strip()}%"),
        )

    # --- research_interests: visibility-gated ---
    if research_q and research_q.strip():
        query = query.filter(
            FacultyProfile.visibility_research == ProfileVisibility.UNIT_ONLY,
            FacultyProfile.research_interests.ilike(f"%{research_q.strip()}%"),
        )

    # --- department: structural ---
    if department and department.strip():
        query = query.filter(FacultyProfile.department_id == department.strip())

    query = query.order_by(FacultyProfile.display_name)
    pagination = query.paginate(page=page, per_page=PER_PAGE, error_out=False)

    cards = [build_card_view(p, viewer_id) for p in pagination.items]
    return cards, pagination


# ── Internal helpers ──────────────────────────────────────────────────────────

def _has_registry_join(query) -> bool:
    """
    Crude check: detect whether a StudentRegistry join is already present.
    We track this via the query's froms list.
    """
    from sqlalchemy import inspect as _inspect  # noqa: PLC0415
    try:
        for entity in query.column_descriptions:
            pass
        # If a join to student_registry is already there, avoid double-join.
        # For SQLAlchemy ORM queries this check is safe because the join adds
        # the table to the FROM clause; querying .statement.froms is reliable.
        froms = [str(f) for f in query.statement.froms]
        return any("student_registry" in f.lower() for f in froms)
    except Exception:  # noqa: BLE001
        return False
