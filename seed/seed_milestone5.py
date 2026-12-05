"""
CampusConnect — seed/seed_milestone5.py

Fictional seed profiles for M5 development and testing.
These records represent entirely fictional people and are NOT
verified Brindavan College of Engineering data.

Run:  python seed/seed_milestone5.py
"""

import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("SECRET_KEY", "dev-seed-key-m5")
os.environ.setdefault("OTP_PEPPER", "dev-seed-pepper-m5")

from app import create_app
from app.extensions import db
from app.models.user import User, AccountStatus
from app.models.registry import StudentRegistry, FacultyRegistry
from app.models.rbac import Role, RoleAppointment, AppointmentStatus
from app.models.institution import InstitutionalUnit
from app.models.profile import StudentProfile, FacultyProfile

app = create_app("development")

FICTIONAL_NOTE = "FICTIONAL_SEED_DATA — not a real person"


def seed():
    with app.app_context():
        unit = InstitutionalUnit.query.first()
        if unit is None:
            print("No InstitutionalUnit found. Run seed_milestone2.py first.")
            return

        unit_id = unit.id

        # ── Student profiles ─────────────────────────────────────────────────
        student_role = Role.query.filter_by(name="STUDENT").first()
        student_regs = (
            StudentRegistry.query
            .filter_by(unit_id=unit_id)
            .filter(StudentRegistry.linked_user_id.isnot(None))
            .limit(10)
            .all()
        )

        seeded = 0
        for reg in student_regs:
            user = db.session.get(User, reg.linked_user_id)
            if user is None or user.account_status != AccountStatus.ACTIVE:
                continue
            if StudentProfile.query.filter_by(user_id=user.id).first():
                continue

            profile = StudentProfile(
                user_id      = user.id,
                unit_id      = unit_id,
                display_name = reg.name,
                bio          = f"Fictional student seed profile. {FICTIONAL_NOTE}.",
                skills       = "Python, Java, Data Structures",
                interests    = "Hackathons, Open Source",
                profile_complete = True,
            )
            db.session.add(profile)
            seeded += 1

        db.session.commit()
        print(f"Seeded {seeded} student profiles.")

        # ── Faculty profiles ──────────────────────────────────────────────────
        faculty_role = Role.query.filter_by(name="FACULTY").first()
        faculty_regs = (
            FacultyRegistry.query
            .filter_by(unit_id=unit_id)
            .filter(FacultyRegistry.linked_user_id.isnot(None))
            .limit(5)
            .all()
        )

        seeded_f = 0
        for reg in faculty_regs:
            user = db.session.get(User, reg.linked_user_id)
            if user is None or user.account_status != AccountStatus.ACTIVE:
                continue
            if FacultyProfile.query.filter_by(user_id=user.id, unit_id=unit_id).first():
                continue

            profile = FacultyProfile(
                user_id              = user.id,
                unit_id              = unit_id,
                department_id        = reg.department_id,
                verified_designation = reg.designation,
                display_name         = reg.name,
                professional_bio     = f"Fictional faculty seed profile. {FICTIONAL_NOTE}.",
                expertise            = "Machine Learning, Computer Networks",
                research_interests   = "AI, Edge Computing",
                profile_complete     = True,
            )
            db.session.add(profile)
            seeded_f += 1

        db.session.commit()
        print(f"Seeded {seeded_f} faculty profiles.")


if __name__ == "__main__":
    seed()
