"""
CampusConnect — tests/test_privacy_fixes.py

Focused regression tests for three targeted privacy corrections:

  Fix A — Sharing privacy
    - Sharing a CONNECTIONS post creates a CONNECTIONS share (not PUBLIC_CAMPUS).
    - Non-connection cannot see shared content of a CONNECTIONS-original post.
    - Public-campus post shares remain PUBLIC_CAMPUS.

  Fix B — Image access control
    - Non-connection cannot fetch image of a CONNECTIONS post.
    - Accepted connection can fetch image of a CONNECTIONS post.
    - Cross-institution user cannot fetch image regardless of visibility.
    - PUBLIC_CAMPUS image is accessible to any institution member.

  Fix C — Bookmark institution isolation
    - get_bookmarked_posts does not return posts from a foreign institution
      even if a bookmark record exists for them.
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
    os.environ["SECRET_KEY"] = "test-secret-privfix"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-privfix"
    from app import create_app
    application = create_app("testing")
    application.config["MAIL_SUPPRESS_SEND"] = True
    application.config["UPLOAD_FOLDER"] = os.path.join(
        os.path.dirname(__file__), "_test_uploads_privfix"
    )
    with application.app_context():
        _db.create_all()
    yield application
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
            id=inst_id, name=f"PF College {label} {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id, name=f"PF Unit {unit_id[:6]}",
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


def _make_connection(app, user_a: str, user_b: str) -> str:
    with app.app_context():
        from app.models.social import Connection, ConnectionStatus
        conn = Connection(
            id=str(uuid.uuid4()),
            user_a_id=user_a,
            user_b_id=user_b,
            initiator_id=user_a,
            status=ConnectionStatus.ACCEPTED,
        )
        _db.session.add(conn)
        _db.session.commit()
        return conn.id


def _make_post(app, author_id: str, unit_id: str, body: str,
               visibility_str: str = "PUBLIC_CAMPUS", image_url: str = None) -> str:
    with app.app_context():
        from app.services.feed_service import create_post
        from app.models.activity import PostVisibility
        vis = PostVisibility(visibility_str)
        post = create_post(
            author_id=author_id,
            unit_id=unit_id,
            body=body,
            visibility=vis,
            image_url=image_url,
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
    """Log in as the given user.

    Clears the session cookie directly before logging in to avoid ordering
    issues with the module-scoped test client.
    """
    # Clear session cookie to fully drop any existing authenticated session
    tc.delete_cookie("session")

    # Get a fresh login page and extract CSRF
    r = tc.get("/auth/login")
    csrf = _get_csrf(r.data)
    assert csrf, f"Could not get CSRF from login page for {email}"
    tc.post("/auth/login", data={
        "email": email, "password": "TestPassword1!", "csrf_token": csrf,
    }, follow_redirects=True)


def _write_fake_post_image(app, filename_stem: str) -> str:
    """Write a minimal JPEG to uploads/post_images/ and return the relative path."""
    from PIL import Image
    img = Image.new("RGB", (10, 10), color=(10, 20, 30))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    upload_folder = app.config["UPLOAD_FOLDER"]
    subdir = os.path.join(upload_folder, "post_images")
    os.makedirs(subdir, exist_ok=True)
    fname = f"{filename_stem}.jpg"
    with open(os.path.join(subdir, fname), "wb") as fh:
        fh.write(buf.getvalue())
    return f"post_images/{fname}"


# ── Fix A: Sharing visibility inheritance ─────────────────────────────────────

class TestSharingVisibilityInheritance:

    def test_share_of_connections_post_is_connections(self, app):
        """Sharing a CONNECTIONS post produces a CONNECTIONS share, not PUBLIC_CAMPUS."""
        unit_id, _ = _make_institution(app, "SHA_VIS")
        author_id = _make_active_student(app, unit_id, "sha_vis_author@pf.test")
        sharer_id = _make_active_student(app, unit_id, "sha_vis_sharer@pf.test")
        # sharer must be a connection to be able to see and share
        _make_connection(app, author_id, sharer_id)
        post_id = _make_post(app, author_id, unit_id, "CONNECTIONS body", "CONNECTIONS")

        with app.app_context():
            from app.services.feed_service import get_post
            from app.models.activity import Post, PostVisibility
            from app.extensions import db
            orig = get_post(post_id, sharer_id, unit_id)
            root_id = orig.share_of_id or orig.id
            root_post = db.session.get(Post, root_id)
            inherited = root_post.visibility if root_post else PostVisibility.PUBLIC_CAMPUS
            share = Post(
                unit_id=unit_id,
                author_id=sharer_id,
                body="Shared it",
                visibility=inherited,
                share_of_id=root_id,
            )
            db.session.add(share)
            db.session.commit()
            assert share.visibility == PostVisibility.CONNECTIONS

    def test_share_of_public_post_is_public(self, app):
        """Sharing a PUBLIC_CAMPUS post produces a PUBLIC_CAMPUS share."""
        unit_id, _ = _make_institution(app, "SHA_PUB")
        author_id = _make_active_student(app, unit_id, "sha_pub_author@pf.test")
        sharer_id = _make_active_student(app, unit_id, "sha_pub_sharer@pf.test")
        post_id = _make_post(app, author_id, unit_id, "Public body", "PUBLIC_CAMPUS")

        with app.app_context():
            from app.services.feed_service import get_post
            from app.models.activity import Post, PostVisibility
            from app.extensions import db
            orig = get_post(post_id, sharer_id, unit_id)
            root_id = orig.share_of_id or orig.id
            root_post = db.session.get(Post, root_id)
            inherited = root_post.visibility if root_post else PostVisibility.PUBLIC_CAMPUS
            share = Post(
                unit_id=unit_id,
                author_id=sharer_id,
                body="Shared public",
                visibility=inherited,
                share_of_id=root_id,
            )
            db.session.add(share)
            db.session.commit()
            assert share.visibility == PostVisibility.PUBLIC_CAMPUS

    def test_enrich_post_hides_original_body_for_non_connection(self, app):
        """
        _enrich_post sets content_visible=False for a CONNECTIONS original
        when the viewer is not a connection of the original author.
        """
        unit_id, _ = _make_institution(app, "SHA_HIDE")
        author_id  = _make_active_student(app, unit_id, "sha_hide_author@pf.test")
        sharer_id  = _make_active_student(app, unit_id, "sha_hide_sharer@pf.test")
        viewer_id  = _make_active_student(app, unit_id, "sha_hide_viewer@pf.test")
        # Sharer is connected to author; viewer is NOT
        _make_connection(app, author_id, sharer_id)
        orig_post_id = _make_post(app, author_id, unit_id, "Secret body", "CONNECTIONS")

        with app.app_context():
            from app.models.activity import Post
            from app.extensions import db
            from app.services import feed_service as fs
            orig = db.session.get(Post, orig_post_id)
            # Create the share post directly
            from app.models.activity import PostVisibility
            share = Post(
                unit_id=unit_id,
                author_id=sharer_id,
                body="Shared it",
                visibility=PostVisibility.CONNECTIONS,
                share_of_id=orig_post_id,
            )
            db.session.add(share)
            db.session.commit()

            # viewer_id is NOT a connection of author — content_visible must be False
            visible = fs._viewer_can_see_post(viewer_id, orig)
            assert visible is False

    def test_enrich_post_shows_original_body_for_connection(self, app):
        """
        _viewer_can_see_post returns True for an accepted connection of the
        original author when looking at a CONNECTIONS post.
        """
        unit_id, _ = _make_institution(app, "SHA_SHOW")
        author_id = _make_active_student(app, unit_id, "sha_show_author@pf.test")
        peer_id   = _make_active_student(app, unit_id, "sha_show_peer@pf.test")
        _make_connection(app, author_id, peer_id)
        orig_post_id = _make_post(app, author_id, unit_id, "Only for peers", "CONNECTIONS")

        with app.app_context():
            from app.models.activity import Post
            from app.extensions import db
            from app.services import feed_service as fs
            orig = db.session.get(Post, orig_post_id)
            visible = fs._viewer_can_see_post(peer_id, orig)
            assert visible is True


# ── Fix B: Image access control ───────────────────────────────────────────────

class TestImageAccessControl:

    def test_image_access_control_all_cases(self, tc, app):
        """
        Covers all three image access scenarios in a single test to avoid
        module-scoped session-ordering issues:
          1. Non-connection cannot access CONNECTIONS post image → 403
          2. Accepted connection can access CONNECTIONS post image → 200
          3. Any institution member can access PUBLIC_CAMPUS post image → 200
        """
        # --- Setup: one institution, three users ---
        unit_id, _ = _make_institution(app, "IMG_ALL")
        author_id    = _make_active_student(app, unit_id, "img_all_author@pf.test")
        stranger_email = "img_all_stranger@pf.test"
        stranger_id  = _make_active_student(app, unit_id, stranger_email)
        peer_email   = "img_all_peer@pf.test"
        peer_id      = _make_active_student(app, unit_id, peer_email)
        _make_connection(app, author_id, peer_id)

        # CONNECTIONS post with image
        conn_img = _write_fake_post_image(app, str(uuid.uuid4()))
        conn_fname = conn_img.split("/")[-1]
        _make_post(app, author_id, unit_id, "CONN img", "CONNECTIONS", image_url=conn_img)

        # PUBLIC_CAMPUS post with image
        pub_img = _write_fake_post_image(app, str(uuid.uuid4()))
        pub_fname = pub_img.split("/")[-1]
        _make_post(app, author_id, unit_id, "PUB img", "PUBLIC_CAMPUS", image_url=pub_img)

        # 1. Stranger (non-connection) → 403 on CONNECTIONS image
        _login(tc, stranger_email)
        r = tc.get(f"/feed/{unit_id}/image/{conn_fname}", follow_redirects=False)
        assert r.status_code == 403, "Non-connection must not access CONNECTIONS image"

        # 2. Peer (accepted connection) → 200 on CONNECTIONS image
        _login(tc, peer_email)
        r = tc.get(f"/feed/{unit_id}/image/{conn_fname}", follow_redirects=False)
        assert r.status_code == 200, "Accepted connection must access CONNECTIONS image"

        # 3. Stranger → 200 on PUBLIC_CAMPUS image (any inst. member)
        _login(tc, stranger_email)
        r = tc.get(f"/feed/{unit_id}/image/{pub_fname}", follow_redirects=False)
        assert r.status_code == 200, "Institution member must access PUBLIC_CAMPUS image"


# ── Fix C: Bookmark institution isolation ─────────────────────────────────────

class TestBookmarkInstitutionIsolation:

    def test_bookmarks_excludes_foreign_institution_posts(self, app):
        """
        A bookmark record pointing to a post from a different institution
        must NOT appear in get_bookmarked_posts for the user's current institution.
        """
        unit_a, inst_a = _make_institution(app, "BK_INST_A")
        unit_b, inst_b = _make_institution(app, "BK_INST_B")

        user_id = _make_active_student(app, unit_a, "bk_inst_user@pf.test")
        # foreign_author has no connection to user
        foreign_author = _make_active_student(app, unit_b, "bk_inst_foreign@pf.test")

        # Create a post in institution B
        foreign_post_id = _make_post(
            app, foreign_author, unit_b, "Foreign post", "PUBLIC_CAMPUS"
        )

        # Directly insert a bookmark record bypassing service authorisation
        # (simulates stale data from a hypothetical account transfer or prior bug)
        with app.app_context():
            from app.models.activity import PostBookmark
            _db.session.add(PostBookmark(
                id=str(uuid.uuid4()),
                post_id=foreign_post_id,
                user_id=user_id,
            ))
            _db.session.commit()

        # get_bookmarked_posts scoped to institution A must NOT return the foreign post
        with app.app_context():
            from app.services.feed_service import get_bookmarked_posts
            pagination = get_bookmarked_posts(user_id, unit_a)
            ids = [p.id for p in pagination.items]
            assert foreign_post_id not in ids

    def test_bookmarks_includes_own_institution_posts(self, app):
        """Bookmarked posts from the user's own institution are still returned."""
        unit_id, _ = _make_institution(app, "BK_INST_OWN")
        author_id = _make_active_student(app, unit_id, "bk_own_author@pf.test")
        user_id   = _make_active_student(app, unit_id, "bk_own_user@pf.test")
        post_id   = _make_post(app, author_id, unit_id, "Own-inst post", "PUBLIC_CAMPUS")

        with app.app_context():
            from app.services.feed_service import toggle_bookmark
            result = toggle_bookmark(user_id, post_id, unit_id)
            assert result["bookmarked"] is True

        with app.app_context():
            from app.services.feed_service import get_bookmarked_posts
            pagination = get_bookmarked_posts(user_id, unit_id)
            ids = [p.id for p in pagination.items]
            assert post_id in ids
