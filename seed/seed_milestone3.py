"""
CampusConnect — seed/seed_milestone3.py

Seeds:
  1. Core roles (PLATFORM_ADMIN, PRINCIPAL, HOD, FACULTY, STUDENT)
  2. ~50 fictional student registry records across multiple branches
  3. ~10 fictional faculty registry records

Run from the project root:
    python seed/seed_milestone3.py

IMPORTANT: All data is entirely fictional.  It does not represent any real
student or faculty member at Brindavan College of Engineering or elsewhere.
"""

import os
import sys

# Allow running from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("SECRET_KEY",  "seed-script-secret-key")
os.environ.setdefault("OTP_PEPPER",  "seed-script-otp-pepper")

from app import create_app
from app.extensions import db
from app.models.rbac import Role
from app.models.institution import Institution, InstitutionalUnit, Department, InstitutionStatus
from app.models.registry import StudentRegistry, FacultyRegistry, EnrolmentStatus, EmploymentStatus, RecordSource


app = create_app("development")


def _get_or_create_role(name: str, description: str) -> Role:
    r = Role.query.filter_by(name=name).first()
    if not r:
        r = Role(name=name, description=description)
        db.session.add(r)
        db.session.flush()
    return r


def seed_roles() -> None:
    roles = [
        ("PLATFORM_ADMIN", "Platform-wide administrator"),
        ("PRINCIPAL",      "College Principal — institution-scoped authority"),
        ("HOD",            "Head of Department — department-scoped authority"),
        ("FACULTY",        "Verified faculty member"),
        ("STUDENT",        "Verified student"),
    ]
    for name, desc in roles:
        _get_or_create_role(name, desc)
    db.session.commit()
    print(f"  Roles seeded: {[r[0] for r in roles]}")


def seed_student_registry(unit: InstitutionalUnit, depts: dict[str, Department]) -> None:
    """Seed ~50 fictional student registry records for BCE."""

    # Fictional records — NOT real students
    students = [
        # CSE batch 2022
        ("1BG22CS001", "Aarav Sharma",        "aarav.sharma.22@bce.ac.in",         "CSE", "B.E.", 2022, 2026, 4),
        ("1BG22CS002", "Priya Menon",          "priya.menon.22@bce.ac.in",           "CSE", "B.E.", 2022, 2026, 4),
        ("1BG22CS003", "Rahul Desai",          "rahul.desai.22@bce.ac.in",           "CSE", "B.E.", 2022, 2026, 4),
        ("1BG22CS004", "Sneha Patil",          "sneha.patil.22@bce.ac.in",           "CSE", "B.E.", 2022, 2026, 4),
        ("1BG22CS005", "Arjun Nair",           "arjun.nair.22@bce.ac.in",            "CSE", "B.E.", 2022, 2026, 4),
        ("1BG22CS006", "Divya Krishnan",       "divya.krishnan.22@bce.ac.in",        "CSE", "B.E.", 2022, 2026, 4),
        ("1BG22CS007", "Vikram Reddy",         "vikram.reddy.22@bce.ac.in",          "CSE", "B.E.", 2022, 2026, 4),
        ("1BG22CS008", "Ananya Singh",         "ananya.singh.22@bce.ac.in",          "CSE", "B.E.", 2022, 2026, 4),
        # CSE batch 2023
        ("1BG23CS001", "Karthik Rao",          "karthik.rao.23@bce.ac.in",           "CSE", "B.E.", 2023, 2027, 4),
        ("1BG23CS002", "Lakshmi Iyer",         "lakshmi.iyer.23@bce.ac.in",          "CSE", "B.E.", 2023, 2027, 4),
        ("1BG23CS003", "Rohan Mehta",          "rohan.mehta.23@bce.ac.in",           "CSE", "B.E.", 2023, 2027, 4),
        ("1BG23CS004", "Pooja Verma",          "pooja.verma.23@bce.ac.in",           "CSE", "B.E.", 2023, 2027, 4),
        # ECE batch 2022
        ("1BG22EC001", "Siddharth Kumar",      "siddharth.kumar.22@bce.ac.in",       "ECE", "B.E.", 2022, 2026, 4),
        ("1BG22EC002", "Meena Pillai",         "meena.pillai.22@bce.ac.in",          "ECE", "B.E.", 2022, 2026, 4),
        ("1BG22EC003", "Nikhil Joshi",         "nikhil.joshi.22@bce.ac.in",          "ECE", "B.E.", 2022, 2026, 4),
        ("1BG22EC004", "Kavitha Subramanian",  "kavitha.subramanian.22@bce.ac.in",   "ECE", "B.E.", 2022, 2026, 4),
        ("1BG22EC005", "Deepak Chatterjee",    "deepak.chatterjee.22@bce.ac.in",     "ECE", "B.E.", 2022, 2026, 4),
        # ECE batch 2023
        ("1BG23EC001", "Aishwarya Nandakumar", "aishwarya.nandakumar.23@bce.ac.in",  "ECE", "B.E.", 2023, 2027, 4),
        ("1BG23EC002", "Manoj Hegde",          "manoj.hegde.23@bce.ac.in",           "ECE", "B.E.", 2023, 2027, 4),
        # ME batch 2022
        ("1BG22ME001", "Aditya Bhat",          "aditya.bhat.22@bce.ac.in",           "ME",  "B.E.", 2022, 2026, 4),
        ("1BG22ME002", "Shruti Kulkarni",      "shruti.kulkarni.22@bce.ac.in",       "ME",  "B.E.", 2022, 2026, 4),
        ("1BG22ME003", "Suresh Rajan",         "suresh.rajan.22@bce.ac.in",          "ME",  "B.E.", 2022, 2026, 4),
        ("1BG22ME004", "Bhavana Shetty",       "bhavana.shetty.22@bce.ac.in",        "ME",  "B.E.", 2022, 2026, 4),
        # ME batch 2023
        ("1BG23ME001", "Harish Prasad",        "harish.prasad.23@bce.ac.in",         "ME",  "B.E.", 2023, 2027, 4),
        ("1BG23ME002", "Nidhi Srinivasan",     "nidhi.srinivasan.23@bce.ac.in",      "ME",  "B.E.", 2023, 2027, 4),
        # Civil batch 2022
        ("1BG22CV001", "Ravi Shankar",         "ravi.shankar.22@bce.ac.in",          "CE",  "B.E.", 2022, 2026, 4),
        ("1BG22CV002", "Lakshman Murthy",      "lakshman.murthy.22@bce.ac.in",       "CE",  "B.E.", 2022, 2026, 4),
        ("1BG22CV003", "Geetha Balakrishnan",  "geetha.balakrishnan.22@bce.ac.in",   "CE",  "B.E.", 2022, 2026, 4),
        # EEE batch 2022
        ("1BG22EE001", "Girish Naik",          "girish.naik.22@bce.ac.in",           "EEE", "B.E.", 2022, 2026, 4),
        ("1BG22EE002", "Sowmya Rao",           "sowmya.rao.22@bce.ac.in",            "EEE", "B.E.", 2022, 2026, 4),
        ("1BG22EE003", "Tejas Bendre",         "tejas.bendre.22@bce.ac.in",          "EEE", "B.E.", 2022, 2026, 4),
        # ISE batch 2022
        ("1BG22IS001", "Aditi Deshpande",      "aditi.deshpande.22@bce.ac.in",       "ISE", "B.E.", 2022, 2026, 4),
        ("1BG22IS002", "Prakash Venkatesh",    "prakash.venkatesh.22@bce.ac.in",     "ISE", "B.E.", 2022, 2026, 4),
        ("1BG22IS003", "Vaishnavi Pandey",     "vaishnavi.pandey.22@bce.ac.in",      "ISE", "B.E.", 2022, 2026, 4),
        # ISE batch 2023
        ("1BG23IS001", "Chinmay Kulkarni",     "chinmay.kulkarni.23@bce.ac.in",      "ISE", "B.E.", 2023, 2027, 4),
        ("1BG23IS002", "Pallavi Nair",         "pallavi.nair.23@bce.ac.in",          "ISE", "B.E.", 2023, 2027, 4),
        # M.Tech CSE 2023
        ("2BG23MCS01", "Shilpa Agarwal",       "shilpa.agarwal.mtech23@bce.ac.in",   "CSE", "M.Tech.", 2023, 2025, 2),
        ("2BG23MCS02", "Venkat Reddy",         "venkat.reddy.mtech23@bce.ac.in",     "CSE", "M.Tech.", 2023, 2025, 2),
        # M.Tech ECE 2023
        ("2BG23MEC01", "Ramya Krishnaswamy",   "ramya.krishnaswamy.mtech23@bce.ac.in","ECE","M.Tech.", 2023, 2025, 2),
        # Additional CSE 2021 (final year active)
        ("1BG21CS001", "Naveen Gowda",         "naveen.gowda.21@bce.ac.in",          "CSE", "B.E.", 2021, 2025, 4),
        ("1BG21CS002", "Rashmi Kulkarni",      "rashmi.kulkarni.21@bce.ac.in",       "CSE", "B.E.", 2021, 2025, 4),
        # Additional ECE 2021
        ("1BG21EC001", "Sumanth Hegde",        "sumanth.hegde.21@bce.ac.in",         "ECE", "B.E.", 2021, 2025, 4),
        # ME 2021
        ("1BG21ME001", "Yashasvi Sharma",      "yashasvi.sharma.21@bce.ac.in",       "ME",  "B.E.", 2021, 2025, 4),
        # An INACTIVE record (for testing)
        ("1BG20CS001", "Old Student Record",   "old.student.20@bce.ac.in",           "CSE", "B.E.", 2020, 2024, 4),
    ]

    dept_code_map = {
        "CSE": "CSE", "ECE": "ECE", "ME": "ME",
        "CE": "CE", "EEE": "EEE", "ISE": "ISE",
    }

    for idx, (usn, name, email, dept_code, programme, adm_yr, grad_yr, duration) in enumerate(students):
        existing = StudentRegistry.query.filter_by(unit_id=unit.id, usn=usn).first()
        if existing:
            continue
        dept = depts.get(dept_code_map.get(dept_code, dept_code))
        status = EnrolmentStatus.INACTIVE if "Old Student" in name else EnrolmentStatus.ACTIVE
        reg = StudentRegistry(
            unit_id                 = unit.id,
            usn                     = usn,
            name                    = name,
            registered_email        = email,
            department_id           = dept.id if dept else None,
            programme               = programme,
            admission_year          = adm_yr,
            expected_graduation_year= grad_yr,
            programme_duration_years= duration,
            enrolment_status        = status,
            record_source           = RecordSource.MANUAL,
        )
        db.session.add(reg)

    db.session.commit()
    count = StudentRegistry.query.filter_by(unit_id=unit.id).count()
    print(f"  Student registry records for BCE: {count}")


def seed_faculty_registry(unit: InstitutionalUnit, depts: dict[str, Department]) -> None:
    """Seed fictional faculty registry records."""
    faculty = [
        ("BCE-FAC-001", "Dr. Anand Kumar",        "anand.kumar@bce.ac.in",         "CSE", "Associate Professor"),
        ("BCE-FAC-002", "Prof. Sunita Rao",        "sunita.rao@bce.ac.in",          "CSE", "Assistant Professor"),
        ("BCE-FAC-003", "Dr. Mohan Prasad",        "mohan.prasad@bce.ac.in",        "ECE", "Professor"),
        ("BCE-FAC-004", "Dr. Latha Venkatesh",     "latha.venkatesh@bce.ac.in",     "ECE", "Associate Professor"),
        ("BCE-FAC-005", "Prof. Rajesh Srinivasan", "rajesh.srinivasan@bce.ac.in",   "ME",  "Assistant Professor"),
        ("BCE-FAC-006", "Dr. Meenakshi Iyer",      "meenakshi.iyer@bce.ac.in",      "ME",  "Associate Professor"),
        ("BCE-FAC-007", "Prof. Ganesh Bhat",       "ganesh.bhat@bce.ac.in",         "CE",  "Assistant Professor"),
        ("BCE-FAC-008", "Dr. Rekha Naik",          "rekha.naik@bce.ac.in",          "EEE", "Professor"),
        ("BCE-FAC-009", "Prof. Suresh Hedge",      "suresh.hedge@bce.ac.in",        "ISE", "Associate Professor"),
        ("BCE-FAC-010", "Dr. Chaitanya Murthy",    "chaitanya.murthy@bce.ac.in",    "CSE", "Professor"),
        # One inactive for testing
        ("BCE-FAC-011", "Prof. Former Staff",      "former.staff@bce.ac.in",        "CSE", "Assistant Professor"),
    ]

    for emp_id, name, email, dept_code, designation in faculty:
        existing = FacultyRegistry.query.filter_by(unit_id=unit.id, employee_id=emp_id).first()
        if existing:
            continue
        dept = depts.get(dept_code)
        status = EmploymentStatus.INACTIVE if "Former" in name else EmploymentStatus.ACTIVE
        reg = FacultyRegistry(
            unit_id          = unit.id,
            employee_id      = emp_id,
            name             = name,
            registered_email = email,
            department_id    = dept.id if dept else None,
            designation      = designation,
            employment_status= status,
            record_source    = RecordSource.MANUAL,
        )
        db.session.add(reg)

    db.session.commit()
    count = FacultyRegistry.query.filter_by(unit_id=unit.id).count()
    print(f"  Faculty registry records for BCE: {count}")


def main():
    with app.app_context():
        db.create_all()
        print("Seeding Milestone 3 data...")

        # Seed roles
        print("\n[1] Seeding core roles...")
        seed_roles()

        # Find BCE and its main unit
        inst = Institution.query.filter(
            Institution.name.ilike("%Brindavan%")
        ).first()
        if not inst:
            print("  BCE institution not found — run seed_milestone2.py first.")
            return

        unit = InstitutionalUnit.query.filter_by(institution_id=inst.id).first()
        if not unit:
            print("  BCE institutional unit not found.")
            return

        print(f"\n[2] Found institution: {inst.name}")
        print(f"    Unit: {unit.name}")

        # Build dept code → Department map
        depts_list = Department.query.filter_by(unit_id=unit.id).all()
        depts = {d.code: d for d in depts_list if d.code}
        print(f"    Departments: {list(depts.keys())}")

        print("\n[3] Seeding student registry...")
        seed_student_registry(unit, depts)

        print("\n[4] Seeding faculty registry...")
        seed_faculty_registry(unit, depts)

        print("\nMilestone 3 seed complete.")
        print("\nNOTE: All registry data is entirely fictional.")
        print("      It does not represent any real individuals.")


if __name__ == "__main__":
    main()
