"""
CampusConnect — tests/test_teams.py

Focused regression suite for the Teams feature.

Part A — Authorization
  1. Only the current leader can edit team settings.
  2. Ordinary member cannot edit.
  3. Non-member (but unit member) cannot edit.
  4. Former leader (after transfer) cannot edit.
  5. Non-leader cannot send invitations.
  6. Non-leader cannot approve join requests.
  7. Non-leader cannot reject join requests.
  8. Non-leader cannot remove members.
  9. Non-leader cannot transfer leadership.

Part A — Discovery
  10. Leaderless zero-member team hidden from discover_teams (open_only=True).
  11. Leaderless zero-member team hidden from discover_teams (open_only=False) — was
      the reported bug; now fixed by the has_member EXISTS filter.
  12. Intentionally CLOSED team with active members NOT hidden when open_only=False.

Part B — Delete Team
  13. Leader (sole member) can delete their own team.
  14. Non-leader cannot delete.
  15. Non-member cannot delete.
  16. Leader with other members present cannot delete.
  17. Already-deleted team raises TeamError on delete attempt.
  18. Deleted team absent from discover_teams.
  19. Deleted team absent from get_my_teams.
  20. Deleted team absent from get_my_invitations.
  21. Deleted team absent from get_my_join_requests.
  22. get_team raises TeamError for deleted team.
  23. Leave team (sole leader path) still archives without deletion.
  24. HTTP POST /delete route: authorized deletion redirects to dashboard.
  25. HTTP POST /delete route: unauthorized attempt flashes error.
"""

from __future__ import annotations

import datetime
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
    inst = Institution(id=_uid(), name=f"TM-{_uid()[:6]}", status=InstitutionStatus.ACTIVE)
    session.add(inst)
    session.flush()
    unit = InstitutionalUnit(
        id=_uid(), institution_id=inst.id,
        name=f"TM-Campus-{_uid()[:6]}", academic_calendar_start_month=6,
    )
    session.add(unit)
    session.flush()
    return unit.id


def _make_student(session, unit_id):
    from app.models.user import User, AccountStatus
    from app.models.rbac import Role, RoleAppointment, AppointmentStatus
    from app.models.profile import StudentProfile
    uid = _uid()
    session.add(User(
        id=uid, email=f"tm-{uid[:8]}@tm.test",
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
        display_name=f"TM-{uid[:6]}", profile_complete=True,
    ))
    session.flush()
    return uid


def _make_team(session, creator_id, unit_id):
    """Create team and add creator as LEADER directly (bypasses service for speed)."""
    from app.models.team import Team, TeamMember, TeamMemberRole, RecruitmentStatus, TeamCategory
    team = Team(
        id=_uid(), unit_id=unit_id, name=f"Team-{_uid()[:6]}",
        recruitment_status=RecruitmentStatus.OPEN,
        category=TeamCategory.OTHER, max_members=10, is_deleted=False,
    )
    session.add(team)
    session.flush()
    session.add(TeamMember(
        id=_uid(), team_id=team.id, user_id=creator_id,
        role=TeamMemberRole.LEADER,
    ))
    session.flush()
    return team.id


def _add_member(session, team_id, user_id):
    from app.models.team import TeamMember, TeamMemberRole
    session.add(TeamMember(
        id=_uid(), team_id=team_id, user_id=user_id,
        role=TeamMemberRole.MEMBER,
    ))
    session.flush()


def _login(client, user_id):
    with client.session_transaction() as s:
        s["_user_id"] = user_id
        s["_fresh"] = True


# ══════════════════════════════════════════════════════════════════════════════
# Part A — Authorization
# ══════════════════════════════════════════════════════════════════════════════

class TestTeamEditAuthorization:

    def test_leader_can_edit_team(self, app):
        """Service: leader successfully updates the team name."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

            from app.services import team_service as ts
            ts.update_team(leader, team_id, uid, name="NewName")

            from app.models.team import Team
            assert _db.session.get(Team, team_id).name == "NewName"

    def test_ordinary_member_cannot_edit_team(self, app):
        """Service: regular member receives TeamError on update attempt."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            member = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, member)
            _db.session.commit()

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="Only the team leader"):
                ts.update_team(member, team_id, uid, name="Hacked")

    def test_non_member_cannot_edit_team(self, app):
        """Service: unit member who is not on the team cannot update settings."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            outsider = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="Only the team leader"):
                ts.update_team(outsider, team_id, uid, name="Hacked")

    def test_former_leader_cannot_edit_after_transfer(self, app):
        """Service: after leadership transfer the previous leader is blocked."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            new_leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, new_leader)
            _db.session.commit()

            from app.services import team_service as ts
            ts.transfer_leadership(leader, team_id, uid, new_leader)

            with pytest.raises(ts.TeamError, match="Only the team leader"):
                ts.update_team(leader, team_id, uid, name="Hacked")

    def test_non_leader_cannot_send_invitation(self, app):
        """Service: regular member cannot send invitations."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            member = _make_student(_db.session, uid)
            invitee = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, member)
            _db.session.commit()

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="Only the team leader"):
                ts.send_invitation(member, team_id, uid, invitee)

    def test_non_leader_cannot_approve_join_request(self, app):
        """Service: regular member cannot approve a pending join request."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            member = _make_student(_db.session, uid)
            requester = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, member)
            from app.models.team import TeamJoinRequest, JoinRequestStatus
            jreq = TeamJoinRequest(
                id=_uid(), team_id=team_id, requester_id=requester,
                status=JoinRequestStatus.PENDING,
            )
            _db.session.add(jreq)
            _db.session.commit()
            jreq_id = jreq.id

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="Only the team leader"):
                ts.approve_join_request(member, jreq_id, uid)

    def test_non_leader_cannot_reject_join_request(self, app):
        """Service: regular member cannot reject a pending join request."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            member = _make_student(_db.session, uid)
            requester = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, member)
            from app.models.team import TeamJoinRequest, JoinRequestStatus
            jreq = TeamJoinRequest(
                id=_uid(), team_id=team_id, requester_id=requester,
                status=JoinRequestStatus.PENDING,
            )
            _db.session.add(jreq)
            _db.session.commit()
            jreq_id = jreq.id

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="Only the team leader"):
                ts.reject_join_request(member, jreq_id, uid)

    def test_non_leader_cannot_remove_member(self, app):
        """Service: regular member cannot remove another member."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            member_a = _make_student(_db.session, uid)
            member_b = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, member_a)
            _add_member(_db.session, team_id, member_b)
            _db.session.commit()

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="Only the team leader"):
                ts.remove_member(member_a, team_id, uid, member_b)

    def test_non_leader_cannot_transfer_leadership(self, app):
        """Service: regular member cannot initiate a leadership transfer."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            member = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, member)
            _db.session.commit()

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="Only the team leader"):
                ts.transfer_leadership(member, team_id, uid, leader)


# ══════════════════════════════════════════════════════════════════════════════
# Part A — Discovery (leaderless / zero-member filter)
# ══════════════════════════════════════════════════════════════════════════════

class TestDiscoverTeams:

    def _make_viewer(self, session, unit_id):
        return _make_student(session, unit_id)

    def test_leaderless_team_hidden_open_only_true(self, app):
        """Leaderless zero-member team is not returned when open_only=True."""
        with app.app_context():
            uid = _make_unit(_db.session)
            viewer = self._make_viewer(_db.session, uid)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()
            # Sole leader leaves — team becomes CLOSED with 0 members
            from app.services import team_service as ts
            ts.leave_team(leader, team_id, uid)

            teams = ts.discover_teams(viewer, uid, open_only=True)
            assert all(t.id != team_id for t in teams), (
                "Leaderless zero-member team must not appear with open_only=True"
            )

    def test_leaderless_team_hidden_open_only_false(self, app):
        """
        Regression for reported bug: leaderless zero-member team must be hidden
        even when open_only=False (previously it was visible in this path).
        """
        with app.app_context():
            uid = _make_unit(_db.session)
            viewer = self._make_viewer(_db.session, uid)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()
            from app.services import team_service as ts
            ts.leave_team(leader, team_id, uid)

            teams = ts.discover_teams(viewer, uid, open_only=False)
            assert all(t.id != team_id for t in teams), (
                "Leaderless zero-member team must not appear even with open_only=False"
            )

    def test_closed_team_with_members_visible_open_only_false(self, app):
        """
        Intentionally CLOSED team that still has active members must remain
        visible when open_only=False.  This is not a leaderless ghost.
        """
        with app.app_context():
            uid = _make_unit(_db.session)
            viewer = self._make_viewer(_db.session, uid)
            leader = _make_student(_db.session, uid)
            member = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, member)
            from app.models.team import Team, RecruitmentStatus
            _db.session.get(Team, team_id).recruitment_status = RecruitmentStatus.CLOSED
            _db.session.commit()

            from app.services import team_service as ts
            teams = ts.discover_teams(viewer, uid, open_only=False)
            assert any(t.id == team_id for t in teams), (
                "Intentionally closed team with members must still appear with open_only=False"
            )

    def test_open_team_with_members_visible(self, app):
        """Standard open team with members appears in discovery."""
        with app.app_context():
            uid = _make_unit(_db.session)
            viewer = self._make_viewer(_db.session, uid)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

            from app.services import team_service as ts
            teams = ts.discover_teams(viewer, uid, open_only=True)
            assert any(t.id == team_id for t in teams)


# ══════════════════════════════════════════════════════════════════════════════
# Part B — Delete Team (service layer)
# ══════════════════════════════════════════════════════════════════════════════

class TestDeleteTeamService:

    def test_leader_sole_member_can_delete(self, app):
        """Leader who is the only member can soft-delete the team."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            from app.models.team import Team
            team = _db.session.get(Team, team_id)
            assert team.is_deleted is True
            assert team.recruitment_status.value == "CLOSED"

    def test_leader_can_delete_with_other_members(self, app):
        """Leader can soft-delete a team even when other members are present."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            member = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, member)
            _db.session.commit()

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            from app.models.team import Team
            team = _db.session.get(Team, team_id)
            assert team.is_deleted is True
            assert team.recruitment_status.value == "CLOSED"
            # TeamMember rows are preserved for audit
            from app.models.team import TeamMember
            count = TeamMember.query.filter_by(team_id=team_id).count()
            assert count == 2

    def test_non_leader_cannot_delete(self, app):
        """Regular member cannot delete the team."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            member = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, member)
            _db.session.commit()

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="Only the team leader"):
                ts.delete_team(member, team_id, uid)

    def test_non_member_cannot_delete(self, app):
        """Unit member who is not on the team cannot delete it."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            outsider = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="Only the team leader"):
                ts.delete_team(outsider, team_id, uid)

    def test_already_deleted_team_raises(self, app):
        """Attempting to delete an already-deleted team raises TeamError."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            with pytest.raises(ts.TeamError, match="Team not found"):
                ts.delete_team(leader, team_id, uid)


# ══════════════════════════════════════════════════════════════════════════════
# Part B — Deleted team exclusion from all listings
# ══════════════════════════════════════════════════════════════════════════════

class TestDeletedTeamExclusion:

    def test_deleted_team_absent_from_discover(self, app):
        """Soft-deleted team must not appear in discover_teams."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            viewer = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            for open_only in (True, False):
                teams = ts.discover_teams(viewer, uid, open_only=open_only)
                assert all(t.id != team_id for t in teams), (
                    f"Deleted team appeared in discover_teams(open_only={open_only})"
                )

    def test_deleted_team_absent_from_my_teams(self, app):
        """Soft-deleted team must not appear in get_my_teams for the former leader."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            teams = ts.get_my_teams(leader, uid)
            assert all(t.id != team_id for t in teams)

    def test_deleted_team_absent_from_my_invitations(self, app):
        """Pending invitations for a deleted team must not be returned."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            invitee = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            from app.models.team import TeamInvitation, InvitationStatus
            inv = TeamInvitation(
                id=_uid(), team_id=team_id, inviter_id=leader,
                invitee_id=invitee, status=InvitationStatus.PENDING,
            )
            _db.session.add(inv)
            _db.session.commit()

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            invitations = ts.get_my_invitations(invitee, uid)
            assert all(i.team_id != team_id for i in invitations)

    def test_deleted_team_absent_from_my_join_requests(self, app):
        """Pending join requests for a deleted team must not be returned."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            requester = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            from app.models.team import TeamJoinRequest, JoinRequestStatus
            jreq = TeamJoinRequest(
                id=_uid(), team_id=team_id, requester_id=requester,
                status=JoinRequestStatus.PENDING,
            )
            _db.session.add(jreq)
            _db.session.commit()

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            requests = ts.get_my_join_requests(requester, uid)
            assert all(r.team_id != team_id for r in requests)

    def test_get_team_raises_for_deleted_team(self, app):
        """get_team must raise TeamError for a soft-deleted team."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            viewer = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            with pytest.raises(ts.TeamError, match="Team not found"):
                ts.get_team(team_id, uid, viewer)

    def test_deleted_team_row_still_exists_in_db(self, app):
        """Soft delete must preserve the Team row (not hard delete it)."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            from app.models.team import Team
            team = _db.session.get(Team, team_id)
            assert team is not None, "Team row must be preserved after soft deletion"
            assert team.is_deleted is True


# ══════════════════════════════════════════════════════════════════════════════
# Part B — Leave team (sole-leader path) is unaffected
# ══════════════════════════════════════════════════════════════════════════════

class TestLeaveTeamUnchanged:

    def test_sole_leader_leave_archives_not_deletes(self, app):
        """
        A sole leader leaving sets CLOSED and removes their membership but
        leaves is_deleted=False.  Leave != Delete.
        """
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

            from app.services import team_service as ts
            closed = ts.leave_team(leader, team_id, uid)
            assert closed is True  # returns True for sole-leader exit

            from app.models.team import Team, RecruitmentStatus
            team = _db.session.get(Team, team_id)
            assert team.recruitment_status == RecruitmentStatus.CLOSED
            assert team.is_deleted is False, (
                "Leaving a team must not set is_deleted; only delete_team does"
            )


# ══════════════════════════════════════════════════════════════════════════════
# Part B — HTTP route integration
# ══════════════════════════════════════════════════════════════════════════════

class TestDeleteTeamRoute:

    def test_http_delete_authorized_redirects_to_dashboard(self, app, client):
        """POST /delete as sole leader → 302 to teams dashboard."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()
            _uid_val = uid
            _team_id = team_id
            _leader_id = leader

        _login(client, _leader_id)
        r = client.post(
            f"/teams/{_uid_val}/{_team_id}/delete",
            data={"csrf_token": "disabled-in-testing"},
            follow_redirects=False,
        )
        # Expect redirect to teams dashboard
        assert r.status_code == 302
        assert f"/teams/{_uid_val}/" in r.headers.get("Location", "")

        with app.app_context():
            from app.models.team import Team
            team = _db.session.get(Team, _team_id)
            assert team.is_deleted is True

    def test_http_delete_unauthorized_member_flashes_error(self, app, client):
        """POST /delete as a regular member → error flash, team not deleted."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            member = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, member)
            _db.session.commit()
            _uid_val = uid
            _team_id = team_id
            _member_id = member

        _login(client, _member_id)
        r = client.post(
            f"/teams/{_uid_val}/{_team_id}/delete",
            data={"csrf_token": "disabled-in-testing"},
            follow_redirects=True,
        )
        assert r.status_code == 200
        html = r.data.decode("utf-8", errors="replace")
        assert "Only the team leader" in html

        with app.app_context():
            from app.models.team import Team
            team = _db.session.get(Team, _team_id)
            assert team.is_deleted is False


# ══════════════════════════════════════════════════════════════════════════════
# Part B — Post-deletion access and action blocking
# ══════════════════════════════════════════════════════════════════════════════

class TestDeletedTeamAccessAndActions:
    """
    After a leader deletes a team:
      - Former members cannot access the team detail page (get_team raises).
      - Pending invitations cannot be accepted (accept_invitation raises).
      - Pending join requests cannot be approved (approve_join_request raises).
      - Team does not appear in discover, my_teams, invitations or join_requests.
    These tests cover deletion with other members still present (the new behaviour).
    """

    def test_former_member_cannot_access_deleted_team(self, app):
        """get_team raises TeamError for a former member after deletion."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            member = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, member)
            _db.session.commit()

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            # Both former leader and former member cannot access the team
            with pytest.raises(ts.TeamError, match="Team not found"):
                ts.get_team(team_id, uid, leader)

            with pytest.raises(ts.TeamError, match="Team not found"):
                ts.get_team(team_id, uid, member)

    def test_pending_invitation_cannot_be_accepted_after_deletion(self, app):
        """accept_invitation raises after the team is deleted."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            invitee = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            from app.models.team import TeamInvitation, InvitationStatus
            inv = TeamInvitation(
                id=_uid(), team_id=team_id, inviter_id=leader,
                invitee_id=invitee, status=InvitationStatus.PENDING,
            )
            _db.session.add(inv)
            _db.session.commit()
            inv_id = inv.id

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            # Invitation acceptance must fail — team no longer exists
            with pytest.raises(ts.TeamError):
                ts.accept_invitation(invitee, inv_id, uid)

    def test_pending_join_request_cannot_be_approved_after_deletion(self, app):
        """approve_join_request raises after the team is deleted."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            requester = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            from app.models.team import TeamJoinRequest, JoinRequestStatus
            jreq = TeamJoinRequest(
                id=_uid(), team_id=team_id, requester_id=requester,
                status=JoinRequestStatus.PENDING,
            )
            _db.session.add(jreq)
            _db.session.commit()
            jreq_id = jreq.id

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            # Approval must fail — team no longer exists
            with pytest.raises(ts.TeamError):
                ts.approve_join_request(leader, jreq_id, uid)

    def test_deleted_team_absent_from_all_listings_with_other_members(self, app):
        """
        After deleting a team that had multiple members, the team is absent
        from discover_teams, get_my_teams (for both leader and member),
        get_my_invitations and get_my_join_requests.
        """
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            member = _make_student(_db.session, uid)
            invitee = _make_student(_db.session, uid)
            requester = _make_student(_db.session, uid)
            viewer = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _add_member(_db.session, team_id, member)

            # Add a pending invitation for invitee
            from app.models.team import TeamInvitation, InvitationStatus, TeamJoinRequest, JoinRequestStatus
            _db.session.add(TeamInvitation(
                id=_uid(), team_id=team_id, inviter_id=leader,
                invitee_id=invitee, status=InvitationStatus.PENDING,
            ))
            # Add a pending join request from requester
            _db.session.add(TeamJoinRequest(
                id=_uid(), team_id=team_id, requester_id=requester,
                status=JoinRequestStatus.PENDING,
            ))
            _db.session.commit()

            from app.services import team_service as ts
            ts.delete_team(leader, team_id, uid)

            # discover_teams — both open_only values
            for open_only in (True, False):
                teams = ts.discover_teams(viewer, uid, open_only=open_only)
                assert all(t.id != team_id for t in teams), (
                    f"Deleted team appeared in discover_teams(open_only={open_only})"
                )

            # get_my_teams — former leader and former member
            assert all(t.id != team_id for t in ts.get_my_teams(leader, uid))
            assert all(t.id != team_id for t in ts.get_my_teams(member, uid))

            # get_my_invitations — pending invitation for invitee hidden
            assert all(i.team_id != team_id for i in ts.get_my_invitations(invitee, uid))

            # get_my_join_requests — pending request for requester hidden
            assert all(r.team_id != team_id for r in ts.get_my_join_requests(requester, uid))



# ══════════════════════════════════════════════════════════════════════════════
# Part C — Email-or-UUID invitation
# ══════════════════════════════════════════════════════════════════════════════

class TestInvitationEmailOrUuid:
    """send_invitation() accepts either a UUID or an email address."""

    def _setup(self, session):
        """Create a unit, a leader (with team) and an eligible invitee."""
        uid = _make_unit(session)
        leader = _make_student(session, uid)
        invitee = _make_student(session, uid)
        team_id = _make_team(session, leader, uid)
        # Retrieve the invitee's email from the User row
        from app.models.user import User
        invitee_email = session.get(User, invitee).email
        session.commit()
        return uid, leader, invitee, invitee_email, team_id

    def test_invite_by_uuid_succeeds(self, app):
        """Existing UUID path is unchanged and still works."""
        with app.app_context():
            uid, leader, invitee, _, team_id = self._setup(_db.session)

            from app.services import team_service as ts
            inv = ts.send_invitation(leader, team_id, uid, invitee)
            assert inv.invitee_id == invitee

    def test_invite_by_email_succeeds(self, app):
        """Leader can supply an email address instead of a UUID."""
        with app.app_context():
            uid, leader, invitee, invitee_email, team_id = self._setup(_db.session)

            from app.services import team_service as ts
            inv = ts.send_invitation(leader, team_id, uid, invitee_email)
            # Invitation must resolve to the correct user UUID
            assert inv.invitee_id == invitee

    def test_email_is_normalised(self, app):
        """Email with leading/trailing whitespace and mixed case is accepted."""
        with app.app_context():
            uid, leader, invitee, invitee_email, team_id = self._setup(_db.session)

            from app.services import team_service as ts
            # Uppercase + surrounding spaces
            messy_email = f"  {invitee_email.upper()}  "
            inv = ts.send_invitation(leader, team_id, uid, messy_email)
            assert inv.invitee_id == invitee

    def test_nonexistent_email_raises_clear_error(self, app):
        """An email address with no matching account raises a clear TeamError."""
        with app.app_context():
            uid, leader, _, _, team_id = self._setup(_db.session)

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="No user found with that email address"):
                ts.send_invitation(leader, team_id, uid, "nobody@nowhere.invalid")

    def test_account_without_student_appointment_rejected(self, app):
        """Email resolves to a real account but that user lacks a STUDENT appointment."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            # Create a user with no role appointment at all
            from app.models.user import User, AccountStatus
            non_student_id = _uid()
            non_student_email = f"nonstudent-{non_student_id[:8]}@ns.test"
            _db.session.add(User(
                id=non_student_id,
                email=non_student_email,
                account_status=AccountStatus.ACTIVE,
                password_hash="x",
            ))
            _db.session.commit()

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="does not have an active student role"):
                ts.send_invitation(leader, team_id, uid, non_student_email)

    def test_cross_unit_invitation_rejected(self, app):
        """Invitee in a different unit is rejected even when their email resolves."""
        with app.app_context():
            uid_a = _make_unit(_db.session)
            uid_b = _make_unit(_db.session)
            leader = _make_student(_db.session, uid_a)
            # invitee only has appointment in uid_b, not uid_a
            invitee = _make_student(_db.session, uid_b)
            team_id = _make_team(_db.session, leader, uid_a)
            from app.models.user import User
            invitee_email = _db.session.get(User, invitee).email
            _db.session.commit()

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="does not have an active student role"):
                ts.send_invitation(leader, team_id, uid_a, invitee_email)

    def test_self_invitation_still_blocked_via_email(self, app):
        """Leader cannot invite themselves even when supplying their own email."""
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            from app.models.user import User
            leader_email = _db.session.get(User, leader).email
            _db.session.commit()

            from app.services import team_service as ts
            with pytest.raises(ts.TeamError, match="Cannot invite yourself"):
                ts.send_invitation(leader, team_id, uid, leader_email)

    def test_display_name_is_not_accepted(self, app):
        """
        A display name (no "@") is treated as a UUID and fails eligibility —
        not as a name lookup.
        """
        with app.app_context():
            uid = _make_unit(_db.session)
            leader = _make_student(_db.session, uid)
            team_id = _make_team(_db.session, leader, uid)
            _db.session.commit()

            from app.services import team_service as ts
            # "Student Three" contains no "@" so it is treated as a UUID;
            # no such UUID exists → role appointment lookup returns None
            with pytest.raises(ts.TeamError):
                ts.send_invitation(leader, team_id, uid, "Student Three")
