"""
CampusConnect — tests/test_team_live_update.py

Focused regression suite for the Teams live-update polling endpoints.

GET /teams/<unit_id>/poll-dashboard
GET /teams/<unit_id>/<team_id>/poll-state

T1  — poll-dashboard returns JSON with a 'token' key.
T2  — poll-dashboard token changes after a new invitation is added.
T3  — poll-dashboard returns 401/redirect for unauthenticated requests.
T4  — poll-dashboard returns 403 for a user not in the unit.
T5  — poll-state returns JSON with a 'token' key for a valid team.
T6  — poll-state token changes after a new member is added.
T7  — poll-state token changes after a pending join request is added.
T8  — poll-state returns 404 JSON {error: 'deleted'} for a deleted team.
T9  — poll-state returns 403 for a user not in the unit.
T10 — poll-state returns 401/redirect for unauthenticated requests.
"""

from __future__ import annotations

import datetime
import json
import uuid

import pytest

from app import create_app
from app.extensions import db as _db


# ── Fixtures ───────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    application = create_app("testing")
    with application.app_context():
        _db.create_all()
        _seed_roles(_db.session)
    yield application
    with application.app_context():
        _db.drop_all()


@pytest.fixture
def client(app):
    with app.test_client() as c:
        yield c


# ── Helpers ────────────────────────────────────────────────────────────────────

def _uid():
    return str(uuid.uuid4())


def _seed_roles(session):
    from app.models.rbac import Role
    for name in ("STUDENT", "FACULTY", "PLATFORM_ADMIN", "PRINCIPAL", "HOD"):
        if not session.query(Role).filter_by(name=name).first():
            session.add(Role(id=_uid(), name=name, description=name))
    session.commit()


def _make_unit(session):
    from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
    inst = Institution(id=_uid(), name=f"LU-{_uid()[:6]}", status=InstitutionStatus.ACTIVE)
    session.add(inst)
    session.flush()
    unit = InstitutionalUnit(
        id=_uid(), institution_id=inst.id,
        name=f"LU-Campus-{_uid()[:6]}", academic_calendar_start_month=6,
    )
    session.add(unit)
    session.flush()
    return unit.id


def _make_student(session, unit_id, display_name=None):
    from app.models.user import User, AccountStatus
    from app.models.rbac import Role, RoleAppointment, AppointmentStatus
    from app.models.profile import StudentProfile
    uid = _uid()
    session.add(User(
        id=uid, email=f"lu-{uid[:8]}@lu.test",
        account_status=AccountStatus.ACTIVE, password_hash="x",
    ))
    session.flush()
    role = session.query(Role).filter_by(name="STUDENT").first()
    session.add(RoleAppointment(
        id=_uid(), user_id=uid, role_id=role.id, unit_id=unit_id,
        status=AppointmentStatus.ACTIVE, appointed_by=uid,
        effective_from=datetime.datetime.now(datetime.timezone.utc),
    ))
    session.add(StudentProfile(
        id=_uid(), user_id=uid, unit_id=unit_id,
        display_name=display_name or f"LU-{uid[:6]}", profile_complete=True,
    ))
    session.flush()
    return uid


def _make_team(session, leader_id, unit_id):
    from app.models.team import Team, TeamMember, TeamMemberRole, RecruitmentStatus, TeamCategory
    team = Team(
        id=_uid(), unit_id=unit_id, name=f"LU-Team-{_uid()[:6]}",
        recruitment_status=RecruitmentStatus.OPEN,
        category=TeamCategory.OTHER, max_members=10, is_deleted=False,
    )
    session.add(team)
    session.flush()
    session.add(TeamMember(
        id=_uid(), team_id=team.id, user_id=leader_id, role=TeamMemberRole.LEADER,
    ))
    session.flush()
    return team.id


def _login(client, user_id):
    with client.session_transaction() as s:
        s["_user_id"] = user_id
        s["_fresh"] = True


# ── Tests: poll-dashboard ──────────────────────────────────────────────────────

class TestPollDashboard:

    def test_t1_returns_token(self, app, client):
        """T1 — poll-dashboard returns JSON with a 'token' key."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            _db.session.commit()

        _login(client, user)
        r = client.get(f"/teams/{uid}/poll-dashboard")
        assert r.status_code == 200
        data = json.loads(r.data)
        assert "token" in data, f"Expected 'token' key, got: {data}"
        assert isinstance(data["token"], str)

    def test_t2_token_changes_after_new_invitation(self, app, client):
        """T2 — Token changes after a pending invitation is added for the user."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

        _login(client, user)
        r1 = client.get(f"/teams/{uid}/poll-dashboard")
        token_before = json.loads(r1.data)["token"]

        # Add a pending invitation directly
        with app.app_context():
            from app.models.team import TeamInvitation, InvitationStatus
            _db.session.add(TeamInvitation(
                id=_uid(), team_id=team_id, inviter_id=leader,
                invitee_id=user, status=InvitationStatus.PENDING,
            ))
            _db.session.commit()

        r2 = client.get(f"/teams/{uid}/poll-dashboard")
        token_after = json.loads(r2.data)["token"]
        assert token_before != token_after, (
            "Token must change when a new pending invitation is added"
        )

    def test_t3_unauthenticated_redirected(self, app):
        """T3 — Unauthenticated request gets redirected (not 200)."""
        with app.app_context():
            uid = _make_unit(_db.session)
            _db.session.commit()

        with app.test_client() as anon:
            r = anon.get(f"/teams/{uid}/poll-dashboard")
            assert r.status_code in (302, 401)

    def test_t4_non_unit_member_gets_403(self, app, client):
        """T4 — A user not in the unit gets 403."""
        with app.app_context():
            uid_a = _make_unit(_db.session)
            uid_b = _make_unit(_db.session)
            outsider = _make_student(_db.session, uid_b)
            _db.session.commit()

        _login(client, outsider)
        r = client.get(f"/teams/{uid_a}/poll-dashboard")
        assert r.status_code == 403


# ── Tests: poll-state ─────────────────────────────────────────────────────────

class TestPollTeamState:

    def test_t5_returns_token(self, app, client):
        """T5 — poll-state returns JSON with a 'token' key for a valid team."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

        _login(client, leader)
        r = client.get(f"/teams/{uid}/{team_id}/poll-state")
        assert r.status_code == 200
        data = json.loads(r.data)
        assert "token" in data, f"Expected 'token' key, got: {data}"
        assert isinstance(data["token"], str)

    def test_t6_token_changes_after_member_added(self, app, client):
        """T6 — Token changes after a new member is added to the team."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            new_member = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

        _login(client, leader)
        r1 = client.get(f"/teams/{uid}/{team_id}/poll-state")
        token_before = json.loads(r1.data)["token"]

        with app.app_context():
            from app.models.team import TeamMember, TeamMemberRole
            _db.session.add(TeamMember(
                id=_uid(), team_id=team_id, user_id=new_member,
                role=TeamMemberRole.MEMBER,
            ))
            _db.session.commit()

        r2 = client.get(f"/teams/{uid}/{team_id}/poll-state")
        token_after = json.loads(r2.data)["token"]
        assert token_before != token_after, (
            "Token must change when a new member is added"
        )

    def test_t7_token_changes_after_join_request(self, app, client):
        """T7 — Token changes after a new pending join request is submitted."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            requester = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

        _login(client, leader)
        r1 = client.get(f"/teams/{uid}/{team_id}/poll-state")
        token_before = json.loads(r1.data)["token"]

        with app.app_context():
            from app.models.team import TeamJoinRequest, JoinRequestStatus
            _db.session.add(TeamJoinRequest(
                id=_uid(), team_id=team_id, requester_id=requester,
                status=JoinRequestStatus.PENDING,
            ))
            _db.session.commit()

        r2 = client.get(f"/teams/{uid}/{team_id}/poll-state")
        token_after = json.loads(r2.data)["token"]
        assert token_before != token_after, (
            "Token must change when a new join request is added"
        )

    def test_t8_deleted_team_returns_404(self, app, client):
        """T8 — Deleted team returns 404 JSON {error: 'deleted'}."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()
            # Soft-delete the team
            from app.models.team import Team
            _db.session.get(Team, team_id).is_deleted = True
            _db.session.commit()

        _login(client, leader)
        r = client.get(f"/teams/{uid}/{team_id}/poll-state")
        assert r.status_code == 404
        data = json.loads(r.data)
        assert data.get("error") == "deleted", f"Expected error=deleted, got: {data}"

    def test_t9_non_unit_member_gets_403(self, app, client):
        """T9 — A user not in the unit gets 403."""
        with app.app_context():
            uid_a = _make_unit(_db.session)
            uid_b = _make_unit(_db.session)
            leader = _make_student(_db.session, uid_a)
            team_id = _make_team(_db.session, leader, uid_a)
            outsider = _make_student(_db.session, uid_b)
            _db.session.commit()

        _login(client, outsider)
        r = client.get(f"/teams/{uid_a}/{team_id}/poll-state")
        assert r.status_code == 403

    def test_t10_unauthenticated_redirected(self, app):
        """T10 — Unauthenticated request gets redirected (not 200)."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

        with app.test_client() as anon:
            r = anon.get(f"/teams/{uid}/{team_id}/poll-state")
            assert r.status_code in (302, 401)
