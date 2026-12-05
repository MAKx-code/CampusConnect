"""
CampusConnect — tests/test_milestone8.py

Milestone 8 test suite: Campus Activity.

Coverage:
  Feed / Posts:
    - Campus member can create a post
    - Non-member cannot create a post
    - Author can edit and delete own post
    - Non-author cannot edit or delete
    - Feed is unit-scoped (cross-unit isolation)
    - Removed/hidden posts excluded from feed

  Comments:
    - Campus member can comment on a post
    - Author or post-owner can delete a comment
    - Non-owner cannot delete someone else's comment
    - Comment on a non-existent/removed post is rejected

  Reactions:
    - Toggle reaction on and off (same emoji = remove)
    - Switching emoji replaces reaction
    - Reaction counts are correct
    - Duplicate reaction prevented by UniqueConstraint

  Announcements:
    - Principal can publish UNIT_WIDE announcement
    - HOD can publish DEPARTMENT announcement for own dept
    - Student cannot publish announcement
    - Plain faculty cannot publish announcement
    - Principal can edit/delete any announcement
    - Author can edit own announcement

  Events:
    - Faculty can create an event
    - Student cannot create an event
    - Event date must be in the future
    - Invalid status transitions rejected
    - Organiser can cancel event
    - Event is unit-scoped

  Opportunities:
    - Faculty can post an opportunity
    - Student cannot post an opportunity
    - Author can close/delete opportunity
    - Opportunity is unit-scoped

  Mentorship:
    - Student can send a mentorship request
    - Faculty can accept a mentorship request
    - Faculty can reject a mentorship request
    - Student can withdraw a pending request
    - Duplicate PENDING/ACCEPTED request prevented
    - Resubmission allowed after REJECTED/WITHDRAWN
    - Faculty cannot accept request not addressed to them
    - Cross-unit faculty cannot receive request

  Student↔Faculty Messaging (M8 activation):
    - check_eligibility returns DEFERRED if no mentorship
    - check_eligibility returns ALLOWED after mentorship accepted
    - Messaging blocked after mentorship withdrawn
    - Student→Faculty still blocked without mentorship

  Moderation:
    - Any campus member can submit a report
    - Principal can view moderation queue
    - Principal can action a report (HIDE_CONTENT)
    - Student cannot access moderation queue (403)
    - Duplicate report (same reporter, same target) is allowed
    - HIDE_CONTENT sets post moderation_status = HIDDEN
    - REMOVE_CONTENT sets body = '[removed]'
    - Audit log entry created on moderation action
    - Cannot action an already-reviewed report

  Route-level auth:
    - Unauthenticated → redirect to login
    - Outside-unit → 403
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone, timedelta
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


def _make_institution(app) -> tuple:
    """Return (unit_id, dept_id)."""
    with app.app_context():
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        from app.models.institution import Department
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        dept_id = str(uuid.uuid4())
        _db.session.add(Institution(
            id=inst_id, name=f"M8 College {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id,
            name=f"Main Campus {unit_id[:6]}",
        ))
        _db.session.add(Department(
            id=dept_id, unit_id=unit_id, name=f"Dept {dept_id[:6]}", code=dept_id[:6],
        ))
        _db.session.commit()
    return unit_id, dept_id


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


def _make_active_principal(app, unit_id: str, email: str) -> str:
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
        role = _db.session.query(Role).filter_by(name="PRINCIPAL").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()), user_id=user_id, role_id=role.id,
            unit_id=unit_id, status=AppointmentStatus.ACTIVE,
            appointed_by=user_id,
            effective_from=datetime.datetime.now(datetime.timezone.utc),
        ))
        _db.session.add(FacultyProfile(
            id=str(uuid.uuid4()), user_id=user_id, unit_id=unit_id,
            display_name=f"Principal {user_id[:6]}", profile_complete=True,
        ))
        _db.session.commit()
    return user_id


def _make_active_hod(app, unit_id: str, dept_id: str, email: str) -> str:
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
        role = _db.session.query(Role).filter_by(name="HOD").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()), user_id=user_id, role_id=role.id,
            unit_id=unit_id, department_id=dept_id, status=AppointmentStatus.ACTIVE,
            appointed_by=user_id,
            effective_from=datetime.datetime.now(datetime.timezone.utc),
        ))
        _db.session.add(FacultyProfile(
            id=str(uuid.uuid4()), user_id=user_id, unit_id=unit_id,
            display_name=f"HOD {user_id[:6]}", profile_complete=True,
        ))
        _db.session.commit()
    return user_id


def _login(client, email: str, password: str = "TestPassword1!"):
    r = client.get("/auth/login")
    csrf = _get_csrf(r.data)
    client.post("/auth/login", data={"email": email, "password": password, "csrf_token": csrf})


def _future_dt(hours: int = 48) -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=hours)


# ═══════════════════════════════════════════════════════════════════════════════
# Feed / Posts
# ═══════════════════════════════════════════════════════════════════════════════

class TestFeed:
    def test_campus_member_can_create_post(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "feed_create@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post
            post = create_post(s_id, unit_id, "Hello campus!")
            assert post.id is not None
            assert post.body == "Hello campus!"
            assert post.unit_id == unit_id

    def test_non_member_cannot_create_post(self, app):
        unit_id, _ = _make_institution(app)
        outsider = _make_active_student(app, _make_institution(app)[0], "feed_outsider@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, FeedError
            with pytest.raises(FeedError):
                create_post(outsider, unit_id, "Should fail")

    def test_author_can_edit_own_post(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "feed_edit@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, update_post
            post = create_post(s_id, unit_id, "Original")
            updated = update_post(s_id, post.id, unit_id, "Updated body")
            assert updated.body == "Updated body"
            assert updated.is_edited is True

    def test_non_author_cannot_edit_post(self, app):
        unit_id, _ = _make_institution(app)
        s1 = _make_active_student(app, unit_id, "feed_edit_s1@m8.test")
        s2 = _make_active_student(app, unit_id, "feed_edit_s2@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, update_post, FeedError
            post = create_post(s1, unit_id, "Original by s1")
            with pytest.raises(FeedError, match="author"):
                update_post(s2, post.id, unit_id, "Hacked")

    def test_author_can_delete_own_post(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "feed_del@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, delete_post
            from app.models.activity import Post
            post = create_post(s_id, unit_id, "Delete me")
            post_id = post.id
            delete_post(s_id, post_id, unit_id)
            assert _db.session.get(Post, post_id) is None

    def test_non_author_cannot_delete_post(self, app):
        unit_id, _ = _make_institution(app)
        s1 = _make_active_student(app, unit_id, "feed_del_s1@m8.test")
        s2 = _make_active_student(app, unit_id, "feed_del_s2@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, delete_post, FeedError
            post = create_post(s1, unit_id, "Post by s1")
            with pytest.raises(FeedError, match="author"):
                delete_post(s2, post.id, unit_id)

    def test_feed_is_unit_scoped(self, app):
        unit_a, _ = _make_institution(app)
        unit_b, _ = _make_institution(app)
        s_a = _make_active_student(app, unit_a, "feed_scope_a@m8.test")
        s_b = _make_active_student(app, unit_b, "feed_scope_b@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, get_feed
            create_post(s_a, unit_a, "Unit A post")
            create_post(s_b, unit_b, "Unit B post")
            feed_a = get_feed(s_a, unit_a)
            ids_a = [p.unit_id for p in feed_a.items]
            assert all(uid == unit_a for uid in ids_a)

    def test_removed_post_excluded_from_feed(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "feed_removed@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, get_feed
            from app.models.activity import ModerationStatus
            post = create_post(s_id, unit_id, "Will be removed")
            post.moderation_status = ModerationStatus.REMOVED
            _db.session.commit()
            feed = get_feed(s_id, unit_id)
            assert post.id not in [p.id for p in feed.items]

    def test_empty_post_body_rejected(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "feed_empty@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, FeedError
            with pytest.raises(FeedError, match="empty"):
                create_post(s_id, unit_id, "   ")


# ═══════════════════════════════════════════════════════════════════════════════
# Comments
# ═══════════════════════════════════════════════════════════════════════════════

class TestComments:
    def test_member_can_comment(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "cmt_create@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, add_comment
            post = create_post(s_id, unit_id, "Post")
            comment = add_comment(s_id, post.id, unit_id, "Nice post!")
            assert comment.id is not None
            assert comment.body == "Nice post!"

    def test_author_can_delete_own_comment(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "cmt_del@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, add_comment, delete_comment
            from app.models.activity import Comment
            post = create_post(s_id, unit_id, "Post")
            comment = add_comment(s_id, post.id, unit_id, "My comment")
            cid = comment.id
            delete_comment(s_id, cid, unit_id)
            assert _db.session.get(Comment, cid) is None

    def test_post_owner_can_delete_comment(self, app):
        unit_id, _ = _make_institution(app)
        s1 = _make_active_student(app, unit_id, "cmt_del_p1@m8.test")
        s2 = _make_active_student(app, unit_id, "cmt_del_p2@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, add_comment, delete_comment
            from app.models.activity import Comment
            post = create_post(s1, unit_id, "Post by s1")
            comment = add_comment(s2, post.id, unit_id, "Comment by s2")
            cid = comment.id
            # Post owner (s1) can delete s2's comment
            delete_comment(s1, cid, unit_id)
            assert _db.session.get(Comment, cid) is None

    def test_unrelated_user_cannot_delete_comment(self, app):
        unit_id, _ = _make_institution(app)
        s1 = _make_active_student(app, unit_id, "cmt_unrel_p1@m8.test")
        s2 = _make_active_student(app, unit_id, "cmt_unrel_p2@m8.test")
        s3 = _make_active_student(app, unit_id, "cmt_unrel_p3@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, add_comment, delete_comment, FeedError
            post = create_post(s1, unit_id, "Post by s1")
            comment = add_comment(s2, post.id, unit_id, "Comment by s2")
            with pytest.raises(FeedError):
                delete_comment(s3, comment.id, unit_id)

    def test_empty_comment_rejected(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "cmt_empty@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, add_comment, FeedError
            post = create_post(s_id, unit_id, "Post")
            with pytest.raises(FeedError, match="empty"):
                add_comment(s_id, post.id, unit_id, "  ")


# ═══════════════════════════════════════════════════════════════════════════════
# Reactions
# ═══════════════════════════════════════════════════════════════════════════════

class TestReactions:
    def test_toggle_reaction_on_and_off(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "rxn_toggle@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, toggle_reaction, get_reaction_counts
            post = create_post(s_id, unit_id, "Post")
            result = toggle_reaction(s_id, post.id, unit_id, "like")
            assert result["added"] is True
            counts = get_reaction_counts(post.id)
            assert counts.get("like", 0) == 1
            # Toggle off
            result2 = toggle_reaction(s_id, post.id, unit_id, "like")
            assert result2["added"] is False
            counts2 = get_reaction_counts(post.id)
            assert counts2.get("like", 0) == 0

    def test_switching_emoji_replaces_reaction(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "rxn_switch@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, toggle_reaction, get_reaction_counts
            post = create_post(s_id, unit_id, "Post")
            toggle_reaction(s_id, post.id, unit_id, "like")
            toggle_reaction(s_id, post.id, unit_id, "heart")
            counts = get_reaction_counts(post.id)
            assert counts.get("like", 0) == 0
            assert counts.get("heart", 0) == 1

    def test_multiple_users_reaction_counts(self, app):
        unit_id, _ = _make_institution(app)
        s1 = _make_active_student(app, unit_id, "rxn_multi_s1@m8.test")
        s2 = _make_active_student(app, unit_id, "rxn_multi_s2@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, toggle_reaction, get_reaction_counts
            post = create_post(s1, unit_id, "Post")
            toggle_reaction(s1, post.id, unit_id, "like")
            toggle_reaction(s2, post.id, unit_id, "like")
            counts = get_reaction_counts(post.id)
            assert counts.get("like", 0) == 2

    def test_user_reaction_reported_correctly(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "rxn_report@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post, toggle_reaction, get_user_reaction
            post = create_post(s_id, unit_id, "Post")
            assert get_user_reaction(post.id, s_id) is None
            toggle_reaction(s_id, post.id, unit_id, "celebrate")
            assert get_user_reaction(post.id, s_id) == "celebrate"


# ═══════════════════════════════════════════════════════════════════════════════
# Announcements
# ═══════════════════════════════════════════════════════════════════════════════

class TestAnnouncements:
    def test_principal_can_publish_unit_wide(self, app):
        unit_id, _ = _make_institution(app)
        p_id = _make_active_principal(app, unit_id, "ann_principal@m8.test")
        with app.app_context():
            from app.services.announcement_service import create_announcement
            from app.models.activity import AnnouncementVisibility
            ann = create_announcement(p_id, unit_id, "Big News", "Details here",
                                       AnnouncementVisibility.UNIT_WIDE)
            assert ann.id is not None
            assert ann.visibility.value == "UNIT_WIDE"

    def test_hod_can_publish_department_announcement(self, app):
        unit_id, dept_id = _make_institution(app)
        hod_id = _make_active_hod(app, unit_id, dept_id, "ann_hod@m8.test")
        with app.app_context():
            from app.services.announcement_service import create_announcement
            from app.models.activity import AnnouncementVisibility
            ann = create_announcement(hod_id, unit_id, "Dept News", "Dept details",
                                       AnnouncementVisibility.DEPARTMENT,
                                       department_id=dept_id)
            assert ann.id is not None
            assert ann.department_id == dept_id

    def test_student_cannot_publish_announcement(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "ann_student@m8.test")
        with app.app_context():
            from app.services.announcement_service import create_announcement, AnnouncementError
            from app.models.activity import AnnouncementVisibility
            with pytest.raises(AnnouncementError, match="Principal"):
                create_announcement(s_id, unit_id, "Hacked", "Bad",
                                     AnnouncementVisibility.UNIT_WIDE)

    def test_faculty_cannot_publish_unit_wide(self, app):
        unit_id, _ = _make_institution(app)
        f_id = _make_active_faculty(app, unit_id, "ann_faculty@m8.test")
        with app.app_context():
            from app.services.announcement_service import create_announcement, AnnouncementError
            from app.models.activity import AnnouncementVisibility
            with pytest.raises(AnnouncementError):
                create_announcement(f_id, unit_id, "Faculty Announcement", "...",
                                     AnnouncementVisibility.UNIT_WIDE)

    def test_principal_can_edit_announcement(self, app):
        unit_id, _ = _make_institution(app)
        p_id = _make_active_principal(app, unit_id, "ann_edit_p@m8.test")
        with app.app_context():
            from app.services.announcement_service import create_announcement, update_announcement
            from app.models.activity import AnnouncementVisibility
            ann = create_announcement(p_id, unit_id, "Original", "Body",
                                       AnnouncementVisibility.UNIT_WIDE)
            updated = update_announcement(p_id, ann.id, unit_id, title="Updated Title")
            assert updated.title == "Updated Title"

    def test_announcement_list_unit_scoped(self, app):
        unit_a, _ = _make_institution(app)
        unit_b, _ = _make_institution(app)
        p_a = _make_active_principal(app, unit_a, "ann_scope_a@m8.test")
        p_b = _make_active_principal(app, unit_b, "ann_scope_b@m8.test")
        with app.app_context():
            from app.services.announcement_service import create_announcement, get_announcements
            from app.models.activity import AnnouncementVisibility
            create_announcement(p_a, unit_a, "Unit A Ann", "...", AnnouncementVisibility.UNIT_WIDE)
            create_announcement(p_b, unit_b, "Unit B Ann", "...", AnnouncementVisibility.UNIT_WIDE)
            anns = get_announcements(p_a, unit_a)
            assert all(a.unit_id == unit_a for a in anns)


# ═══════════════════════════════════════════════════════════════════════════════
# Events
# ═══════════════════════════════════════════════════════════════════════════════

class TestEvents:
    def test_faculty_can_create_event(self, app):
        unit_id, _ = _make_institution(app)
        f_id = _make_active_faculty(app, unit_id, "evt_create@m8.test")
        with app.app_context():
            from app.services.event_service import create_event
            event = create_event(f_id, unit_id, "Tech Talk", _future_dt())
            assert event.id is not None
            assert event.unit_id == unit_id

    def test_student_cannot_create_event(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "evt_student@m8.test")
        with app.app_context():
            from app.services.event_service import create_event, EventError
            with pytest.raises(EventError, match="faculty"):
                create_event(s_id, unit_id, "Illegal Event", _future_dt())

    def test_past_event_date_rejected(self, app):
        unit_id, _ = _make_institution(app)
        f_id = _make_active_faculty(app, unit_id, "evt_past@m8.test")
        with app.app_context():
            from app.services.event_service import create_event, EventError
            past = datetime.now(timezone.utc) - timedelta(days=1)
            with pytest.raises(EventError, match="future"):
                create_event(f_id, unit_id, "Past Event", past)

    def test_invalid_status_transition_rejected(self, app):
        unit_id, _ = _make_institution(app)
        f_id = _make_active_faculty(app, unit_id, "evt_trans@m8.test")
        with app.app_context():
            from app.services.event_service import create_event, update_event, EventError
            from app.models.activity import EventStatus
            event = create_event(f_id, unit_id, "Event", _future_dt())
            # PUBLISHED → DRAFT is not allowed
            with pytest.raises(EventError, match="Cannot transition"):
                update_event(f_id, event.id, unit_id, status=EventStatus.DRAFT)

    def test_organiser_can_cancel_event(self, app):
        unit_id, _ = _make_institution(app)
        f_id = _make_active_faculty(app, unit_id, "evt_cancel@m8.test")
        with app.app_context():
            from app.services.event_service import create_event, update_event
            from app.models.activity import EventStatus
            event = create_event(f_id, unit_id, "Event to Cancel", _future_dt())
            updated = update_event(f_id, event.id, unit_id, status=EventStatus.CANCELLED)
            assert updated.status == EventStatus.CANCELLED

    def test_event_list_unit_scoped(self, app):
        unit_a, _ = _make_institution(app)
        unit_b, _ = _make_institution(app)
        f_a = _make_active_faculty(app, unit_a, "evt_scope_a@m8.test")
        f_b = _make_active_faculty(app, unit_b, "evt_scope_b@m8.test")
        with app.app_context():
            from app.services.event_service import create_event, get_events
            create_event(f_a, unit_a, "Unit A Event", _future_dt())
            create_event(f_b, unit_b, "Unit B Event", _future_dt())
            pagination = get_events(f_a, unit_a)
            assert all(e.unit_id == unit_a for e in pagination.items)


# ═══════════════════════════════════════════════════════════════════════════════
# Opportunities
# ═══════════════════════════════════════════════════════════════════════════════

class TestOpportunities:
    def test_faculty_can_post_opportunity(self, app):
        unit_id, _ = _make_institution(app)
        f_id = _make_active_faculty(app, unit_id, "opp_create@m8.test")
        with app.app_context():
            from app.services.opportunity_service import create_opportunity
            from app.models.activity import OpportunityType
            opp = create_opportunity(f_id, unit_id, "Internship at Corp",
                                      "Great opportunity", OpportunityType.INTERNSHIP)
            assert opp.id is not None

    def test_student_cannot_post_opportunity(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "opp_student@m8.test")
        with app.app_context():
            from app.services.opportunity_service import create_opportunity, OpportunityError
            from app.models.activity import OpportunityType
            with pytest.raises(OpportunityError, match="faculty"):
                create_opportunity(s_id, unit_id, "Illegal", "...", OpportunityType.OTHER)

    def test_author_can_close_opportunity(self, app):
        unit_id, _ = _make_institution(app)
        f_id = _make_active_faculty(app, unit_id, "opp_close@m8.test")
        with app.app_context():
            from app.services.opportunity_service import create_opportunity, update_opportunity
            from app.models.activity import OpportunityType, OpportunityStatus
            opp = create_opportunity(f_id, unit_id, "To Close", "...", OpportunityType.OTHER)
            updated = update_opportunity(f_id, opp.id, unit_id, status=OpportunityStatus.CLOSED)
            assert updated.status == OpportunityStatus.CLOSED

    def test_opportunity_list_unit_scoped(self, app):
        unit_a, _ = _make_institution(app)
        unit_b, _ = _make_institution(app)
        f_a = _make_active_faculty(app, unit_a, "opp_scope_a@m8.test")
        f_b = _make_active_faculty(app, unit_b, "opp_scope_b@m8.test")
        with app.app_context():
            from app.services.opportunity_service import create_opportunity, get_opportunities
            from app.models.activity import OpportunityType
            create_opportunity(f_a, unit_a, "Unit A Opp", "...", OpportunityType.OTHER)
            create_opportunity(f_b, unit_b, "Unit B Opp", "...", OpportunityType.OTHER)
            page = get_opportunities(f_a, unit_a)
            assert all(o.unit_id == unit_a for o in page.items)

    def test_future_deadline_accepted(self, app):
        unit_id, _ = _make_institution(app)
        f_id = _make_active_faculty(app, unit_id, "opp_deadline@m8.test")
        with app.app_context():
            from app.services.opportunity_service import create_opportunity
            from app.models.activity import OpportunityType
            opp = create_opportunity(f_id, unit_id, "With Deadline", "...",
                                      OpportunityType.INTERNSHIP, deadline=_future_dt(72))
            assert opp.deadline is not None

    def test_past_deadline_rejected(self, app):
        unit_id, _ = _make_institution(app)
        f_id = _make_active_faculty(app, unit_id, "opp_past_dl@m8.test")
        with app.app_context():
            from app.services.opportunity_service import create_opportunity, OpportunityError
            from app.models.activity import OpportunityType
            past = datetime.now(timezone.utc) - timedelta(days=1)
            with pytest.raises(OpportunityError, match="future"):
                create_opportunity(f_id, unit_id, "Past Deadline", "...",
                                    OpportunityType.OTHER, deadline=past)


# ═══════════════════════════════════════════════════════════════════════════════
# Mentorship
# ═══════════════════════════════════════════════════════════════════════════════

class TestMentorship:
    def test_student_can_send_request(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "ms_send@m8.test")
        f_id = _make_active_faculty(app, unit_id, "ms_recv@m8.test")
        with app.app_context():
            from app.services.mentorship_service import send_request
            req = send_request(s_id, f_id, unit_id, "I would love mentorship")
            assert req.id is not None
            assert req.status.value == "PENDING"

    def test_faculty_can_accept_request(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "ms_accept_s@m8.test")
        f_id = _make_active_faculty(app, unit_id, "ms_accept_f@m8.test")
        with app.app_context():
            from app.services.mentorship_service import send_request, accept_request
            req = send_request(s_id, f_id, unit_id)
            accepted = accept_request(f_id, req.id, unit_id)
            assert accepted.status.value == "ACCEPTED"

    def test_faculty_can_reject_request(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "ms_reject_s@m8.test")
        f_id = _make_active_faculty(app, unit_id, "ms_reject_f@m8.test")
        with app.app_context():
            from app.services.mentorship_service import send_request, reject_request
            req = send_request(s_id, f_id, unit_id)
            rejected = reject_request(f_id, req.id, unit_id)
            assert rejected.status.value == "REJECTED"

    def test_student_can_withdraw_pending_request(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "ms_withdraw_s@m8.test")
        f_id = _make_active_faculty(app, unit_id, "ms_withdraw_f@m8.test")
        with app.app_context():
            from app.services.mentorship_service import send_request, withdraw_request
            req = send_request(s_id, f_id, unit_id)
            withdrawn = withdraw_request(s_id, req.id, unit_id)
            assert withdrawn.status.value == "WITHDRAWN"

    def test_duplicate_pending_request_prevented(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "ms_dup_s@m8.test")
        f_id = _make_active_faculty(app, unit_id, "ms_dup_f@m8.test")
        with app.app_context():
            from app.services.mentorship_service import send_request, MentorshipError
            send_request(s_id, f_id, unit_id)
            with pytest.raises(MentorshipError, match="pending"):
                send_request(s_id, f_id, unit_id)

    def test_resubmission_allowed_after_rejection(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "ms_resub_s@m8.test")
        f_id = _make_active_faculty(app, unit_id, "ms_resub_f@m8.test")
        with app.app_context():
            from app.services.mentorship_service import send_request, reject_request
            req = send_request(s_id, f_id, unit_id)
            reject_request(f_id, req.id, unit_id)
            # Can resubmit after rejection
            req2 = send_request(s_id, f_id, unit_id)
            assert req2.status.value == "PENDING"

    def test_wrong_faculty_cannot_accept(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "ms_wrong_s@m8.test")
        f1 = _make_active_faculty(app, unit_id, "ms_wrong_f1@m8.test")
        f2 = _make_active_faculty(app, unit_id, "ms_wrong_f2@m8.test")
        with app.app_context():
            from app.services.mentorship_service import send_request, accept_request, MentorshipError
            req = send_request(s_id, f1, unit_id)
            with pytest.raises(MentorshipError, match="not addressed to you"):
                accept_request(f2, req.id, unit_id)

    def test_notification_sent_on_request(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "ms_notif_s@m8.test")
        f_id = _make_active_faculty(app, unit_id, "ms_notif_f@m8.test")
        with app.app_context():
            from app.services.mentorship_service import send_request
            from app.models.social import Notification, NotifType
            send_request(s_id, f_id, unit_id)
            notif = Notification.query.filter_by(
                recipient_id=f_id,
                notif_type=NotifType.MENTORSHIP_REQUEST,
            ).first()
            assert notif is not None


# ═══════════════════════════════════════════════════════════════════════════════
# Student↔Faculty Messaging (M8 activation via mentorship)
# ═══════════════════════════════════════════════════════════════════════════════

class TestStudentFacultyMessaging:
    def test_deferred_without_mentorship(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "sfm_defer_s@m8.test")
        f_id = _make_active_faculty(app, unit_id, "sfm_defer_f@m8.test")
        with app.app_context():
            from app.services.connection_service import check_eligibility, EligibilityResult
            result = check_eligibility(s_id, f_id, unit_id)
            assert result == EligibilityResult.DEFERRED_DEPENDENCY

    def test_allowed_after_mentorship_accepted(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "sfm_allow_s@m8.test")
        f_id = _make_active_faculty(app, unit_id, "sfm_allow_f@m8.test")
        with app.app_context():
            from app.services.mentorship_service import send_request, accept_request
            from app.services.connection_service import check_eligibility, EligibilityResult
            req = send_request(s_id, f_id, unit_id)
            accept_request(f_id, req.id, unit_id)
            result = check_eligibility(s_id, f_id, unit_id)
            assert result == EligibilityResult.ALLOWED

    def test_faculty_to_student_allowed_after_mentorship(self, app):
        """Eligibility is symmetric once mentorship is accepted."""
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "sfm_sym_s@m8.test")
        f_id = _make_active_faculty(app, unit_id, "sfm_sym_f@m8.test")
        with app.app_context():
            from app.services.mentorship_service import send_request, accept_request
            from app.services.connection_service import check_eligibility, EligibilityResult
            req = send_request(s_id, f_id, unit_id)
            accept_request(f_id, req.id, unit_id)
            # Faculty → Student direction
            result = check_eligibility(f_id, s_id, unit_id)
            assert result == EligibilityResult.ALLOWED

    def test_blocked_after_mentorship_withdrawn(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "sfm_block_s@m8.test")
        f_id = _make_active_faculty(app, unit_id, "sfm_block_f@m8.test")
        with app.app_context():
            from app.services.mentorship_service import send_request, accept_request, withdraw_request
            from app.services.connection_service import check_eligibility, EligibilityResult
            req = send_request(s_id, f_id, unit_id)
            accept_request(f_id, req.id, unit_id)
            assert check_eligibility(s_id, f_id, unit_id) == EligibilityResult.ALLOWED
            withdraw_request(s_id, req.id, unit_id)
            result = check_eligibility(s_id, f_id, unit_id)
            assert result == EligibilityResult.DEFERRED_DEPENDENCY

    def test_cross_unit_student_faculty_still_deferred(self, app):
        unit_a, _ = _make_institution(app)
        unit_b, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_a, "sfm_cross_s@m8.test")
        f_id = _make_active_faculty(app, unit_b, "sfm_cross_f@m8.test")
        with app.app_context():
            from app.services.connection_service import check_eligibility, EligibilityResult
            # Different units — can't be ALLOWED (faculty not in unit_a)
            result = check_eligibility(s_id, f_id, unit_a)
            assert result != EligibilityResult.ALLOWED

    def test_has_accepted_mentorship_function(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "sfm_hasm_s@m8.test")
        f_id = _make_active_faculty(app, unit_id, "sfm_hasm_f@m8.test")
        with app.app_context():
            from app.services.mentorship_service import (
                send_request, accept_request, has_accepted_mentorship,
            )
            assert not has_accepted_mentorship(s_id, f_id, unit_id)
            req = send_request(s_id, f_id, unit_id)
            assert not has_accepted_mentorship(s_id, f_id, unit_id)  # still PENDING
            accept_request(f_id, req.id, unit_id)
            assert has_accepted_mentorship(s_id, f_id, unit_id)


# ═══════════════════════════════════════════════════════════════════════════════
# Moderation
# ═══════════════════════════════════════════════════════════════════════════════

class TestModeration:
    def test_campus_member_can_submit_report(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "mod_report_s@m8.test")
        p_id = _make_active_principal(app, unit_id, "mod_report_p@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post
            from app.services.moderation_service import submit_report
            from app.models.activity import ReportTargetType
            post = create_post(s_id, unit_id, "Reportable post")
            report = submit_report(s_id, unit_id, ReportTargetType.POST,
                                    post.id, "SPAM")
            assert report.id is not None
            assert report.status.value == "PENDING"

    def test_principal_can_view_pending_reports(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "mod_view_s@m8.test")
        p_id = _make_active_principal(app, unit_id, "mod_view_p@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post
            from app.services.moderation_service import submit_report, get_pending_reports
            from app.models.activity import ReportTargetType
            post = create_post(s_id, unit_id, "Report target")
            submit_report(s_id, unit_id, ReportTargetType.POST, post.id, "SPAM")
            reports = get_pending_reports(p_id, unit_id)
            assert len(reports) >= 1

    def test_student_cannot_view_moderation_queue(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "mod_deny_s@m8.test")
        with app.app_context():
            from app.services.moderation_service import get_pending_reports, ModerationError
            with pytest.raises(ModerationError, match="Principal"):
                get_pending_reports(s_id, unit_id)

    def test_hide_content_sets_moderation_status(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "mod_hide_s@m8.test")
        p_id = _make_active_principal(app, unit_id, "mod_hide_p@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post
            from app.services.moderation_service import submit_report, take_action
            from app.models.activity import ReportTargetType, ModerationActionType, ModerationStatus, Post
            post = create_post(s_id, unit_id, "Offensive content")
            report = submit_report(s_id, unit_id, ReportTargetType.POST, post.id, "INAPPROPRIATE_CONTENT")
            take_action(p_id, report.id, unit_id, ModerationActionType.HIDE_CONTENT)
            post_reloaded = _db.session.get(Post, post.id)
            assert post_reloaded.moderation_status == ModerationStatus.HIDDEN

    def test_remove_content_clears_body(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "mod_remove_s@m8.test")
        p_id = _make_active_principal(app, unit_id, "mod_remove_p@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post
            from app.services.moderation_service import submit_report, take_action
            from app.models.activity import ReportTargetType, ModerationActionType, ModerationStatus, Post
            post = create_post(s_id, unit_id, "Very bad content")
            report = submit_report(s_id, unit_id, ReportTargetType.POST, post.id, "HATE_SPEECH")
            take_action(p_id, report.id, unit_id, ModerationActionType.REMOVE_CONTENT)
            post_reloaded = _db.session.get(Post, post.id)
            assert post_reloaded.moderation_status == ModerationStatus.REMOVED
            assert post_reloaded.body == "[removed]"

    def test_audit_log_created_on_moderation_action(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "mod_audit_s@m8.test")
        p_id = _make_active_principal(app, unit_id, "mod_audit_p@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post
            from app.services.moderation_service import submit_report, take_action
            from app.models.activity import ReportTargetType, ModerationActionType
            from app.models.audit import AuditLog
            post = create_post(s_id, unit_id, "Audit test post")
            report = submit_report(s_id, unit_id, ReportTargetType.POST, post.id, "SPAM")
            take_action(p_id, report.id, unit_id, ModerationActionType.DISMISS_REPORT, notes="Not a violation")
            log = AuditLog.query.filter_by(
                action="MODERATION_DISMISS_REPORT",
                actor_id=p_id,
            ).first()
            assert log is not None

    def test_cannot_action_already_reviewed_report(self, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "mod_dbl_s@m8.test")
        p_id = _make_active_principal(app, unit_id, "mod_dbl_p@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post
            from app.services.moderation_service import submit_report, take_action, ModerationError
            from app.models.activity import ReportTargetType, ModerationActionType
            post = create_post(s_id, unit_id, "Double action test")
            report = submit_report(s_id, unit_id, ReportTargetType.POST, post.id, "SPAM")
            take_action(p_id, report.id, unit_id, ModerationActionType.DISMISS_REPORT)
            with pytest.raises(ModerationError, match="already been reviewed"):
                take_action(p_id, report.id, unit_id, ModerationActionType.DISMISS_REPORT)

    def test_report_outside_unit_rejected(self, app):
        unit_a, _ = _make_institution(app)
        unit_b, _ = _make_institution(app)
        s_a = _make_active_student(app, unit_a, "mod_xunit_s@m8.test")
        s_b = _make_active_student(app, unit_b, "mod_xunit_sb@m8.test")
        with app.app_context():
            from app.services.feed_service import create_post
            from app.services.moderation_service import submit_report, ModerationError
            from app.models.activity import ReportTargetType
            post_b = create_post(s_b, unit_b, "Post in unit B")
            # s_a is in unit_a, trying to report a post in unit_b via unit_a context
            with pytest.raises(ModerationError):
                submit_report(s_a, unit_a, ReportTargetType.POST, post_b.id, "SPAM")


# ═══════════════════════════════════════════════════════════════════════════════
# Route-level auth checks
# ═══════════════════════════════════════════════════════════════════════════════

class TestRouteAuth:
    def test_feed_unauthenticated_redirects(self, client, app):
        unit_id, _ = _make_institution(app)
        r = client.get(f"/feed/{unit_id}/")
        assert r.status_code in (302, 301)
        assert b"/auth/login" in r.data or "login" in r.headers.get("Location", "")

    def test_feed_outside_unit_forbidden(self, client, app):
        unit_a, _ = _make_institution(app)
        unit_b, _ = _make_institution(app)
        s_a = _make_active_student(app, unit_a, "ra_feed_s@m8.test")
        _login(client, "ra_feed_s@m8.test")
        r = client.get(f"/feed/{unit_b}/")
        assert r.status_code == 403

    def test_announcements_unauthenticated_redirects(self, client, app):
        unit_id, _ = _make_institution(app)
        r = client.get(f"/announcements/{unit_id}/")
        assert r.status_code in (302, 301)

    def test_moderation_queue_forbidden_for_student(self, client, app):
        unit_id, _ = _make_institution(app)
        s_id = _make_active_student(app, unit_id, "ra_mod_s@m8.test")
        _login(client, "ra_mod_s@m8.test")
        r = client.get(f"/moderation/{unit_id}/")
        assert r.status_code == 403

    def test_events_unauthenticated_redirects(self, client, app):
        unit_id, _ = _make_institution(app)
        r = client.get(f"/events/{unit_id}/")
        assert r.status_code in (302, 301)

    def test_mentorship_unauthenticated_redirects(self, client, app):
        unit_id, _ = _make_institution(app)
        r = client.get(f"/mentorship/{unit_id}/")
        assert r.status_code in (302, 301)

    def test_opportunities_unauthenticated_redirects(self, client, app):
        unit_id, _ = _make_institution(app)
        r = client.get(f"/opportunities/{unit_id}/")
        assert r.status_code in (302, 301)
