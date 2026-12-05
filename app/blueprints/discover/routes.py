"""
CampusConnect — app/blueprints/discover/routes.py

Student and faculty discovery within an explicit InstitutionalUnit.

Routes:
  GET /discover/<unit_id>/students   — search students
  GET /discover/<unit_id>/faculty    — search faculty
"""

from __future__ import annotations

import re

from flask import abort, render_template, request
from flask_login import current_user

from . import discover_bp
from ...services.rbac_service import require_active_user
from ...services import discover_service

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


@discover_bp.route("/<unit_id>/students")
@require_active_user
def discover_students(unit_id: str):
    if not _UUID_RE.match(unit_id):
        abort(404)

    q          = request.args.get("q", "").strip() or None
    department = request.args.get("department", "").strip() or None
    skills_q   = request.args.get("skills", "").strip() or None
    interests_q = request.args.get("interests", "").strip() or None
    try:
        year = int(request.args.get("year", "")) if request.args.get("year") else None
    except ValueError:
        year = None

    try:
        page = max(1, int(request.args.get("page", 1)))
    except (ValueError, TypeError):
        page = 1

    cards, pagination = discover_service.discover_students(
        unit_id=unit_id,
        viewer_id=current_user.id,
        q=q,
        department=department,
        year=year,
        skills_q=skills_q,
        interests_q=interests_q,
        page=page,
    )

    return render_template(
        "discover/students.html",
        cards=cards,
        pagination=pagination,
        unit_id=unit_id,
        filters={"q": q, "department": department, "year": year,
                 "skills": skills_q, "interests": interests_q},
    )


@discover_bp.route("/<unit_id>/faculty")
@require_active_user
def discover_faculty(unit_id: str):
    if not _UUID_RE.match(unit_id):
        abort(404)

    q           = request.args.get("q", "").strip() or None
    department  = request.args.get("department", "").strip() or None
    expertise_q = request.args.get("expertise", "").strip() or None
    research_q  = request.args.get("research", "").strip() or None

    try:
        page = max(1, int(request.args.get("page", 1)))
    except (ValueError, TypeError):
        page = 1

    cards, pagination = discover_service.discover_faculty(
        unit_id=unit_id,
        viewer_id=current_user.id,
        q=q,
        department=department,
        expertise_q=expertise_q,
        research_q=research_q,
        page=page,
    )

    return render_template(
        "discover/faculty.html",
        cards=cards,
        pagination=pagination,
        unit_id=unit_id,
        filters={"q": q, "department": department,
                 "expertise": expertise_q, "research": research_q},
    )
