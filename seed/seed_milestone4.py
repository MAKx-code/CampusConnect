"""
CampusConnect — seed/seed_milestone4.py

Seeds:
  1. Permission codes (all 22 defined in the plan)
  2. Role → Permission associations (role_permissions table)
  3. Dev PLATFORM_ADMIN user account with active role_appointment

Run from the project root:
    python seed/seed_milestone4.py

IMPORTANT: The admin credentials printed here are for DEVELOPMENT ONLY.
Never use this seed in production.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("SECRET_KEY", "seed-script-secret-key")
os.environ.setdefault("OTP_PEPPER", "seed-script-otp-pepper")

from app import create_app
from app.extensions import db
from app.models.rbac import Role, Permission, RoleAppointment, AppointmentStatus
from app.models.user import User, AccountStatus
from app.services import auth_service

app = create_app("development")


# ── Permission definitions ─────────────────────────────────────────────────────

# Maps permission code → description
PERMISSIONS = [
    # Platform Administrator
    ("PLATFORM_MANAGE_INSTITUTIONS", "Create, verify, activate, and manage institutions"),
    ("PLATFORM_APPOINT_PRINCIPAL",   "Issue and revoke Principal invitations"),
    ("PLATFORM_VIEW_SUPPORT_QUEUE",  "Access platform-level support and moderation queues"),
    ("PLATFORM_MANAGE_MODERATION",   "Take moderation actions across the platform"),

    # Principal
    ("PRINCIPAL_MANAGE_REGISTRY",        "Manage student and faculty registry records"),
    ("PRINCIPAL_IMPORT_CSV",             "Import student/faculty registry from CSV"),
    ("PRINCIPAL_EXPORT_CSV",             "Export student/faculty registry to CSV"),
    ("PRINCIPAL_APPOINT_HOD",            "Invite and appoint Heads of Department"),
    ("PRINCIPAL_APPROVE_FACULTY",        "Approve pending faculty registrations"),
    ("PRINCIPAL_DELEGATE_HOD_PERMISSIONS","Delegate allowlisted permissions to HOD appointments"),
    ("PRINCIPAL_PUBLISH_ANNOUNCEMENT",   "Publish college-wide announcements"),
    ("PRINCIPAL_MANAGE_EVENTS",          "Create and manage college events and opportunities"),
    ("PRINCIPAL_VIEW_AUDIT_LOG",         "View college-level audit logs"),
    ("PRINCIPAL_MANAGE_COLLEGE_SETTINGS","Configure institution-level settings"),

    # HOD
    ("HOD_MANAGE_DEPARTMENT",       "Administer the assigned department"),
    ("HOD_VIEW_DEPARTMENT_REGISTRY","View student/faculty registry for the department"),
    ("HOD_PUBLISH_DEPT_ANNOUNCEMENT","Publish department-level announcements"),
    # Delegatable HOD permissions (only these may appear in appointment_permission_grants)
    ("HOD_IMPORT_DEPT_CSV",         "[Delegatable] Import department CSV"),
    ("HOD_EXPORT_DEPT_CSV",         "[Delegatable] Export department CSV"),
    ("HOD_APPROVE_DEPT_FACULTY",    "[Delegatable] Approve faculty for the department"),

    # Faculty
    ("FACULTY_MENTOR_STUDENTS",    "Accept mentorship requests from students"),
    ("FACULTY_PUBLISH_OPPORTUNITY","Publish internships, workshops, and opportunities"),
    ("FACULTY_SUPERVISE_TEAM",     "Accept Team Room supervisor/mentor relationships"),

    # Student
    ("STUDENT_CONNECT",     "Send and manage connection requests"),
    ("STUDENT_MESSAGE",     "Send and receive private messages"),
    ("STUDENT_CREATE_TEAM", "Create and lead Team Rooms"),
    ("STUDENT_POST_FEED",   "Post to the campus feed"),
    ("STUDENT_JOIN_EVENT",  "Register for campus events"),
]


# Maps role name → list of permission codes it holds by default
ROLE_PERMISSIONS = {
    "PLATFORM_ADMIN": [
        "PLATFORM_MANAGE_INSTITUTIONS",
        "PLATFORM_APPOINT_PRINCIPAL",
        "PLATFORM_VIEW_SUPPORT_QUEUE",
        "PLATFORM_MANAGE_MODERATION",
    ],
    "PRINCIPAL": [
        "PRINCIPAL_MANAGE_REGISTRY",
        "PRINCIPAL_IMPORT_CSV",
        "PRINCIPAL_EXPORT_CSV",
        "PRINCIPAL_APPOINT_HOD",
        "PRINCIPAL_APPROVE_FACULTY",
        "PRINCIPAL_DELEGATE_HOD_PERMISSIONS",
        "PRINCIPAL_PUBLISH_ANNOUNCEMENT",
        "PRINCIPAL_MANAGE_EVENTS",
        "PRINCIPAL_VIEW_AUDIT_LOG",
        "PRINCIPAL_MANAGE_COLLEGE_SETTINGS",
    ],
    "HOD": [
        "HOD_MANAGE_DEPARTMENT",
        "HOD_VIEW_DEPARTMENT_REGISTRY",
        "HOD_PUBLISH_DEPT_ANNOUNCEMENT",
        # Delegatable permissions are NOT granted by default to the HOD role.
        # They must be explicitly delegated per appointment by a Principal.
    ],
    "FACULTY": [
        "FACULTY_MENTOR_STUDENTS",
        "FACULTY_PUBLISH_OPPORTUNITY",
        "FACULTY_SUPERVISE_TEAM",
    ],
    "STUDENT": [
        "STUDENT_CONNECT",
        "STUDENT_MESSAGE",
        "STUDENT_CREATE_TEAM",
        "STUDENT_POST_FEED",
        "STUDENT_JOIN_EVENT",
    ],
}


def seed_permissions() -> dict[str, Permission]:
    """Seed all permission rows; return code→Permission map."""
    perm_map: dict[str, Permission] = {}
    for code, description in PERMISSIONS:
        p = Permission.query.filter_by(code=code).first()
        if not p:
            p = Permission(code=code, description=description)
            db.session.add(p)
            db.session.flush()
        perm_map[code] = p
    db.session.commit()
    print(f"  Permissions seeded: {len(perm_map)}")
    return perm_map


def seed_role_permissions(perm_map: dict[str, Permission]) -> None:
    """Associate permissions with roles via the role_permissions join table."""
    for role_name, codes in ROLE_PERMISSIONS.items():
        role = Role.query.filter_by(name=role_name).first()
        if not role:
            print(f"  WARNING: Role '{role_name}' not found — run seed_milestone3 first.")
            continue
        # Use the dynamic relationship to check/add
        existing_codes = {p.code for p in role.permissions}
        added = 0
        for code in codes:
            if code not in existing_codes:
                perm = perm_map.get(code)
                if perm:
                    role.permissions.append(perm)
                    added += 1
        print(f"  {role_name}: {added} permissions added ({len(codes)} total defined)")
    db.session.commit()


def seed_dev_platform_admin() -> User:
    """
    Create a dev-only PLATFORM_ADMIN user account.
    Email: admin@campusconnect.dev  Password: AdminPass1234!
    THIS IS FOR DEVELOPMENT ONLY. Never use in production.
    """
    admin_email    = "admin@campusconnect.dev"
    admin_password = "AdminPass1234!"
    admin_name     = "Platform Admin (Dev)"

    existing = User.query.filter_by(email=admin_email).first()
    if existing:
        print(f"  Dev admin already exists: {admin_email}")
        # Ensure PLATFORM_ADMIN appointment exists
        _ensure_platform_admin_appointment(existing)
        return existing

    admin = User(
        email          = admin_email,
        display_name   = admin_name,
        account_status = AccountStatus.ACTIVE,
    )
    auth_service.set_password(admin, admin_password)
    db.session.add(admin)
    db.session.flush()

    _ensure_platform_admin_appointment(admin)
    db.session.commit()

    print(f"  Dev admin created: {admin_email}  /  password: {admin_password}")
    print("  *** DEVELOPMENT ONLY — never use this account in production ***")
    return admin


def _ensure_platform_admin_appointment(user: User) -> None:
    """Create PLATFORM_ADMIN role_appointment for user if none exists."""
    from app.services.rbac_service import get_platform_admin_appointment  # noqa: PLC0415
    if get_platform_admin_appointment(user.id) is not None:
        return

    role = Role.query.filter_by(name="PLATFORM_ADMIN").first()
    if not role:
        print("  ERROR: PLATFORM_ADMIN role not found — run seed_milestone3 first.")
        return

    appt = RoleAppointment(
        user_id               = user.id,
        role_id               = role.id,
        unit_id               = None,   # platform-scoped
        appointed_by          = None,   # self-bootstrapped for dev
        status                = AppointmentStatus.ACTIVE,
        verification_evidence = "Dev seed bootstrap — NOT for production",
    )
    db.session.add(appt)
    db.session.flush()


def main():
    with app.app_context():
        db.create_all()
        print("Seeding Milestone 4 data...\n")

        print("[1] Seeding permissions...")
        perm_map = seed_permissions()

        print("\n[2] Seeding role -> permission associations...")
        seed_role_permissions(perm_map)

        print("\n[3] Seeding dev PLATFORM_ADMIN account...")
        seed_dev_platform_admin()

        print("\nMilestone 4 seed complete.")
        print("\nDev admin credentials:")
        print("  Email:    admin@campusconnect.dev")
        print("  Password: AdminPass1234!")
        print("  NOTE: Development only — these credentials are not secure for production.")


if __name__ == "__main__":
    main()
