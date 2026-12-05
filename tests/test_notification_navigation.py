"""
CampusConnect — tests/test_notification_navigation.py

Focused regression tests for the NEW_MESSAGE notification resolver fix.

Bug fixed: `_resolve_notification_url` for NEW_MESSAGE previously generated
`/messages/None/thread/<id>` when `conv.unit_id` was NULL, which always 403s.
It also lacked a membership guard, potentially generating URLs for conversations
the viewer is not part of.

Tests (T1–T8):
  T1  — NEW_MESSAGE with conv.unit_id = None → returns None (no broken URL)
  T2  — NEW_MESSAGE with valid conv.unit_id, user is a member → returns URL
  T3  — NEW_MESSAGE with valid conv.unit_id, user is NOT a member → returns None
  T4  — NEW_MESSAGE with target_id = None → returns None
  T5  — NEW_MESSAGE with non-existent conv UUID → returns None
  T6  — CONNECTION_REQUEST with user having active appointment → resolves URL
  T7  — CONNECTION_REQUEST with user having no active appointment → returns None
  T8  — Notification list page loads without 500 when mixed notification types exist
"""

from __future__ import annotations

import os
import uuid
import datetime

import pytest

from app.extensions import db as _db


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    os.environ["SECRET_KEY"] = "test-secret-notifnav"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-notifnav"
    from app import create_app
    application = create_app("testing")
    application.config["MAIL_SUPPRESS_SEND"] = True
    with application.app_context():
        _db.create_all()
    yield application


@pytest.fixture(scope="module")
def tc(app):
    with app.test_client() as c:
        yield c


# ── Helpers ───────────────────────────────────────────────────────────────────

def _ensure_roles(app):
    with app.app_context():
        from app.models.rbac import Role
        for name in ("STUDENT", "FACULTY", "HOD", "PRINCIPAL", "PLATFORM_ADMIN"):
            if not Role.query.filter_by(name=name).first():
                _db.session.add(Role(id=str(uuid.uuid4()), name=name))
        _db.session.commit()


def _make_institution(app, label: str = "") -> tuple[str, str]:
    """Return (unit_id, inst_id)."""
    with app.app_context():
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(
            id=inst_id,
            name=f"NN College {label} {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id,
            institution_id=inst_id,
            name=f"NN Unit {unit_id[:6]}",
        ))
        _db.session.commit()
        return unit_id, inst_id


def _make_active_student(app, unit_id: str, email: str) -> str:
    """Create an ACTIVE User + STUDENT RoleAppointment in unit_id. Returns user_id."""
    _ensure_roles(app)
    with app.app_context():
        _db.session.close()
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.services.auth_service import _hash_password
        now = datetime.datetime.now(datetime.timezone.utc)
        uid = str(uuid.uuid4())
        _db.session.add(User(
            id=uid,
            email=email,
            account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!"),
        ))
        _db.session.flush()
        role = _db.session.query(Role).filter_by(name="STUDENT").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()),
            user_id=uid,
            role_id=role.id,
            unit_id=unit_id,
            status=AppointmentStatus.ACTIVE,
            appointed_by=uid,
            effective_from=now,
        ))
        _db.session.commit()
        return uid


def _make_active_user_no_appointment(app, email: str) -> str:
    """Create an ACTIVE User with NO unit appointment. Returns user_id."""
    _ensure_roles(app)
    with app.app_context():
        _db.session.close()
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        uid = str(uuid.uuid4())
        _db.session.add(User(
            id=uid,
            email=email,
            account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!"),
        ))
        _db.session.commit()
        return uid


def _make_conversation_with_unit(app, user_a_id: str, user_b_id: str, unit_id: str) -> str:
    """Directly create a Conversation with a real unit_id; add both users as members."""
    with app.app_context():
        from app.models.social import Conversation, ConversationMember
        conv = Conversation(unit_id=unit_id, is_active=True)
        _db.session.add(conv)
        _db.session.flush()
        _db.session.add(ConversationMember(
            conversation_id=conv.id, user_id=user_a_id
        ))
        _db.session.add(ConversationMember(
            conversation_id=conv.id, user_id=user_b_id
        ))
        _db.session.commit()
        return conv.id


def _make_conversation_null_unit(app, user_a_id: str, user_b_id: str) -> str:
    """Directly create a Conversation with unit_id=NULL; add both users as members."""
    with app.app_context():
        from app.models.social import Conversation, ConversationMember
        conv = Conversation(unit_id=None, is_active=True)
        _db.session.add(conv)
        _db.session.flush()
        _db.session.add(ConversationMember(
            conversation_id=conv.id, user_id=user_a_id
        ))
        _db.session.add(ConversationMember(
            conversation_id=conv.id, user_id=user_b_id
        ))
        _db.session.commit()
        return conv.id


def _make_notif_obj(notif_type, target_id=None):
    """Return a lightweight namespace mimicking a Notification ORM row."""
    from types import SimpleNamespace
    return SimpleNamespace(
        id=str(uuid.uuid4()),
        notif_type=notif_type,
        target_id=target_id,
    )


def _login(tc, email: str):
    import re
    tc.delete_cookie("session")
    r = tc.get("/auth/login")
    m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', r.data)
    if not m:
        m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', r.data)
    csrf = m.group(1).decode() if m else ""
    tc.post("/auth/login", data={
        "email": email, "password": "TestPassword1!", "csrf_token": csrf,
    }, follow_redirects=True)


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestNewMessageResolverFix:
    """
    T1–T5: focused tests for the NEW_MESSAGE resolver branch.
    All resolver calls are made inside test_request_context with a logged-in user.
    """

    def test_t1_null_unit_conversation_returns_none(self, app):
        """
        T1 — NEW_MESSAGE with conv.unit_id = NULL must return None.
        Previously this generated url_for(..., unit_id=None) → '/messages/None/thread/...'
        which always resulted in a 403.
        """
        unit_id, _ = _make_institution(app, "T1")
        user_a = _make_active_student(app, unit_id, "nn_t1_a@nav.test")
        user_b = _make_active_student(app, unit_id, "nn_t1_b@nav.test")
        conv_id = _make_conversation_null_unit(app, user_a, user_b)

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            from app.models.social import NotifType
            from app.blueprints.notifications.routes import _resolve_notification_url

            with app.app_context():
                login_user(_db.session.get(User, user_a))
                notif = _make_notif_obj(NotifType.NEW_MESSAGE, conv_id)
                dest = _resolve_notification_url(notif)

        assert dest is None, (
            f"Expected None for null-unit conversation, got: {dest!r}\n"
            "A broken '/messages/None/...' URL must not be generated."
        )

    def test_t2_valid_unit_member_returns_url(self, app):
        """
        T2 — NEW_MESSAGE with valid conv.unit_id and user IS a member →
        resolver returns a URL containing the conversation ID.
        """
        unit_id, _ = _make_institution(app, "T2")
        user_a = _make_active_student(app, unit_id, "nn_t2_a@nav.test")
        user_b = _make_active_student(app, unit_id, "nn_t2_b@nav.test")
        conv_id = _make_conversation_with_unit(app, user_a, user_b, unit_id)

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            from app.models.social import NotifType
            from app.blueprints.notifications.routes import _resolve_notification_url

            with app.app_context():
                login_user(_db.session.get(User, user_a))
                notif = _make_notif_obj(NotifType.NEW_MESSAGE, conv_id)
                dest = _resolve_notification_url(notif)

        assert dest is not None, "Expected a URL but got None for a valid conversation."
        assert conv_id in dest, f"Destination URL must contain the conv_id. Got: {dest!r}"
        assert "thread" in dest, f"Expected 'thread' in URL. Got: {dest!r}"
        # Must not contain literal 'None'
        assert "None" not in dest, f"URL must not contain literal 'None'. Got: {dest!r}"

    def test_t3_valid_unit_non_member_returns_none(self, app):
        """
        T3 — NEW_MESSAGE with valid conv.unit_id but user is NOT a ConversationMember →
        resolver returns None (paranoid membership guard).
        """
        unit_id, _ = _make_institution(app, "T3")
        user_a = _make_active_student(app, unit_id, "nn_t3_a@nav.test")
        user_b = _make_active_student(app, unit_id, "nn_t3_b@nav.test")
        # Third user is not a member of this conversation
        user_c = _make_active_student(app, unit_id, "nn_t3_c@nav.test")
        conv_id = _make_conversation_with_unit(app, user_a, user_b, unit_id)

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            from app.models.social import NotifType
            from app.blueprints.notifications.routes import _resolve_notification_url

            with app.app_context():
                # Log in as user_c who is NOT a member
                login_user(_db.session.get(User, user_c))
                notif = _make_notif_obj(NotifType.NEW_MESSAGE, conv_id)
                dest = _resolve_notification_url(notif)

        assert dest is None, (
            f"Non-member should not receive a navigable URL. Got: {dest!r}"
        )

    def test_t4_target_id_none_returns_none(self, app):
        """
        T4 — NEW_MESSAGE with target_id = None → returns None (no crash).
        The guard `if nt == NotifType.NEW_MESSAGE and notif.target_id:` handles this.
        """
        unit_id, _ = _make_institution(app, "T4")
        user_a = _make_active_student(app, unit_id, "nn_t4_a@nav.test")

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            from app.models.social import NotifType
            from app.blueprints.notifications.routes import _resolve_notification_url

            with app.app_context():
                login_user(_db.session.get(User, user_a))
                notif = _make_notif_obj(NotifType.NEW_MESSAGE, target_id=None)
                dest = _resolve_notification_url(notif)

        assert dest is None, f"target_id=None must return None. Got: {dest!r}"

    def test_t5_nonexistent_conv_returns_none(self, app):
        """
        T5 — NEW_MESSAGE with a valid-looking but non-existent conv UUID →
        resolver returns None without crashing.
        """
        unit_id, _ = _make_institution(app, "T5")
        user_a = _make_active_student(app, unit_id, "nn_t5_a@nav.test")
        ghost_conv_id = str(uuid.uuid4())  # does not exist in DB

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            from app.models.social import NotifType
            from app.blueprints.notifications.routes import _resolve_notification_url

            with app.app_context():
                login_user(_db.session.get(User, user_a))
                notif = _make_notif_obj(NotifType.NEW_MESSAGE, ghost_conv_id)
                dest = _resolve_notification_url(notif)

        assert dest is None, (
            f"Non-existent conversation must return None. Got: {dest!r}"
        )


class TestConnectionNotificationResolver:
    """
    T6–T7: CONNECTION_REQUEST notifications.
    These already worked but are verified here as regression guards.
    """

    def test_t6_connection_request_with_appointment_resolves_url(self, app):
        """
        T6 — CONNECTION_REQUEST notification for a user WITH an active appointment →
        resolver returns a URL containing 'connect'.
        """
        unit_id, _ = _make_institution(app, "T6")
        user_a = _make_active_student(app, unit_id, "nn_t6_a@nav.test")

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            from app.models.social import NotifType
            from app.blueprints.notifications.routes import _resolve_notification_url

            with app.app_context():
                login_user(_db.session.get(User, user_a))
                notif = _make_notif_obj(NotifType.CONNECTION_REQUEST, target_id=user_a)
                dest = _resolve_notification_url(notif)

        assert dest is not None, "User with active appointment should get a connections URL."
        assert "connect" in dest, f"Expected 'connect' in URL. Got: {dest!r}"
        assert "None" not in dest, f"URL must not contain literal 'None'. Got: {dest!r}"

    def test_t7_connection_request_no_appointment_returns_none(self, app):
        """
        T7 — CONNECTION_REQUEST notification for a user with NO unit appointment →
        resolver gracefully returns None (no broken URL generated).
        """
        # User with no appointment at all
        user_no_appt = _make_active_user_no_appointment(app, "nn_t7_x@nav.test")

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            from app.models.social import NotifType
            from app.blueprints.notifications.routes import _resolve_notification_url

            with app.app_context():
                login_user(_db.session.get(User, user_no_appt))
                notif = _make_notif_obj(NotifType.CONNECTION_REQUEST, target_id=user_no_appt)
                dest = _resolve_notification_url(notif)

        assert dest is None, (
            f"User with no appointment should get None, not a broken URL. Got: {dest!r}"
        )


class TestNotificationListPage:
    """
    T8: Integration test — the notification list page renders without 500
    when the authenticated user has a mix of notification types including
    NEW_MESSAGE with null unit_id conversations.
    """

    def test_t8_notification_list_page_loads_with_mixed_notifications(self, app, tc):
        """
        T8 — GET /notifications/ renders 200 when the user has notifications
        of varying types, including NEW_MESSAGE with null/non-existent targets.
        Previously this would generate url_for(unit_id=None) which could cause
        a BuildError or 500 depending on the Flask version.
        """
        unit_id, _ = _make_institution(app, "T8")
        user_id = _make_active_student(app, unit_id, "nn_t8_x@nav.test")

        # Create a mix of notifications:
        # - Valid NEW_MESSAGE with real null-unit conversation
        # - Valid CONNECTION_REQUEST
        # - NEW_MESSAGE with no target_id
        with app.app_context():
            from app.models.social import (
                Notification, NotifType,
                Conversation, ConversationMember,
            )
            # Null-unit conversation
            null_conv = Conversation(unit_id=None, is_active=True)
            _db.session.add(null_conv)
            _db.session.flush()
            _db.session.add(ConversationMember(
                conversation_id=null_conv.id, user_id=user_id
            ))
            # Notifications
            notifs = [
                Notification(
                    id=str(uuid.uuid4()), recipient_id=user_id, actor_id=user_id,
                    notif_type=NotifType.NEW_MESSAGE, target_id=null_conv.id,
                    target_type="CONVERSATION",
                    message="You have a new message.",
                ),
                Notification(
                    id=str(uuid.uuid4()), recipient_id=user_id, actor_id=user_id,
                    notif_type=NotifType.CONNECTION_REQUEST, target_id=user_id,
                    target_type="USER",
                    message="Someone sent you a connection request.",
                ),
                Notification(
                    id=str(uuid.uuid4()), recipient_id=user_id, actor_id=user_id,
                    notif_type=NotifType.NEW_MESSAGE, target_id=None,
                    target_type="CONVERSATION",
                    message="Another message notification.",
                ),
            ]
            for n in notifs:
                _db.session.add(n)
            _db.session.commit()

        # Login and fetch the notification list page
        _login(tc, "nn_t8_x@nav.test")
        response = tc.get("/notifications/")

        assert response.status_code == 200, (
            f"Notification list page must return 200. Got: {response.status_code}\n"
            f"Response: {response.data[:500]!r}"
        )
        # The page must render notification messages without crashing
        assert b"new message" in response.data.lower() or b"Notifications" in response.data, (
            "Expected notification content to appear on the page."
        )
        # Must not contain literal '/messages/None/' in any generated href
        assert b"/messages/None/" not in response.data, (
            "Page must not contain broken '/messages/None/' URLs."
        )


class TestDeletedTeamNotificationResolver:
    """
    T9–T11: Regression tests for the deleted-team notification navigation fix.

    Bug fixed: `_resolve_notification_url` for TEAM_* notifications previously
    checked only `if team:` (i.e. row exists) without checking `team.is_deleted`.
    After a team is soft-deleted, clicking the notification would redirect the user
    to the team detail page, which then raised TeamError "Team not found" and
    redirected back to the dashboard — a confusing dead-end.

    Fix: added `and not team.is_deleted` to the guard on line 77.
    """

    def _make_team(self, session, leader_id: str, unit_id: str):
        """Create a minimal team with the leader as a LEADER member."""
        from app.models.team import (
            Team, TeamMember, TeamMemberRole, RecruitmentStatus, TeamCategory,
        )
        team = Team(
            id=str(uuid.uuid4()),
            unit_id=unit_id,
            name=f"TN-Team-{str(uuid.uuid4())[:6]}",
            recruitment_status=RecruitmentStatus.OPEN,
            category=TeamCategory.OTHER,
            max_members=10,
            is_deleted=False,
        )
        session.add(team)
        session.flush()
        session.add(TeamMember(
            id=str(uuid.uuid4()),
            team_id=team.id,
            user_id=leader_id,
            role=TeamMemberRole.LEADER,
        ))
        session.commit()
        return team.id

    def test_t9_active_team_notification_resolves_url(self, app):
        """
        T9 — TEAM_INVITATION notification for an active (non-deleted) team →
        resolver returns a URL containing the team_id.
        """
        unit_id, _ = _make_institution(app, "T9")
        user_a = _make_active_student(app, unit_id, "nn_t9_a@nav.test")
        user_b = _make_active_student(app, unit_id, "nn_t9_b@nav.test")

        with app.app_context():
            team_id = self._make_team(_db.session, user_a, unit_id)

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            from app.models.social import NotifType
            from app.blueprints.notifications.routes import _resolve_notification_url

            with app.app_context():
                login_user(_db.session.get(User, user_b))
                notif = _make_notif_obj(NotifType.TEAM_INVITATION, team_id)
                dest = _resolve_notification_url(notif)

        assert dest is not None, (
            "Active team TEAM_INVITATION notification should resolve to a URL."
        )
        assert team_id in dest, f"URL must contain team_id. Got: {dest!r}"
        assert "None" not in dest, f"URL must not contain literal 'None'. Got: {dest!r}"

    def test_t10_deleted_team_notification_returns_none(self, app):
        """
        T10 — TEAM_INVITATION notification for a soft-deleted team →
        resolver must return None instead of a URL to the inaccessible team page.
        This is the core regression test for the is_deleted fix.
        """
        unit_id, _ = _make_institution(app, "T10")
        user_a = _make_active_student(app, unit_id, "nn_t10_a@nav.test")
        user_b = _make_active_student(app, unit_id, "nn_t10_b@nav.test")

        with app.app_context():
            team_id = self._make_team(_db.session, user_a, unit_id)
            # Soft-delete the team
            from app.models.team import Team
            _db.session.get(Team, team_id).is_deleted = True
            _db.session.commit()

        with app.test_request_context("/"):
            from flask_login import login_user
            from app.models.user import User
            from app.models.social import NotifType
            from app.blueprints.notifications.routes import _resolve_notification_url

            with app.app_context():
                login_user(_db.session.get(User, user_b))
                notif = _make_notif_obj(NotifType.TEAM_INVITATION, team_id)
                dest = _resolve_notification_url(notif)

        assert dest is None, (
            f"Deleted team notification must return None, not a URL to a dead page. "
            f"Got: {dest!r}"
        )

    def test_t11_all_team_notif_types_deleted_return_none(self, app):
        """
        T11 — All 8 TEAM_* notification types return None when the target team
        is soft-deleted. Verifies the fix applies uniformly across all types.
        """
        unit_id, _ = _make_institution(app, "T11")
        user_a = _make_active_student(app, unit_id, "nn_t11_a@nav.test")
        user_b = _make_active_student(app, unit_id, "nn_t11_b@nav.test")

        with app.app_context():
            team_id = self._make_team(_db.session, user_a, unit_id)
            from app.models.team import Team
            _db.session.get(Team, team_id).is_deleted = True
            _db.session.commit()

        from app.models.social import NotifType
        team_notif_types = [
            NotifType.TEAM_INVITATION,
            NotifType.TEAM_INVITATION_ACCEPTED,
            NotifType.TEAM_INVITATION_REJECTED,
            NotifType.TEAM_JOIN_REQUEST,
            NotifType.TEAM_JOIN_APPROVED,
            NotifType.TEAM_JOIN_REJECTED,
            NotifType.TEAM_MEMBER_REMOVED,
            NotifType.TEAM_MENTOR_ASSIGNED,
        ]

        for nt in team_notif_types:
            with app.test_request_context("/"):
                from flask_login import login_user
                from app.models.user import User
                from app.blueprints.notifications.routes import _resolve_notification_url

                with app.app_context():
                    login_user(_db.session.get(User, user_b))
                    notif = _make_notif_obj(nt, team_id)
                    dest = _resolve_notification_url(notif)

            assert dest is None, (
                f"Deleted team notification ({nt.value}) must return None. Got: {dest!r}"
            )
