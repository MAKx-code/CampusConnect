"""
CampusConnect — tests/test_milestone7.py

Milestone 7 test suite: Team Rooms.

Coverage:
  - Team creation (happy path, validation errors)
  - Only students can create teams
  - Team leader is automatically a member with LEADER role
  - Invitation flow: send, accept, reject, duplicate prevention
  - Invitation acceptance re-validates unit membership
  - Join request flow: submit, approve, reject, duplicate prevention
  - Join request revalidates eligibility at approval
  - Membership management: remove member, leave team, transfer leadership
  - Faculty mentor assignment (NEVER inserts faculty into team_members)
  - Faculty not allowed as ordinary team members
  - Team discovery: unit-scoped, filters, open_only
  - Cross-unit isolation: users cannot access another unit's teams
  - Capacity enforcement: max_members limit
  - Security: non-leader cannot remove members
  - Security: non-student cannot create teams
  - Security: unrelated user cannot approve join requests
  - Route-level auth: unauthenticated → redirect
  - Route-level auth: outside-unit → 403
  - Notifications created for key events
  - M1–M6 regression smoke tests
"""

from __future__ import annotations

import re
import uuid
from html.parser import HTMLParser
from typing import Optional

import pytest

from app import create_app
from app.extensions import db as _db


# ── App fixture ───────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    application = create_app("testing")
    with application.app_context():
        _db.create_all()
        _ensure_roles(_db.session)
    yield application
    with application.app_context():
        _db.drop_all()


@pytest.fixture
def client(app):
    with app.test_client() as c:
        yield c


# ── CSRF helper ───────────────────────────────────────────────────────────────

def _get_csrf(html: bytes) -> str:
    m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', html)
    if m:
        return m.group(1).decode()
    m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', html)
    return m.group(1).decode() if m else ""


# ── Database helpers ──────────────────────────────────────────────────────────

def _ensure_roles(session):
    from app.models.rbac import Role
    for name in ("STUDENT", "FACULTY", "PLATFORM_ADMIN", "PRINCIPAL", "HOD"):
        if not session.query(Role).filter_by(name=name).first():
            session.add(Role(id=str(uuid.uuid4()), name=name, description=name))
    session.commit()


def _make_institution(app) -> str:
    with app.app_context():
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(
            id=inst_id, name=f"Test College {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id,
            name=f"Main Campus {unit_id[:6]}",
        ))
        _db.session.commit()
    return unit_id


def _make_active_student(app, unit_id: str, email: str) -> str:
    with app.app_context():
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.models.profile import StudentProfile
        from app.services.auth_service import _hash_password
        import datetime

        user_id = str(uuid.uuid4())
        _db.session.add(User(
            id=user_id, email=email,
            account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!"),
        ))
        _db.session.flush()
        role = _db.session.query(Role).filter_by(name="STUDENT").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()), user_id=user_id, role_id=role.id,
            unit_id=unit_id, status=AppointmentStatus.ACTIVE,
            appointed_by=user_id,
            effective_from=datetime.datetime.now(datetime.timezone.utc),
        ))
        _db.session.add(StudentProfile(
            id=str(uuid.uuid4()), user_id=user_id, unit_id=unit_id,
            display_name=f"Student {user_id[:6]}", profile_complete=True,
        ))
        _db.session.commit()
    return user_id


def _make_active_faculty(app, unit_id: str, email: str) -> str:
    with app.app_context():
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.models.profile import FacultyProfile
        from app.services.auth_service import _hash_password
        import datetime

        user_id = str(uuid.uuid4())
        _db.session.add(User(
            id=user_id, email=email,
            account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!"),
        ))
        _db.session.flush()
        role = _db.session.query(Role).filter_by(name="FACULTY").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()), user_id=user_id, role_id=role.id,
            unit_id=unit_id, status=AppointmentStatus.ACTIVE,
            appointed_by=user_id,
            effective_from=datetime.datetime.now(datetime.timezone.utc),
        ))
        _db.session.add(FacultyProfile(
            id=str(uuid.uuid4()), user_id=user_id, unit_id=unit_id,
            display_name=f"Faculty {user_id[:6]}", profile_complete=True,
        ))
        _db.session.commit()
    return user_id


def _login(client, email: str, password: str = "TestPassword1!"):
    r = client.get("/auth/login")
    csrf = _get_csrf(r.data)
    client.post("/auth/login", data={"email": email, "password": password, "csrf_token": csrf})


# ═══════════════════════════════════════════════════════════════════════════════
# Tests
# ═══════════════════════════════════════════════════════════════════════════════


class TestTeamCreation:
    def test_student_can_create_team(self, app):
        unit_id = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "tc_create_a@m7.test")
        with app.app_context():
            from app.services.team_service import create_team
            from app.models.team import TeamCategory
            team = create_team(s_id, unit_id, "Alpha Team", "Test", TeamCategory.HACKATHON,
                               "Python", 5)
            assert team.id is not None
            assert team.unit_id == unit_id
            assert team.name == "Alpha Team"

    def test_creator_becomes_leader(self, app):
        unit_id = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "tc_leader@m7.test")
        with app.app_context():
            from app.services.team_service import create_team
            from app.models.team import TeamCategory, TeamMember, TeamMemberRole
            team = create_team(s_id, unit_id, "Leader Team", None, TeamCategory.OTHER, None, 10)
            m = TeamMember.query.filter_by(team_id=team.id, user_id=s_id).first()
            assert m is not None
            assert m.role == TeamMemberRole.LEADER

    def test_faculty_cannot_create_team(self, app):
        unit_id = _make_institution(app)
        f_id = _make_active_faculty(app, unit_id, "tc_fac_create@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, TeamError
            from app.models.team import TeamCategory
            with pytest.raises(TeamError, match="student"):
                create_team(f_id, unit_id, "Faculty Team", None, TeamCategory.OTHER, None, 5)

    def test_name_too_short_raises(self, app):
        unit_id = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "tc_short@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, TeamError
            from app.models.team import TeamCategory
            with pytest.raises(TeamError):
                create_team(s_id, unit_id, "X", None, TeamCategory.OTHER, None, 5)

    def test_max_members_too_large_raises(self, app):
        unit_id = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "tc_maxbig@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, TeamError
            from app.models.team import TeamCategory
            with pytest.raises(TeamError):
                create_team(s_id, unit_id, "Big Team", None, TeamCategory.OTHER, None, 100)

    def test_cross_unit_student_cannot_create(self, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        s_id = _make_active_student(app, unit_a, "tc_cross_create@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, TeamError
            from app.models.team import TeamCategory
            with pytest.raises(TeamError):
                create_team(s_id, unit_b, "Cross Team", None, TeamCategory.OTHER, None, 5)


class TestInvitationFlow:
    def test_leader_can_invite_student(self, app):
        unit_id = _make_institution(app)
        leader_id = _make_active_student(app, unit_id, "inv_leader@m7.test")
        invitee_id = _make_active_student(app, unit_id, "inv_invitee@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation
            from app.models.team import TeamCategory, TeamInvitation, InvitationStatus
            team = create_team(leader_id, unit_id, "Invite Team", None, TeamCategory.OTHER, None, 5)
            inv = send_invitation(leader_id, team.id, unit_id, invitee_id)
            assert inv.status == InvitationStatus.PENDING
            assert inv.invitee_id == invitee_id

    def test_duplicate_pending_invitation_raises(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "inv_dup_l@m7.test")
        iid = _make_active_student(app, unit_id, "inv_dup_i@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "Dup Inv Team", None, TeamCategory.OTHER, None, 5)
            send_invitation(lid, team.id, unit_id, iid)
            with pytest.raises(TeamError, match="pending"):
                send_invitation(lid, team.id, unit_id, iid)

    def test_accept_invitation_adds_member(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "inv_acc_l@m7.test")
        iid = _make_active_student(app, unit_id, "inv_acc_i@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, accept_invitation
            from app.models.team import TeamCategory, TeamMember
            team = create_team(lid, unit_id, "Accept Team", None, TeamCategory.OTHER, None, 5)
            inv = send_invitation(lid, team.id, unit_id, iid)
            accept_invitation(iid, inv.id, unit_id)
            m = TeamMember.query.filter_by(team_id=team.id, user_id=iid).first()
            assert m is not None

    def test_reject_invitation_does_not_add_member(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "inv_rej_l@m7.test")
        iid = _make_active_student(app, unit_id, "inv_rej_i@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, reject_invitation
            from app.models.team import TeamCategory, TeamMember
            team = create_team(lid, unit_id, "Reject Team", None, TeamCategory.OTHER, None, 5)
            inv = send_invitation(lid, team.id, unit_id, iid)
            reject_invitation(iid, inv.id, unit_id)
            m = TeamMember.query.filter_by(team_id=team.id, user_id=iid).first()
            assert m is None

    def test_wrong_invitee_cannot_accept(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "inv_wrong_l@m7.test")
        iid = _make_active_student(app, unit_id, "inv_wrong_i@m7.test")
        other = _make_active_student(app, unit_id, "inv_wrong_o@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, accept_invitation, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "Wrong Inv Team", None, TeamCategory.OTHER, None, 5)
            inv = send_invitation(lid, team.id, unit_id, iid)
            with pytest.raises(TeamError, match="not for you"):
                accept_invitation(other, inv.id, unit_id)

    def test_invitation_to_cross_unit_student_fails(self, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        lid = _make_active_student(app, unit_a, "inv_cross_l@m7.test")
        cross_student = _make_active_student(app, unit_b, "inv_cross_i@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_a, "Cross Inv Team", None, TeamCategory.OTHER, None, 5)
            with pytest.raises(TeamError):
                send_invitation(lid, team.id, unit_a, cross_student)

    def test_faculty_cannot_be_invited_as_member(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "inv_fac_l@m7.test")
        fac = _make_active_faculty(app, unit_id, "inv_fac_f@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "No Fac Team", None, TeamCategory.OTHER, None, 5)
            with pytest.raises(TeamError):
                send_invitation(lid, team.id, unit_id, fac)


class TestJoinRequestFlow:
    def test_student_can_submit_join_request(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "jr_lid@m7.test")
        req_id_user = _make_active_student(app, unit_id, "jr_req@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, submit_join_request
            from app.models.team import TeamCategory, JoinRequestStatus
            team = create_team(lid, unit_id, "JR Team", None, TeamCategory.OTHER, None, 5)
            jreq = submit_join_request(req_id_user, team.id, unit_id, "Please add me")
            assert jreq.status == JoinRequestStatus.PENDING

    def test_duplicate_join_request_raises(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "jr_dup_l@m7.test")
        req_user = _make_active_student(app, unit_id, "jr_dup_r@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, submit_join_request, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "Dup JR Team", None, TeamCategory.OTHER, None, 5)
            submit_join_request(req_user, team.id, unit_id)
            with pytest.raises(TeamError, match="pending"):
                submit_join_request(req_user, team.id, unit_id)

    def test_leader_can_approve_join_request(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "jr_app_l@m7.test")
        req_user = _make_active_student(app, unit_id, "jr_app_r@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, submit_join_request, approve_join_request
            from app.models.team import TeamCategory, TeamMember
            team = create_team(lid, unit_id, "Approve JR Team", None, TeamCategory.OTHER, None, 5)
            jreq = submit_join_request(req_user, team.id, unit_id)
            approve_join_request(lid, jreq.id, unit_id)
            m = TeamMember.query.filter_by(team_id=team.id, user_id=req_user).first()
            assert m is not None

    def test_non_leader_cannot_approve(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "jr_nonl_l@m7.test")
        other = _make_active_student(app, unit_id, "jr_nonl_o@m7.test")
        req_user = _make_active_student(app, unit_id, "jr_nonl_r@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, submit_join_request, approve_join_request, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "NL JR Team", None, TeamCategory.OTHER, None, 5)
            jreq = submit_join_request(req_user, team.id, unit_id)
            with pytest.raises(TeamError, match="leader"):
                approve_join_request(other, jreq.id, unit_id)

    def test_leader_can_reject_join_request(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "jr_rej_l@m7.test")
        req_user = _make_active_student(app, unit_id, "jr_rej_r@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, submit_join_request, reject_join_request
            from app.models.team import TeamCategory, TeamMember, JoinRequestStatus
            team = create_team(lid, unit_id, "Reject JR Team", None, TeamCategory.OTHER, None, 5)
            jreq = submit_join_request(req_user, team.id, unit_id)
            jreq2 = reject_join_request(lid, jreq.id, unit_id)
            assert jreq2.status == JoinRequestStatus.REJECTED
            m = TeamMember.query.filter_by(team_id=team.id, user_id=req_user).first()
            assert m is None

    def test_join_request_closed_team_fails(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "jr_closed_l@m7.test")
        req_user = _make_active_student(app, unit_id, "jr_closed_r@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, update_team, submit_join_request, TeamError
            from app.models.team import TeamCategory, RecruitmentStatus
            team = create_team(lid, unit_id, "Closed Team", None, TeamCategory.OTHER, None, 5)
            update_team(lid, team.id, unit_id, recruitment_status=RecruitmentStatus.CLOSED)
            with pytest.raises(TeamError, match="accepting"):
                submit_join_request(req_user, team.id, unit_id)

    def test_join_request_cross_unit_fails(self, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        lid = _make_active_student(app, unit_a, "jr_cross_l@m7.test")
        cross_user = _make_active_student(app, unit_b, "jr_cross_r@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, submit_join_request, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_a, "Cross JR Team", None, TeamCategory.OTHER, None, 5)
            with pytest.raises(TeamError):
                submit_join_request(cross_user, team.id, unit_a)


class TestMembershipManagement:
    def test_leader_can_remove_member(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "mm_rm_l@m7.test")
        mem = _make_active_student(app, unit_id, "mm_rm_m@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, accept_invitation, remove_member
            from app.models.team import TeamCategory, TeamMember
            team = create_team(lid, unit_id, "Remove Member Team", None, TeamCategory.OTHER, None, 5)
            inv = send_invitation(lid, team.id, unit_id, mem)
            accept_invitation(mem, inv.id, unit_id)
            remove_member(lid, team.id, unit_id, mem)
            m = TeamMember.query.filter_by(team_id=team.id, user_id=mem).first()
            assert m is None

    def test_non_leader_cannot_remove_member(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "mm_nrl_l@m7.test")
        mem = _make_active_student(app, unit_id, "mm_nrl_m@m7.test")
        other = _make_active_student(app, unit_id, "mm_nrl_o@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, accept_invitation, remove_member, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "NRL Team", None, TeamCategory.OTHER, None, 5)
            inv = send_invitation(lid, team.id, unit_id, mem)
            accept_invitation(mem, inv.id, unit_id)
            with pytest.raises(TeamError, match="leader"):
                remove_member(other, team.id, unit_id, mem)

    def test_leader_cannot_remove_self(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "mm_self_l@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, remove_member, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "Self Remove Team", None, TeamCategory.OTHER, None, 5)
            with pytest.raises(TeamError, match="themselves"):
                remove_member(lid, team.id, unit_id, lid)

    def test_member_can_leave_team(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "mm_leave_l@m7.test")
        mem = _make_active_student(app, unit_id, "mm_leave_m@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, accept_invitation, leave_team
            from app.models.team import TeamCategory, TeamMember
            team = create_team(lid, unit_id, "Leave Team", None, TeamCategory.OTHER, None, 5)
            inv = send_invitation(lid, team.id, unit_id, mem)
            accept_invitation(mem, inv.id, unit_id)
            leave_team(mem, team.id, unit_id)
            m = TeamMember.query.filter_by(team_id=team.id, user_id=mem).first()
            assert m is None

    def test_leader_cannot_leave_with_other_members(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "mm_lleave_l@m7.test")
        mem = _make_active_student(app, unit_id, "mm_lleave_m@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, accept_invitation, leave_team, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "Leader Leave Team", None, TeamCategory.OTHER, None, 5)
            inv = send_invitation(lid, team.id, unit_id, mem)
            accept_invitation(mem, inv.id, unit_id)
            with pytest.raises(TeamError, match="Transfer"):
                leave_team(lid, team.id, unit_id)

    def test_transfer_leadership(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "mm_tl_l@m7.test")
        mem = _make_active_student(app, unit_id, "mm_tl_m@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, accept_invitation, transfer_leadership
            from app.models.team import TeamCategory, TeamMember, TeamMemberRole
            team = create_team(lid, unit_id, "TL Team", None, TeamCategory.OTHER, None, 5)
            inv = send_invitation(lid, team.id, unit_id, mem)
            accept_invitation(mem, inv.id, unit_id)
            transfer_leadership(lid, team.id, unit_id, mem)
            new_leader = TeamMember.query.filter_by(team_id=team.id, user_id=mem).first()
            old_leader = TeamMember.query.filter_by(team_id=team.id, user_id=lid).first()
            assert new_leader.role == TeamMemberRole.LEADER
            assert old_leader.role == TeamMemberRole.MEMBER


class TestFacultyMentor:
    def test_faculty_can_be_assigned_as_mentor(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "fm_assign_l@m7.test")
        fac = _make_active_faculty(app, unit_id, "fm_assign_f@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, assign_mentor
            from app.models.team import TeamCategory, TeamMentorRelationship
            team = create_team(lid, unit_id, "Mentor Team", None, TeamCategory.ACADEMIC, None, 5)
            rel = assign_mentor(lid, team.id, unit_id, fac)
            assert rel.faculty_id == fac
            # Faculty must NOT be in team_members
            from app.models.team import TeamMember
            m = TeamMember.query.filter_by(team_id=team.id, user_id=fac).first()
            assert m is None

    def test_faculty_not_in_team_members_after_mentor_assignment(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "fm_notmem_l@m7.test")
        fac = _make_active_faculty(app, unit_id, "fm_notmem_f@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, assign_mentor
            from app.models.team import TeamCategory, TeamMember
            team = create_team(lid, unit_id, "No Mem Fac Team", None, TeamCategory.OTHER, None, 5)
            assign_mentor(lid, team.id, unit_id, fac)
            members = TeamMember.query.filter_by(team_id=team.id).all()
            member_ids = [m.user_id for m in members]
            assert fac not in member_ids

    def test_duplicate_mentor_assignment_raises(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "fm_dup_l@m7.test")
        fac = _make_active_faculty(app, unit_id, "fm_dup_f@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, assign_mentor, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "Dup Mentor Team", None, TeamCategory.OTHER, None, 5)
            assign_mentor(lid, team.id, unit_id, fac)
            with pytest.raises(TeamError, match="already assigned"):
                assign_mentor(lid, team.id, unit_id, fac)

    def test_student_cannot_be_assigned_as_mentor(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "fm_stu_l@m7.test")
        stu = _make_active_student(app, unit_id, "fm_stu_s@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, assign_mentor, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "No Stu Mentor", None, TeamCategory.OTHER, None, 5)
            with pytest.raises(TeamError):
                assign_mentor(lid, team.id, unit_id, stu)

    def test_cross_unit_faculty_cannot_be_mentor(self, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        lid = _make_active_student(app, unit_a, "fm_cross_l@m7.test")
        fac = _make_active_faculty(app, unit_b, "fm_cross_f@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, assign_mentor, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_a, "Cross Mentor Team", None, TeamCategory.OTHER, None, 5)
            with pytest.raises(TeamError):
                assign_mentor(lid, team.id, unit_a, fac)

    def test_non_leader_cannot_assign_mentor(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "fm_nol_l@m7.test")
        other = _make_active_student(app, unit_id, "fm_nol_o@m7.test")
        fac = _make_active_faculty(app, unit_id, "fm_nol_f@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, assign_mentor, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "NL Mentor Team", None, TeamCategory.OTHER, None, 5)
            with pytest.raises(TeamError, match="leader"):
                assign_mentor(other, team.id, unit_id, fac)


class TestTeamDiscovery:
    def test_discover_teams_in_unit(self, app):
        unit_id = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "disc_s@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, discover_teams
            from app.models.team import TeamCategory
            create_team(s_id, unit_id, "Disc Team A", None, TeamCategory.HACKATHON, None, 5)
            teams = discover_teams(s_id, unit_id)
            assert any(t.name == "Disc Team A" for t in teams)

    def test_discover_does_not_show_other_unit_teams(self, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        s_a = _make_active_student(app, unit_a, "disc_iso_a@m7.test")
        s_b = _make_active_student(app, unit_b, "disc_iso_b@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, discover_teams
            from app.models.team import TeamCategory
            create_team(s_b, unit_b, "Unit B Team", None, TeamCategory.OTHER, None, 5)
            teams = discover_teams(s_a, unit_a)
            assert all(t.unit_id == unit_a for t in teams)

    def test_discover_open_only_filter(self, app):
        unit_id = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "disc_open@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, update_team, discover_teams
            from app.models.team import TeamCategory, RecruitmentStatus
            team = create_team(s_id, unit_id, "Closed Team Disc", None, TeamCategory.OTHER, None, 5)
            update_team(s_id, team.id, unit_id, recruitment_status=RecruitmentStatus.CLOSED)
            open_teams = discover_teams(s_id, unit_id, open_only=True)
            assert all(t.recruitment_status == RecruitmentStatus.OPEN for t in open_teams)

    def test_discover_requires_unit_membership(self, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        s_b = _make_active_student(app, unit_b, "disc_nomem@m7.test")
        with app.app_context():
            from app.services.team_service import discover_teams, TeamError
            with pytest.raises(TeamError):
                discover_teams(s_b, unit_a)

    def test_discover_name_search(self, app):
        unit_id = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "disc_q@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, discover_teams
            from app.models.team import TeamCategory
            create_team(s_id, unit_id, "UniqueNameXYZ", None, TeamCategory.OTHER, None, 5)
            create_team(s_id, unit_id, "OtherTeam", None, TeamCategory.OTHER, None, 5)
            results = discover_teams(s_id, unit_id, q="UniqueNameXYZ", open_only=False)
            assert len(results) == 1
            assert results[0].name == "UniqueNameXYZ"


class TestCapacityEnforcement:
    def test_team_full_blocks_invite_and_join(self, app):
        """When a team reaches max_members, both new invites and join requests are blocked."""
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "cap_l@m7.test")
        m1 = _make_active_student(app, unit_id, "cap_m1@m7.test")
        m2 = _make_active_student(app, unit_id, "cap_m2@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, accept_invitation, submit_join_request, TeamError
            from app.models.team import TeamCategory
            # max=2 means leader + 1 more
            team = create_team(lid, unit_id, "Cap Team", None, TeamCategory.OTHER, None, 2)
            inv1 = send_invitation(lid, team.id, unit_id, m1)
            accept_invitation(m1, inv1.id, unit_id)
            # Team is now at max (2). Both invite and join request must be blocked.
            with pytest.raises(TeamError, match="full"):
                send_invitation(lid, team.id, unit_id, m2)
            with pytest.raises(TeamError, match="full"):
                submit_join_request(m2, team.id, unit_id)

    def test_cannot_invite_when_team_full(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "cap2_l@m7.test")
        m1 = _make_active_student(app, unit_id, "cap2_m1@m7.test")
        m2 = _make_active_student(app, unit_id, "cap2_m2@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, accept_invitation, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "Cap2 Team", None, TeamCategory.OTHER, None, 2)
            inv1 = send_invitation(lid, team.id, unit_id, m1)
            accept_invitation(m1, inv1.id, unit_id)
            # Can't invite m2 — team is full
            with pytest.raises(TeamError, match="full"):
                send_invitation(lid, team.id, unit_id, m2)


class TestTeamRoutes:
    def test_unauthenticated_redirects_to_login(self, client, app):
        unit_id = _make_institution(app)
        r = client.get(f"/teams/{unit_id}/")
        assert r.status_code in (302, 401)

    def test_outside_unit_gets_403(self, client, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        _make_active_student(app, unit_a, "rt_403@m7.test")
        _login(client, "rt_403@m7.test")
        r = client.get(f"/teams/{unit_b}/")
        assert r.status_code == 403

    def test_dashboard_renders_for_authenticated_student(self, client, app):
        unit_id = _make_institution(app)
        _make_active_student(app, unit_id, "rt_dash@m7.test")
        _login(client, "rt_dash@m7.test")
        r = client.get(f"/teams/{unit_id}/")
        assert r.status_code == 200

    def test_discover_renders(self, client, app):
        unit_id = _make_institution(app)
        _make_active_student(app, unit_id, "rt_disc@m7.test")
        _login(client, "rt_disc@m7.test")
        r = client.get(f"/teams/{unit_id}/discover")
        assert r.status_code == 200

    def test_create_form_renders_for_student(self, client, app):
        unit_id = _make_institution(app)
        _make_active_student(app, unit_id, "rt_create@m7.test")
        _login(client, "rt_create@m7.test")
        r = client.get(f"/teams/{unit_id}/create")
        assert r.status_code == 200

    def test_create_form_post_creates_team(self, client, app):
        unit_id = _make_institution(app)
        _make_active_student(app, unit_id, "rt_post@m7.test")
        _login(client, "rt_post@m7.test")
        r = client.get(f"/teams/{unit_id}/create")
        csrf = _get_csrf(r.data)
        r2 = client.post(f"/teams/{unit_id}/create", data={
            "name": "Route Test Team",
            "description": "Created via route",
            "category": "HACKATHON",
            "skills_required": "Flask",
            "max_members": "8",
            "csrf_token": csrf,
        })
        assert r2.status_code in (200, 302)
        with app.app_context():
            from app.models.team import Team
            team = Team.query.filter_by(unit_id=unit_id, name="Route Test Team").first()
            assert team is not None

    def test_team_detail_renders(self, client, app):
        unit_id = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "rt_detail@m7.test")
        with app.app_context():
            from app.services.team_service import create_team
            from app.models.team import TeamCategory
            team = create_team(s_id, unit_id, "Detail Route Team", None, TeamCategory.OTHER, None, 5)
            team_id = team.id
        _login(client, "rt_detail@m7.test")
        r = client.get(f"/teams/{unit_id}/{team_id}")
        assert r.status_code == 200
        assert b"Detail Route Team" in r.data

    def test_join_request_route_post(self, client, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "rt_jr_l@m7.test")
        req_user = _make_active_student(app, unit_id, "rt_jr_r@m7.test")
        with app.app_context():
            from app.services.team_service import create_team
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "JR Route Team", None, TeamCategory.OTHER, None, 5)
            team_id = team.id
        _login(client, "rt_jr_r@m7.test")
        r = client.get(f"/teams/{unit_id}/{team_id}")
        csrf = _get_csrf(r.data)
        r2 = client.post(f"/teams/{unit_id}/{team_id}/join", data={
            "message": "Please let me join",
            "csrf_token": csrf,
        })
        assert r2.status_code in (200, 302)
        with app.app_context():
            from app.models.team import TeamJoinRequest, JoinRequestStatus
            jreq = TeamJoinRequest.query.filter_by(team_id=team_id, status=JoinRequestStatus.PENDING).first()
            assert jreq is not None

    def test_cross_unit_team_detail_blocked(self, client, app):
        unit_a = _make_institution(app)
        unit_b = _make_institution(app)
        s_a = _make_active_student(app, unit_a, "rt_cross_a@m7.test")
        s_b = _make_active_student(app, unit_b, "rt_cross_b@m7.test")
        with app.app_context():
            from app.services.team_service import create_team
            from app.models.team import TeamCategory
            team = create_team(s_b, unit_b, "Cross Unit Team", None, TeamCategory.OTHER, None, 5)
            team_id = team.id
        _login(client, "rt_cross_a@m7.test")
        # Accessing unit_b team via unit_a URL should fail (403 or redirect)
        r = client.get(f"/teams/{unit_a}/{team_id}")
        assert r.status_code in (302, 403, 404)

    def test_faculty_can_view_team_detail(self, client, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "rt_fac_view_l@m7.test")
        fac = _make_active_faculty(app, unit_id, "rt_fac_view_f@m7.test")
        with app.app_context():
            from app.services.team_service import create_team
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "Faculty View Team", None, TeamCategory.OTHER, None, 5)
            team_id = team.id
        _login(client, "rt_fac_view_f@m7.test")
        r = client.get(f"/teams/{unit_id}/{team_id}")
        assert r.status_code == 200


class TestNotificationsForTeamEvents:
    def test_invitation_creates_notification(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "notif_inv_l@m7.test")
        iid = _make_active_student(app, unit_id, "notif_inv_i@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation
            from app.models.team import TeamCategory
            from app.models.social import Notification, NotifType
            team = create_team(lid, unit_id, "Notif Inv Team", None, TeamCategory.OTHER, None, 5)
            send_invitation(lid, team.id, unit_id, iid)
            notif = Notification.query.filter_by(
                recipient_id=iid, notif_type=NotifType.TEAM_INVITATION
            ).first()
            assert notif is not None

    def test_join_request_creates_notification_for_leader(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "notif_jr_l@m7.test")
        req_u = _make_active_student(app, unit_id, "notif_jr_r@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, submit_join_request
            from app.models.team import TeamCategory
            from app.models.social import Notification, NotifType
            team = create_team(lid, unit_id, "Notif JR Team", None, TeamCategory.OTHER, None, 5)
            submit_join_request(req_u, team.id, unit_id)
            notif = Notification.query.filter_by(
                recipient_id=lid, notif_type=NotifType.TEAM_JOIN_REQUEST
            ).first()
            assert notif is not None

    def test_mentor_assignment_creates_notification(self, app):
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "notif_men_l@m7.test")
        fac = _make_active_faculty(app, unit_id, "notif_men_f@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, assign_mentor
            from app.models.team import TeamCategory
            from app.models.social import Notification, NotifType
            team = create_team(lid, unit_id, "Notif Mentor Team", None, TeamCategory.OTHER, None, 5)
            assign_mentor(lid, team.id, unit_id, fac)
            notif = Notification.query.filter_by(
                recipient_id=fac, notif_type=NotifType.TEAM_MENTOR_ASSIGNED
            ).first()
            assert notif is not None


class TestM7RegressionSmoke:
    """Smoke tests verifying M1–M6 functionality still works."""

    def test_landing_page_still_renders(self, client, app):
        r = client.get("/")
        assert r.status_code == 200

    def test_login_page_renders(self, client, app):
        r = client.get("/auth/login")
        assert r.status_code == 200

    def test_admin_dashboard_requires_session(self, client, app):
        r = client.get("/admin/")
        assert r.status_code in (302, 403)

    def test_m6_connection_service_importable(self, app):
        with app.app_context():
            from app.services.connection_service import send_connection_request
            assert send_connection_request is not None

    def test_notifications_route_requires_auth(self, client, app):
        r = client.get("/notifications/")
        assert r.status_code in (302, 401)


class TestM7ReviewCorrections:
    """
    Targeted regression tests for the four M7 review corrections.

    1. Active STUDENT/FACULTY-only viewer restriction (not PLATFORM_ADMIN).
    2. URL team_id mismatch for invitation/join-request routes → 404.
    3. Last-leader departure closes the team rather than leaving an orphan.
    4. Normal leader-with-members departure is still blocked (transfer required).
    """

    # ── Correction 1: viewer role restriction ─────────────────────────────────

    def test_platform_admin_cannot_discover_teams(self, app):
        """
        A PLATFORM_ADMIN who holds no STUDENT or FACULTY role in the unit
        must not be able to discover campus teams.
        """
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "rc1_lid@m7.test")
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.models.rbac import Role, RoleAppointment, AppointmentStatus
            from app.services.auth_service import _hash_password
            from app.services.team_service import create_team, discover_teams, TeamError
            from app.models.team import TeamCategory
            import datetime

            # Create a PLATFORM_ADMIN with NO unit appointment
            pa_id = str(uuid.uuid4())
            _db.session.add(User(
                id=pa_id, email="rc1_pa@m7.test",
                account_status=AccountStatus.ACTIVE,
                password_hash=_hash_password("TestPassword1!"),
            ))
            _db.session.flush()
            role = _db.session.query(Role).filter_by(name="PLATFORM_ADMIN").first()
            # PLATFORM_ADMIN appointment has no unit_id (platform-scoped)
            _db.session.add(RoleAppointment(
                id=str(uuid.uuid4()), user_id=pa_id, role_id=role.id,
                unit_id=None,   # platform-scoped
                status=AppointmentStatus.ACTIVE,
                appointed_by=pa_id,
                effective_from=datetime.datetime.now(datetime.timezone.utc),
            ))
            _db.session.commit()

            create_team(lid, unit_id, "RC1 Team", None, TeamCategory.OTHER, None, 5)

            # PLATFORM_ADMIN (no unit appointment) must be denied
            with pytest.raises(TeamError, match="student or faculty"):
                discover_teams(pa_id, unit_id)

    def test_student_can_still_discover_teams(self, app):
        """Regression: verified students retain discovery access after the fix."""
        unit_id = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "rc1_stu@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, discover_teams
            from app.models.team import TeamCategory
            create_team(s_id, unit_id, "RC1 Stu Team", None, TeamCategory.OTHER, None, 5)
            teams = discover_teams(s_id, unit_id)
            assert any(t.name == "RC1 Stu Team" for t in teams)

    def test_faculty_can_still_discover_teams(self, app):
        """Regression: verified faculty retain discovery access after the fix."""
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "rc1_fl@m7.test")
        fac = _make_active_faculty(app, unit_id, "rc1_ff@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, discover_teams
            from app.models.team import TeamCategory
            create_team(lid, unit_id, "RC1 Fac Disc Team", None, TeamCategory.OTHER, None, 5)
            teams = discover_teams(fac, unit_id)
            assert any(t.name == "RC1 Fac Disc Team" for t in teams)

    # ── Correction 2: URL team_id ownership mismatch ─────────────────────────

    def test_invitation_accept_wrong_team_id_returns_404(self, client, app):
        """
        Posting to /teams/<unit_id>/<wrong_team_id>/invitation/<inv_id>/accept
        where the invitation belongs to a different team must return 404.
        """
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "rc2_inv_l@m7.test")
        inv_target = _make_active_student(app, unit_id, "rc2_inv_i@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation
            from app.models.team import TeamCategory
            # Team A — invitation is for this team
            team_a = create_team(lid, unit_id, "RC2 Team A", None, TeamCategory.OTHER, None, 5)
            # Team B — will be used as the wrong team_id in the URL
            team_b = create_team(lid, unit_id, "RC2 Team B", None, TeamCategory.OTHER, None, 5)
            inv = send_invitation(lid, team_a.id, unit_id, inv_target)
            inv_id = inv.id
            team_a_id = team_a.id
            team_b_id = team_b.id

        _login(client, "rc2_inv_i@m7.test")
        # Get CSRF from team_b's detail page
        r = client.get(f"/teams/{unit_id}/{team_b_id}")
        csrf = _get_csrf(r.data)
        # Submit accept against WRONG team (team_b) with invitation that belongs to team_a
        r2 = client.post(
            f"/teams/{unit_id}/{team_b_id}/invitation/{inv_id}/accept",
            data={"csrf_token": csrf},
        )
        assert r2.status_code == 404

        # Verify the invitation was NOT accepted (still PENDING)
        with app.app_context():
            from app.models.team import TeamInvitation, InvitationStatus
            inv_db = _db.session.get(TeamInvitation, inv_id)
            assert inv_db.status == InvitationStatus.PENDING

    def test_join_request_approve_wrong_team_id_returns_404(self, client, app):
        """
        Posting to /teams/<unit_id>/<wrong_team_id>/request/<req_id>/approve
        where the request belongs to a different team must return 404.
        """
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "rc2_jr_l@m7.test")
        req_user = _make_active_student(app, unit_id, "rc2_jr_r@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, submit_join_request
            from app.models.team import TeamCategory
            team_a = create_team(lid, unit_id, "RC2 JR Team A", None, TeamCategory.OTHER, None, 5)
            team_b = create_team(lid, unit_id, "RC2 JR Team B", None, TeamCategory.OTHER, None, 5)
            jreq = submit_join_request(req_user, team_a.id, unit_id)
            req_id = jreq.id
            team_b_id = team_b.id

        _login(client, "rc2_jr_l@m7.test")
        r = client.get(f"/teams/{unit_id}/{team_b_id}")
        csrf = _get_csrf(r.data)
        r2 = client.post(
            f"/teams/{unit_id}/{team_b_id}/request/{req_id}/approve",
            data={"csrf_token": csrf},
        )
        assert r2.status_code == 404

        # Verify the join request was NOT approved
        with app.app_context():
            from app.models.team import TeamJoinRequest, JoinRequestStatus
            jreq_db = _db.session.get(TeamJoinRequest, req_id)
            assert jreq_db.status == JoinRequestStatus.PENDING

    # ── Correction 3: last-leader departure ───────────────────────────────────

    def test_sole_leader_leaving_closes_team(self, app):
        """
        When the sole remaining member (who is also the leader) calls leave_team,
        the team must be closed (recruitment_status = CLOSED) rather than leaving
        an orphaned team.  The team row must still exist for historical integrity.
        """
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "rc3_sole_l@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, leave_team
            from app.models.team import TeamCategory, Team, RecruitmentStatus
            team = create_team(lid, unit_id, "RC3 Sole Leader Team", None, TeamCategory.OTHER, None, 5)
            team_id = team.id

            closed = leave_team(lid, team_id, unit_id)

            # Return value must be True (team was closed)
            assert closed is True

            # Team row must still exist (not deleted)
            team_db = _db.session.get(Team, team_id)
            assert team_db is not None

            # Recruitment must be CLOSED
            assert team_db.recruitment_status == RecruitmentStatus.CLOSED

            # Leader's member row must be gone
            from app.models.team import TeamMember
            m = TeamMember.query.filter_by(team_id=team_id, user_id=lid).first()
            assert m is None

    def test_leader_with_members_still_blocked_from_leaving(self, app):
        """
        Regression: a leader with other members must still be required to
        transfer leadership before leaving.
        """
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "rc3_bl_l@m7.test")
        mem = _make_active_student(app, unit_id, "rc3_bl_m@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, accept_invitation, leave_team, TeamError
            from app.models.team import TeamCategory
            team = create_team(lid, unit_id, "RC3 Blocked Leave Team", None, TeamCategory.OTHER, None, 5)
            inv = send_invitation(lid, team.id, unit_id, mem)
            accept_invitation(mem, inv.id, unit_id)
            with pytest.raises(TeamError, match="Transfer"):
                leave_team(lid, team.id, unit_id)

    def test_normal_member_leave_returns_false(self, app):
        """
        Regression: a normal (non-leader) member leaving must return False
        and not close the team.
        """
        unit_id = _make_institution(app)
        lid = _make_active_student(app, unit_id, "rc3_nm_l@m7.test")
        mem = _make_active_student(app, unit_id, "rc3_nm_m@m7.test")
        with app.app_context():
            from app.services.team_service import create_team, send_invitation, accept_invitation, leave_team
            from app.models.team import TeamCategory, RecruitmentStatus
            team = create_team(lid, unit_id, "RC3 Normal Leave Team", None, TeamCategory.OTHER, None, 5)
            inv = send_invitation(lid, team.id, unit_id, mem)
            accept_invitation(mem, inv.id, unit_id)
            result = leave_team(mem, team.id, unit_id)
            assert result is False
            # Team should still be OPEN
            _db.session.refresh(team)
            assert team.recruitment_status == RecruitmentStatus.OPEN
