"""
CampusConnect — seed/seed_demo.py

Demo data seed script for mentor presentation and development testing.

Creates a complete, fictional demo environment covering all milestones:
  M2  — institution + units + departments
  M3  — student and faculty users (pre-verified)
  M4  — RBAC appointments (STUDENT, FACULTY, HOD, PRINCIPAL, PLATFORM_ADMIN)
  M5  — student and faculty profiles
  M6  — connections between students
  M7  — a demo team room
  M8  — a few feed posts, an event, an opportunity
  M9  — a demo support ticket
  M10 — wizard progress (some complete, some fresh)

Usage
─────
  python seed/seed_demo.py

Prerequisites
─────────────
  - Database must have all migrations applied: flask db upgrade
  - Run from the project root (not from the seed/ directory)
  - Copy .env.example to .env and configure at minimum SECRET_KEY and OTP_PEPPER

Disclaimer
──────────
  All names, USNs, employee IDs and email addresses are entirely fictional.
  They do NOT represent real Brindavan College of Engineering students or faculty.
  Do NOT use this data in production.
"""

from __future__ import annotations

import os
import sys
import uuid
import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("SECRET_KEY", "dev-demo-seed-key-not-for-production")
os.environ.setdefault("OTP_PEPPER", "dev-demo-seed-pepper-not-for-production")

from app import create_app
from app.extensions import db

app = create_app("development")
NOW = datetime.datetime.now(datetime.timezone.utc)
FICTIONAL = "FICTIONAL_SEED_DATA — not a real person"


# ── Helpers ───────────────────────────────────────────────────────────────────

def _uid() -> str:
    return str(uuid.uuid4())


def _get_or_create_role(session, name: str):
    from app.models.rbac import Role
    r = session.query(Role).filter_by(name=name).first()
    if not r:
        r = Role(id=_uid(), name=name, description=name)
        session.add(r)
        session.flush()
    return r


def _make_user(session, email: str, name: str, status: str = "ACTIVE"):
    from app.models.user import User, AccountStatus
    from app.services.auth_service import _hash_password
    existing = session.query(User).filter_by(email=email).first()
    if existing:
        return existing
    u = User(
        id=_uid(),
        email=email,
        account_status=AccountStatus[status],
        password_hash=_hash_password("Demo@1234!"),
    )
    session.add(u)
    session.flush()
    return u


def _appoint(session, user_id, role, unit_id, dept_id=None):
    from app.models.rbac import RoleAppointment, AppointmentStatus
    existing = (
        session.query(RoleAppointment)
        .filter_by(user_id=user_id, role_id=role.id, unit_id=unit_id,
                   department_id=dept_id)
        .filter(RoleAppointment.revoked_at.is_(None))
        .first()
    )
    if existing:
        return existing
    a = RoleAppointment(
        id=_uid(), user_id=user_id, role_id=role.id,
        unit_id=unit_id, department_id=dept_id,
        status=AppointmentStatus.ACTIVE, appointed_by=user_id,
        effective_from=NOW,
    )
    session.add(a)
    session.flush()
    return a


# ── Main seed ─────────────────────────────────────────────────────────────────

def seed():
    with app.app_context():
        session = db.session

        # ── M2: Institution + unit + departments ─────────────────────────────
        from app.models.institution import (
            Institution, InstitutionalUnit, Department, InstitutionStatus,
        )
        inst = session.query(Institution).filter_by(name="Fictional College Demo").first()
        if not inst:
            inst = Institution(
                id=_uid(), name="Fictional College Demo",
                status=InstitutionStatus.ACTIVE,
            )
            session.add(inst)
            session.flush()

        unit = session.query(InstitutionalUnit).filter_by(institution_id=inst.id).first()
        if not unit:
            unit = InstitutionalUnit(
                id=_uid(), institution_id=inst.id,
                name="Main Campus (Demo)",
                academic_calendar_start_month=6,
            )
            session.add(unit)
            session.flush()

        dept_cse = session.query(Department).filter_by(unit_id=unit.id, name="CSE").first()
        if not dept_cse:
            dept_cse = Department(id=_uid(), unit_id=unit.id, name="CSE",
                                  code="CSE", active=True)
            session.add(dept_cse)
            session.flush()

        session.commit()
        print(f"[M2] Institution: {inst.name}  Unit: {unit.name}  Dept: {dept_cse.name}")

        # ── Roles ─────────────────────────────────────────────────────────────
        r_student  = _get_or_create_role(session, "STUDENT")
        r_faculty  = _get_or_create_role(session, "FACULTY")
        r_hod      = _get_or_create_role(session, "HOD")
        r_principal = _get_or_create_role(session, "PRINCIPAL")
        r_admin    = _get_or_create_role(session, "PLATFORM_ADMIN")
        session.commit()

        # ── M3/M4: Users + appointments ───────────────────────────────────────
        pa = _make_user(session, "demo.admin@campusconnect.in", "Platform Admin")
        _appoint(session, pa.id, r_admin, "00000000-0000-0000-0000-000000000000")

        principal = _make_user(session, "demo.principal@fictional.edu", "Dr. Principal Demo")
        _appoint(session, principal.id, r_principal, unit.id)

        hod = _make_user(session, "demo.hod@fictional.edu", "Prof. HOD Demo")
        _appoint(session, hod.id, r_hod, unit.id, dept_cse.id)

        fac1 = _make_user(session, "demo.faculty1@fictional.edu", "Dr. Faculty One")
        _appoint(session, fac1.id, r_faculty, unit.id, dept_cse.id)

        fac2 = _make_user(session, "demo.faculty2@fictional.edu", "Dr. Faculty Two")
        _appoint(session, fac2.id, r_faculty, unit.id, dept_cse.id)

        stud1 = _make_user(session, "demo.student1@fictional.edu", "Student One")
        _appoint(session, stud1.id, r_student, unit.id)

        stud2 = _make_user(session, "demo.student2@fictional.edu", "Student Two")
        _appoint(session, stud2.id, r_student, unit.id)

        stud3 = _make_user(session, "demo.student3@fictional.edu", "Student Three")
        _appoint(session, stud3.id, r_student, unit.id)

        session.commit()
        print("[M3/M4] Users and appointments seeded.")
        print("  Login: demo.admin@campusconnect.in / Demo@1234!")
        print("  Login: demo.principal@fictional.edu / Demo@1234!")
        print("  Login: demo.hod@fictional.edu / Demo@1234!")
        print("  Login: demo.faculty1@fictional.edu / Demo@1234!")
        print("  Login: demo.student1@fictional.edu / Demo@1234!")

        # ── M5: Profiles ──────────────────────────────────────────────────────
        from app.models.profile import StudentProfile, FacultyProfile

        for user, name, skills in [
            (stud1, "Student One", "Python, Flask, React"),
            (stud2, "Student Two", "Java, Spring, Docker"),
            (stud3, "Student Three", "Machine Learning, TensorFlow"),
        ]:
            if not StudentProfile.query.filter_by(user_id=user.id).first():
                session.add(StudentProfile(
                    user_id=user.id, unit_id=unit.id,
                    display_name=name,
                    bio=f"Demo student profile. {FICTIONAL}.",
                    skills=skills,
                    interests="Hackathons, Open Source",
                    profile_complete=True,
                ))

        for user, name, expertise in [
            (fac1, "Dr. Faculty One", "Machine Learning, Cloud Computing"),
            (fac2, "Dr. Faculty Two", "Computer Networks, Security"),
        ]:
            if not FacultyProfile.query.filter_by(user_id=user.id, unit_id=unit.id).first():
                session.add(FacultyProfile(
                    user_id=user.id, unit_id=unit.id,
                    department_id=dept_cse.id,
                    display_name=name,
                    professional_bio=f"Demo faculty profile. {FICTIONAL}.",
                    expertise=expertise,
                    research_interests="AI, Distributed Systems",
                    profile_complete=True,
                ))

        session.commit()
        print("[M5] Profiles seeded.")

        # ── M6: Connections ───────────────────────────────────────────────────
        from app.models.social import Connection, ConnectionStatus

        def _canon(a, b):
            return (min(a, b), max(a, b))

        pairs = [
            (stud1.id, stud2.id),
            (stud1.id, stud3.id),
        ]
        for a_id, b_id in pairs:
            ca, cb = _canon(a_id, b_id)
            if not Connection.query.filter_by(user_a_id=ca, user_b_id=cb).first():
                session.add(Connection(
                    id=_uid(), user_a_id=ca, user_b_id=cb,
                    initiator_id=a_id, unit_id=unit.id,
                    status=ConnectionStatus.ACCEPTED,
                    created_at=NOW,
                ))
        session.commit()
        print("[M6] Connections seeded.")

        # ── M7: Team room ─────────────────────────────────────────────────────
        from app.models.team import Team, TeamMember, RecruitmentStatus, TeamCategory, TeamMemberRole

        team = session.query(Team).filter_by(name="Demo Team Alpha").first()
        if not team:
            team = Team(
                id=_uid(), unit_id=unit.id, name="Demo Team Alpha",
                description="A demo project team for the mentor presentation.",
                category=TeamCategory.ACADEMIC,
                recruitment_status=RecruitmentStatus.OPEN,
                max_members=5, created_by=stud1.id,
                created_at=NOW,
            )
            session.add(team)
            session.flush()
            session.add(TeamMember(
                id=_uid(), team_id=team.id, user_id=stud1.id,
                role=TeamMemberRole.LEADER, joined_at=NOW,
            ))
            session.add(TeamMember(
                id=_uid(), team_id=team.id, user_id=stud2.id,
                role=TeamMemberRole.MEMBER, joined_at=NOW,
            ))
            session.commit()
        print("[M7] Team room seeded.")

        # ── M8: Feed posts + event + opportunity ──────────────────────────────
        from app.models.activity import Post, PostVisibility, ModerationStatus

        if Post.query.filter_by(unit_id=unit.id).count() < 2:
            session.add(Post(
                id=_uid(), unit_id=unit.id, author_id=stud1.id,
                body="Welcome to CampusConnect! This is a demo post from Student One.",
                visibility=PostVisibility.PUBLIC_CAMPUS,
                moderation_status=ModerationStatus.VISIBLE,
                created_at=NOW,
            ))
            session.add(Post(
                id=_uid(), unit_id=unit.id, author_id=fac1.id,
                body="Exciting research opportunities this semester! Reach out if interested.",
                visibility=PostVisibility.PUBLIC_CAMPUS,
                moderation_status=ModerationStatus.VISIBLE,
                created_at=NOW,
            ))
            session.commit()

        from app.models.activity import Event, EventStatus

        if not Event.query.filter_by(unit_id=unit.id).first():
            session.add(Event(
                id=_uid(), unit_id=unit.id, organiser_id=fac1.id,
                title="Demo Hackathon 2026",
                description="A 24-hour campus hackathon open to all students.",
                event_date=NOW + datetime.timedelta(days=14),
                venue="Main Auditorium",
                status=EventStatus.PUBLISHED,
                created_at=NOW,
            ))
            session.commit()

        from app.models.activity import Opportunity, OpportunityType, OpportunityStatus

        if not Opportunity.query.filter_by(unit_id=unit.id).first():
            session.add(Opportunity(
                id=_uid(), unit_id=unit.id, author_id=fac1.id,
                opp_type=OpportunityType.PROJECT,
                title="Research Assistant — ML Lab",
                description="Looking for motivated students to assist in ML research.",
                deadline=NOW + datetime.timedelta(days=30),
                status=OpportunityStatus.OPEN,
                created_at=NOW,
            ))
            session.commit()

        print("[M8] Feed posts, event, and opportunity seeded.")

        # ── M9: Support ticket ────────────────────────────────────────────────
        from app.models.support import SupportTicket, TicketStatus, TicketCategory

        if not SupportTicket.query.filter_by(email="demo.student1@fictional.edu").first():
            session.add(SupportTicket(
                id=_uid(), user_id=stud1.id, email="demo.student1@fictional.edu",
                category=TicketCategory.ACCOUNT,
                subject="Demo support ticket",
                description="This is a demo support ticket for the mentor presentation.",
                status=TicketStatus.OPEN,
                created_at=NOW, updated_at=NOW,
            ))
            session.commit()
        print("[M9] Support ticket seeded.")

        # ── M10: Wizard progress ──────────────────────────────────────────────
        from app.services.tutorial_service import get_or_create_progress, complete_wizard

        # Admin and principal: wizard complete
        for user_id, role_name in [
            (pa.id, "PLATFORM_ADMIN"),
            (principal.id, "PRINCIPAL"),
            (hod.id, "HOD"),
            (fac1.id, "FACULTY"),
        ]:
            prog = get_or_create_progress(user_id, role_name)
            complete_wizard(prog)
        # Students: stud1 complete, stud2+stud3 fresh (will see wizard on login)
        prog = get_or_create_progress(stud1.id, "STUDENT")
        complete_wizard(prog)
        session.commit()
        print("[M10] Wizard progress seeded.")

        print("\nDemo seed complete.")
        print("   All passwords: Demo@1234!")
        print("   WARNING: Fictional data only. Do NOT use in production.")


if __name__ == "__main__":
    seed()
