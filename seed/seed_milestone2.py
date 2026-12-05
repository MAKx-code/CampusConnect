"""
CampusConnect — seed/seed_milestone2.py

Development seed data for Milestone 2 — Institutional Architecture.

============================================================
IMPORTANT: ALL DATA IN THIS FILE IS FICTIONAL AND FOR
DEVELOPMENT/TESTING PURPOSES ONLY.

This data does NOT represent real institutions, real people,
or any verified institutional information.
Do NOT use this script in a production environment.
Do NOT represent this data as actual institutional records.
============================================================

Run from the project root:
    python seed/seed_milestone2.py

Requires the application to be configured (env vars set).
Safe to re-run — skips records that already exist by name.
"""

from __future__ import annotations

import os
import sys

# Ensure project root is on sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("SECRET_KEY", "dev-seed-secret-key")
os.environ.setdefault("OTP_PEPPER", "dev-seed-otp-pepper")
os.environ.setdefault("FLASK_ENV", "development")

from app import create_app
from app.extensions import db
from app.models.institution import Institution, InstitutionalUnit, Department, InstitutionType, InstitutionStatus
from app.models.college_request import CollegeRequest, CollegeRequestStatus
from app.models.audit import AuditLog

app = create_app("development")

# ---------------------------------------------------------------------------
# Seed definitions
# ---------------------------------------------------------------------------

FICTIONAL_INSTITUTIONS = [
    {
        "name": "[FICTIONAL] Brindavan College of Engineering",
        "type": InstitutionType.INDEPENDENT_COLLEGE,
        "official_website": "https://example-bce.fictional.invalid",
        "official_contact_email": "principal@example-bce.fictional.invalid",
        "city": "Bengaluru",
        "state": "Karnataka",
        "country": "India",
        "admin_notes": "[FICTIONAL DEV SEED] Not a real institution. For development and testing only.",
        "unit_name": "[FICTIONAL] Brindavan College of Engineering",
        "academic_calendar_start_month": 8,  # August — typical VTU pattern
        "departments": [
            {"name": "Computer Science and Engineering", "code": "CSE"},
            {"name": "Electronics and Communication Engineering", "code": "ECE"},
            {"name": "Mechanical Engineering", "code": "ME"},
            {"name": "Civil Engineering", "code": "CIVIL"},
            {"name": "Information Science and Engineering", "code": "ISE"},
            {"name": "Electrical and Electronics Engineering", "code": "EEE"},
            {"name": "Master of Business Administration", "code": "MBA"},
        ],
    },
    {
        "name": "[FICTIONAL] Testville University",
        "type": InstitutionType.UNIVERSITY,
        "official_website": "https://example-tu.fictional.invalid",
        "official_contact_email": "admin@example-tu.fictional.invalid",
        "city": "Testville",
        "state": "Karnataka",
        "country": "India",
        "admin_notes": "[FICTIONAL DEV SEED] Not a real institution.",
        "unit_name": "[FICTIONAL] Testville University — Main Campus",
        "academic_calendar_start_month": 6,
        "departments": [
            {"name": "Computer Science", "code": "CS"},
            {"name": "Mathematics", "code": "MATH"},
        ],
    },
]

FICTIONAL_REQUESTS = [
    {
        "institution_name": "[FICTIONAL] Sample Arts and Science College",
        "requester_name": "Fictional Test User A",
        "requester_email": "testuser-a@fictional.invalid",
        "requester_designation": "Student",
        "city": "Mysuru",
        "state": "Karnataka",
        "reason": "[FICTIONAL] Development seed: testing the college request workflow.",
        "status": CollegeRequestStatus.SUBMITTED,
    },
    {
        "institution_name": "[FICTIONAL] Dev Test Polytechnic",
        "requester_name": "Fictional Test User B",
        "requester_email": "testuser-b@fictional.invalid",
        "requester_designation": "Faculty",
        "city": "Hubballi",
        "state": "Karnataka",
        "reason": "[FICTIONAL] Development seed: testing UNDER_VERIFICATION status.",
        "status": CollegeRequestStatus.UNDER_VERIFICATION,
    },
]

SEEDER_ID = "seed-script"


def seed_institutions() -> None:
    print("Seeding fictional institutions …")
    for spec in FICTIONAL_INSTITUTIONS:
        existing = Institution.query.filter_by(name=spec["name"]).first()
        if existing:
            print(f"  SKIP (exists): {spec['name']}")
            continue

        inst = Institution(
            name=spec["name"],
            type=spec["type"],
            official_website=spec.get("official_website"),
            official_contact_email=spec.get("official_contact_email"),
            city=spec.get("city"),
            state=spec.get("state"),
            country=spec.get("country", "India"),
            status=InstitutionStatus.ACTIVE,
            verified=True,
            admin_notes=spec.get("admin_notes"),
        )
        db.session.add(inst)
        db.session.flush()

        unit = InstitutionalUnit(
            institution_id=inst.id,
            name=spec["unit_name"],
            academic_calendar_start_month=spec.get("academic_calendar_start_month", 6),
            active=True,
        )
        db.session.add(unit)
        db.session.flush()

        for dept_spec in spec.get("departments", []):
            dept = Department(
                unit_id=unit.id,
                name=dept_spec["name"],
                code=dept_spec.get("code"),
            )
            db.session.add(dept)

        log = AuditLog(
            actor_id=SEEDER_ID,
            action="INSTITUTION_SEEDED",
            target_type="Institution",
            target_id=inst.id,
        )
        db.session.add(log)
        print(f"  CREATED: {spec['name']}")

    db.session.commit()
    print("  Done.\n")


def seed_college_requests() -> None:
    print("Seeding fictional college requests …")
    for spec in FICTIONAL_REQUESTS:
        existing = CollegeRequest.query.filter_by(
            institution_name=spec["institution_name"]
        ).first()
        if existing:
            print(f"  SKIP (exists): {spec['institution_name']}")
            continue

        req = CollegeRequest(
            institution_name=spec["institution_name"],
            requester_name=spec["requester_name"],
            requester_email=spec["requester_email"],
            requester_designation=spec.get("requester_designation"),
            city=spec.get("city"),
            state=spec.get("state"),
            reason=spec.get("reason"),
            status=spec.get("status", CollegeRequestStatus.SUBMITTED),
        )
        db.session.add(req)
        print(f"  CREATED: {spec['institution_name']}")

    db.session.commit()
    print("  Done.\n")


def main() -> None:
    print("=" * 60)
    print("CampusConnect — Milestone 2 Development Seed")
    print("ALL DATA IS FICTIONAL — FOR DEVELOPMENT ONLY")
    print("=" * 60)
    print()
    with app.app_context():
        seed_institutions()
        seed_college_requests()
    print("Seed complete.")


if __name__ == "__main__":
    main()
