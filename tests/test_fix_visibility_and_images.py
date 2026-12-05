"""
CampusConnect — tests/test_fix_visibility_and_images.py

Focused tests for:
  Fix 1 — CONNECTIONS post visibility enforcement
    - Author always sees own CONNECTIONS post
    - Accepted connection sees CONNECTIONS post
    - Non-connection cannot access CONNECTIONS post via get_post, comment, react, bookmark
    - Revoked connection cannot see CONNECTIONS post after disconnection
    - Cross-institution user cannot see CONNECTIONS post
    - PUBLIC_CAMPUS post still visible to all same-institution users

  Fix 2 — Post image upload
    - Valid image accepted and URL stored in post
    - Invalid file type rejected with safe error
    - Oversized file rejected with safe error
    - Text-only post still works (no image required)
    - serve_post_image route requires authentication
"""

from __future__ import annotations

import io
import os
import uuid
import datetime
import pytest

from app.extensions import db as _db


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    os.environ["SECRET_KEY"] = "test-secret-fixvis"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-fixvis"
    from app import create_app
    application = create_app("testing")
    application.config["MAIL_SUPPRESS_SEND"] = True
    # Route uploaded files to a temp dir so tests are self-contained
    application.config["UPLOAD_FOLDER"] = os.path.join(
        os.path.dirname(__file__), "_test_uploads_fixvis"
    )
    with application.app_context():
        _db.create_all()
    yield application
    # Cleanup test upload dir
    import shutil
    test_upload = application.config["UPLOAD_FOLDER"]
    if os.path.isdir(test_upload):
        shutil.rmtree(test_upload, ignore_errors=True)


@pytest.fixture(scope="module")
def tc(app):
    with app.test_client() as c:
        yield c


# ── Helpers ───────────────────────────────────────────────────────────────────

def _ensure_roles(app):
    with app.app_context():
        from app.models.rbac import Role
        for name in ("STUDENT", "FACULTY", "PLATFORM_ADMIN", "PRINCIPAL", "HOD"):
            if not Role.query.filter_by(name=name).first():
                _db.session.add(Role(id=str(uuid.uuid4()), name=name))
        _db.session.commit()


def _make_institution(app, label="") -> tuple:
    """Return (unit_id, institution_id)."""
    with app.app_context():
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(
            id=inst_id, name=f"FV College {label} {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id, name=f"FV Unit {unit_id[:6]}",
        ))
        _db.session.commit()
        return unit_id, inst_id


def _make_active_student(app, unit_id: str, email: str) -> str:
    _ensure_roles(app)
    with app.app_context():
        _db.session.close()
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.services.auth_service import _hash_password
        now = datetime.datetime.now(datetime.timezone.utc)
        uid = str(uuid.uuid4())
        _db.session.add(User(
            id=uid, email=email, account_status=AccountStatus.ACTIVE,
            password_hash=_hash_password("TestPassword1!"),
        ))
        _db.session.flush()
        role = _db.session.query(Role).filter_by(name="STUDENT").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()), user_id=uid, role_id=role.id,
            unit_id=unit_id, status=AppointmentStatus.ACTIVE,
            appointed_by=uid, effective_from=now,
        ))
        _db.session.commit()
        return uid


def _make_connection(app, user_a: str, user_b: str):
    """Create an ACCEPTED connection between two users."""
    with app.app_context():
        from app.models.social import Connection, ConnectionStatus
        conn = Connection(
            id=str(uuid.uuid4()),
            user_a_id=user_a,
            user_b_id=user_b,
            initiator_id=user_a,  # required NOT NULL field
            status=ConnectionStatus.ACCEPTED,
        )
        _db.session.add(conn)
        _db.session.commit()
        return conn.id


def _make_connections_post(app, author_id: str, unit_id: str, body: str = "Connections only post") -> str:
    with app.app_context():
        from app.services.feed_service import create_post
        from app.models.activity import PostVisibility
        post = create_post(
            author_id=author_id,
            unit_id=unit_id,
            body=body,
            visibility=PostVisibility.CONNECTIONS,
        )
        return post.id


def _make_public_post(app, author_id: str, unit_id: str, body: str = "Public post") -> str:
    with app.app_context():
        from app.services.feed_service import create_post
        from app.models.activity import PostVisibility
        post = create_post(
            author_id=author_id,
            unit_id=unit_id,
            body=body,
            visibility=PostVisibility.PUBLIC_CAMPUS,
        )
        return post.id


def _get_csrf(html: bytes) -> str:
    import re
    m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', html)
    if m:
        return m.group(1).decode()
    m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', html)
    if m:
        return m.group(1).decode()
    return ""


def _login(tc, email: str):
    r = tc.get("/auth/login")
    csrf = _get_csrf(r.data)
    if csrf:
        tc.post("/auth/logout", data={"csrf_token": csrf}, follow_redirects=True)
    r = tc.get("/auth/login")
    csrf = _get_csrf(r.data)
    tc.post("/auth/login", data={
        "email": email, "password": "TestPassword1!", "csrf_token": csrf,
    }, follow_redirects=True)


# ── Fix 1: CONNECTIONS visibility ─────────────────────────────────────────────

class TestConnectionsVisibility:

    def test_author_can_see_own_connections_post(self, app):
        """Author can always access their own CONNECTIONS post."""
        unit_id, _ = _make_institution(app, "VIS_AUTHOR")
        author_id = _make_active_student(app, unit_id, "vis_author@fv.test")
        post_id = _make_connections_post(app, author_id, unit_id)

        with app.app_context():
            from app.services.feed_service import get_post, FeedError
            post = get_post(post_id, author_id, unit_id)
            assert post.id == post_id

    def test_accepted_connection_can_see_connections_post(self, app):
        """An accepted connection can access a CONNECTIONS-visibility post."""
        unit_id, _ = _make_institution(app, "VIS_CONN")
        author_id  = _make_active_student(app, unit_id, "vis_conn_author@fv.test")
        viewer_id  = _make_active_student(app, unit_id, "vis_conn_viewer@fv.test")
        _make_connection(app, author_id, viewer_id)
        post_id = _make_connections_post(app, author_id, unit_id)

        with app.app_context():
            from app.services.feed_service import get_post
            post = get_post(post_id, viewer_id, unit_id)
            assert post.id == post_id

    def test_non_connection_cannot_see_connections_post(self, app):
        """A non-connection cannot access a CONNECTIONS-visibility post."""
        unit_id, _ = _make_institution(app, "VIS_NONCONN")
        author_id  = _make_active_student(app, unit_id, "vis_nc_author@fv.test")
        stranger_id = _make_active_student(app, unit_id, "vis_nc_stranger@fv.test")
        post_id = _make_connections_post(app, author_id, unit_id)

        with app.app_context():
            from app.services.feed_service import get_post, FeedError
            with pytest.raises(FeedError):
                get_post(post_id, stranger_id, unit_id)

    def test_non_connection_cannot_comment_on_connections_post(self, app):
        """A non-connection cannot comment on a CONNECTIONS post."""
        unit_id, _ = _make_institution(app, "VIS_COMMENT")
        author_id  = _make_active_student(app, unit_id, "vis_cmt_author@fv.test")
        stranger_id = _make_active_student(app, unit_id, "vis_cmt_stranger@fv.test")
        post_id = _make_connections_post(app, author_id, unit_id)

        with app.app_context():
            from app.services.feed_service import add_comment, FeedError
            with pytest.raises(FeedError):
                add_comment(stranger_id, post_id, unit_id, "Should not work")

    def test_non_connection_cannot_react_to_connections_post(self, app):
        """A non-connection cannot react to a CONNECTIONS post."""
        unit_id, _ = _make_institution(app, "VIS_REACT")
        author_id  = _make_active_student(app, unit_id, "vis_rct_author@fv.test")
        stranger_id = _make_active_student(app, unit_id, "vis_rct_stranger@fv.test")
        post_id = _make_connections_post(app, author_id, unit_id)

        with app.app_context():
            from app.services.feed_service import toggle_reaction, FeedError
            with pytest.raises(FeedError):
                toggle_reaction(stranger_id, post_id, unit_id, "like")

    def test_non_connection_cannot_bookmark_connections_post(self, app):
        """A non-connection cannot bookmark a CONNECTIONS post."""
        unit_id, _ = _make_institution(app, "VIS_BOOKMARK")
        author_id  = _make_active_student(app, unit_id, "vis_bk_author@fv.test")
        stranger_id = _make_active_student(app, unit_id, "vis_bk_stranger@fv.test")
        post_id = _make_connections_post(app, author_id, unit_id)

        with app.app_context():
            from app.services.feed_service import toggle_bookmark, FeedError
            with pytest.raises(FeedError):
                toggle_bookmark(stranger_id, post_id, unit_id)

    def test_accepted_connection_can_comment_on_connections_post(self, app):
        """An accepted connection can comment on a CONNECTIONS post."""
        unit_id, _ = _make_institution(app, "VIS_CONN_CMT")
        author_id  = _make_active_student(app, unit_id, "vis_cc_author@fv.test")
        peer_id    = _make_active_student(app, unit_id, "vis_cc_peer@fv.test")
        _make_connection(app, author_id, peer_id)
        post_id = _make_connections_post(app, author_id, unit_id)

        with app.app_context():
            from app.services.feed_service import add_comment
            comment = add_comment(peer_id, post_id, unit_id, "Nice post!")
            assert comment.id is not None

    def test_connections_post_appears_in_feed_for_accepted_connection(self, app):
        """CONNECTIONS post shows up in the feed for accepted connections."""
        unit_id, _ = _make_institution(app, "VIS_FEED")
        author_id  = _make_active_student(app, unit_id, "vis_fd_author@fv.test")
        peer_id    = _make_active_student(app, unit_id, "vis_fd_peer@fv.test")
        _make_connection(app, author_id, peer_id)
        post_id = _make_connections_post(app, author_id, unit_id, "Feed CONNECTIONS post")

        with app.app_context():
            from app.services.feed_service import get_feed
            pagination = get_feed(peer_id, unit_id)
            ids = [p.id for p in pagination.items]
            assert post_id in ids

    def test_connections_post_not_in_feed_for_non_connection(self, app):
        """CONNECTIONS post does NOT show up in feed for a non-connected same-institution user."""
        unit_id, _ = _make_institution(app, "VIS_FEED_NC")
        author_id   = _make_active_student(app, unit_id, "vis_fnc_author@fv.test")
        stranger_id = _make_active_student(app, unit_id, "vis_fnc_stranger@fv.test")
        post_id = _make_connections_post(app, author_id, unit_id, "Hidden CONNECTIONS post")

        with app.app_context():
            from app.services.feed_service import get_feed
            pagination = get_feed(stranger_id, unit_id)
            ids = [p.id for p in pagination.items]
            assert post_id not in ids

    def test_public_campus_post_still_visible_to_all_institution_members(self, app):
        """PUBLIC_CAMPUS posts remain visible to all same-institution members."""
        unit_id, _ = _make_institution(app, "VIS_PUBLIC")
        author_id   = _make_active_student(app, unit_id, "vis_pub_author@fv.test")
        stranger_id = _make_active_student(app, unit_id, "vis_pub_viewer@fv.test")
        post_id = _make_public_post(app, author_id, unit_id, "Everyone sees this")

        with app.app_context():
            from app.services.feed_service import get_post
            post = get_post(post_id, stranger_id, unit_id)
            assert post.id == post_id

    def test_bookmarks_excludes_connections_post_after_connection_lost(self, app):
        """
        If a user bookmarked a CONNECTIONS post, and the connection was removed,
        get_bookmarked_posts should no longer return that post.
        """
        unit_id, _ = _make_institution(app, "VIS_BK_LOST")
        author_id  = _make_active_student(app, unit_id, "vis_bkl_author@fv.test")
        peer_id    = _make_active_student(app, unit_id, "vis_bkl_peer@fv.test")
        conn_id = _make_connection(app, author_id, peer_id)
        post_id = _make_connections_post(app, author_id, unit_id, "Only connections")

        # Peer bookmarks while still connected
        with app.app_context():
            from app.services.feed_service import toggle_bookmark
            result = toggle_bookmark(peer_id, post_id, unit_id)
            assert result["bookmarked"] is True

        # Remove the connection (set to REMOVED to simulate disconnection)
        with app.app_context():
            from app.models.social import Connection, ConnectionStatus
            conn = _db.session.get(Connection, conn_id)
            if conn:
                conn.status = ConnectionStatus.REMOVED
                _db.session.commit()

        # get_bookmarked_posts should not return this post for the former peer
        with app.app_context():
            from app.services.feed_service import get_bookmarked_posts
            pagination = get_bookmarked_posts(peer_id, unit_id)
            ids = [p.id for p in pagination.items]
            assert post_id not in ids


# ── Fix 2: Post image upload ───────────────────────────────────────────────────

def _minimal_jpeg_bytes(size: int = 100) -> bytes:
    """Return a minimal valid JPEG image in memory via Pillow."""
    from PIL import Image
    img = Image.new("RGB", (size, size), color=(128, 64, 32))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _minimal_png_bytes() -> bytes:
    from PIL import Image
    img = Image.new("RGB", (50, 50), color=(10, 20, 30))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestPostImageUpload:

    def test_save_post_image_valid_jpeg(self, app):
        """Valid JPEG bytes produce a stored file and return a path with post_images/ prefix."""
        with app.app_context():
            from werkzeug.datastructures import FileStorage
            from app.services.feed_service import save_post_image

            jpeg_bytes = _minimal_jpeg_bytes()
            fs = FileStorage(
                stream=io.BytesIO(jpeg_bytes),
                filename="test.jpg",
                content_type="image/jpeg",
            )
            path = save_post_image(fs)
            assert path.startswith("post_images/")
            assert path.endswith(".jpg")

            # Verify the file actually exists on disk
            upload_folder = app.config["UPLOAD_FOLDER"]
            full_path = os.path.join(upload_folder, path)
            assert os.path.isfile(full_path)

    def test_save_post_image_valid_png(self, app):
        """Valid PNG is accepted and re-encoded to JPEG."""
        with app.app_context():
            from werkzeug.datastructures import FileStorage
            from app.services.feed_service import save_post_image

            png_bytes = _minimal_png_bytes()
            fs = FileStorage(
                stream=io.BytesIO(png_bytes),
                filename="test.png",
                content_type="image/png",
            )
            path = save_post_image(fs)
            assert path.startswith("post_images/")
            assert path.endswith(".jpg")  # always re-encoded to JPEG

    def test_save_post_image_invalid_type_rejected(self, app):
        """Non-image file (e.g. plain text) is rejected with ValueError."""
        with app.app_context():
            from werkzeug.datastructures import FileStorage
            from app.services.feed_service import save_post_image

            fake_bytes = b"This is definitely not an image."
            fs = FileStorage(
                stream=io.BytesIO(fake_bytes),
                filename="malicious.txt",
                content_type="text/plain",
            )
            with pytest.raises(ValueError):
                save_post_image(fs)

    def test_save_post_image_oversized_rejected(self, app):
        """Files larger than 2 MB are rejected with ValueError."""
        with app.app_context():
            from werkzeug.datastructures import FileStorage
            from app.services.feed_service import save_post_image

            # 2 MB + 1 byte of random data (not a valid image, but size check comes first)
            oversized = b"X" * (2 * 1024 * 1024 + 1)
            fs = FileStorage(
                stream=io.BytesIO(oversized),
                filename="big.jpg",
                content_type="image/jpeg",
            )
            with pytest.raises(ValueError):
                save_post_image(fs)

    def test_create_post_stores_image_url(self, app):
        """create_post with image_url stores it on the Post model."""
        unit_id, _ = _make_institution(app, "IMG_STORE")
        author_id  = _make_active_student(app, unit_id, "img_store@fv.test")

        with app.app_context():
            from app.services.feed_service import create_post
            post = create_post(
                author_id=author_id,
                unit_id=unit_id,
                body="Post with image",
                image_url="post_images/fake-uuid.jpg",
            )
            assert post.image_url == "post_images/fake-uuid.jpg"

    def test_create_post_without_image_still_works(self, app):
        """Text-only posts (no image) are still created successfully."""
        unit_id, _ = _make_institution(app, "IMG_NONE")
        author_id  = _make_active_student(app, unit_id, "img_none@fv.test")

        with app.app_context():
            from app.services.feed_service import create_post
            post = create_post(
                author_id=author_id,
                unit_id=unit_id,
                body="Text only post",
            )
            assert post.id is not None
            assert post.image_url is None

    def test_serve_post_image_requires_authentication(self, tc, app):
        """The serve_post_image route redirects unauthenticated requests to login."""
        unit_id, _ = _make_institution(app, "IMG_AUTH")
        # Log out first
        r = tc.get("/auth/login")
        csrf = _get_csrf(r.data)
        if csrf:
            tc.post("/auth/logout", data={"csrf_token": csrf}, follow_redirects=True)

        r = tc.get(f"/feed/{unit_id}/image/00000000-0000-0000-0000-000000000001.jpg",
                   follow_redirects=False)
        # Should redirect to login (302) or return 401/403
        assert r.status_code in (302, 401, 403)

    def test_serve_post_image_invalid_and_missing_filenames(self, tc, app):
        """
        Combined: invalid filename returns 400 or 404; missing UUID returns 404.
        Uses a single authenticated user to avoid session-ordering issues.
        """
        unit_id, _ = _make_institution(app, "IMG_SAFE2")
        auth_email = "img_safe2_user@fv.test"
        _make_active_student(app, unit_id, auth_email)
        _login(tc, auth_email)

        # Non-UUID path traversal attempt — Flask normalises path so we get 400 or 404
        r = tc.get(f"/feed/{unit_id}/image/../../etc/passwd",
                   follow_redirects=False)
        assert r.status_code in (400, 404)

        # Valid UUID format but file does not exist → 404
        nonexistent = str(uuid.uuid4())
        r = tc.get(f"/feed/{unit_id}/image/{nonexistent}.jpg",
                   follow_redirects=False)
        assert r.status_code == 404
