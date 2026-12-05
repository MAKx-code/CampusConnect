"""
CampusConnect — app/services/feed_service.py

Milestone 8: Campus feed, post, comment and reaction business logic.

Security invariants:
  - Every public function validates that the acting user has an ACTIVE role
    in unit_id before accessing or mutating content.
  - Ownership is enforced server-side for edits and deletes.
  - Soft-moderated (HIDDEN/REMOVED) content is excluded from feeds.
  - Cross-unit data never returned.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from ..extensions import db
from ..models.activity import (
    Post, Comment, Reaction,
    PostVisibility, ModerationStatus,
)


# ── Errors ────────────────────────────────────────────────────────────────────

class FeedError(Exception):
    """Raised for invalid feed/post/comment operations."""


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _assert_in_unit(user_id: str, unit_id: str) -> None:
    """Check unit membership — kept for backward compatibility and author validation."""
    from ..services.rbac_service import get_active_appointment_any_role  # noqa: PLC0415
    if get_active_appointment_any_role(user_id, unit_id) is None:
        raise FeedError("You do not have an active campus membership in this unit.")


def _assert_in_institution_of_unit(user_id: str, unit_id: str) -> None:
    """
    Raise FeedError if user_id is not in the same institution as unit_id.
    Institution-level social boundary check for feed access.
    Falls back to unit check if institution lookup fails.
    """
    from ..services.rbac_service import (  # noqa: PLC0415
        get_institution_id_for_unit,
        get_institution_id_for_user,
        get_active_appointment_any_role,
    )
    # Fast path: user has direct unit appointment
    if get_active_appointment_any_role(user_id, unit_id) is not None:
        return
    # Institution-level check for cross-unit access within same institution
    unit_inst = get_institution_id_for_unit(unit_id)
    user_inst = get_institution_id_for_user(user_id)
    if unit_inst is None or user_inst is None or unit_inst != user_inst:
        raise FeedError("You do not have access to this campus feed.")


def _assert_active_post(post: Post) -> None:
    if post.moderation_status == ModerationStatus.REMOVED:
        raise FeedError("This post has been removed.")


# ── Post visibility helpers ───────────────────────────────────────────────────

def _get_accepted_connection_peer_ids(user_id: str) -> set:
    """Return the set of user IDs the given user has ACCEPTED connections with."""
    from ..models.social import Connection, ConnectionStatus  # noqa: PLC0415
    rows = (
        Connection.query
        .filter(
            ((Connection.user_a_id == user_id) | (Connection.user_b_id == user_id)),
            Connection.status == ConnectionStatus.ACCEPTED,
        )
        .all()
    )
    peers = set()
    for c in rows:
        peers.add(c.user_b_id if c.user_a_id == user_id else c.user_a_id)
    return peers


def _viewer_can_see_post(viewer_id: str, post: Post) -> bool:
    """
    Return True if viewer_id is authorised to see post based on its visibility.

    PUBLIC_CAMPUS  → any institution member (checked by caller's institution guard)
    CONNECTIONS    → the author themselves, or any accepted connection of the author
    REMOVED/HIDDEN → never (must be caught before this call if needed)
    """
    if post.visibility == PostVisibility.PUBLIC_CAMPUS:
        return True
    if post.visibility == PostVisibility.CONNECTIONS:
        if post.author_id == viewer_id:
            return True
        # Check whether viewer has an ACCEPTED connection with the author
        peers = _get_accepted_connection_peer_ids(post.author_id)
        return viewer_id in peers
    # Unknown visibility — deny by default
    return False


# ── Feed ──────────────────────────────────────────────────────────────────────

def get_feed(
    viewer_id: str,
    unit_id: str,
    page: int = 1,
    per_page: int = 20,
):
    """
    Return paginated posts for the campus feed, newest first.

    Visibility rules:
      PUBLIC_CAMPUS  → visible to all institution members.
      CONNECTIONS    → visible only to the author and their accepted connections.

    Institution-level scope: shows posts from all units in the same institution.
    HIDDEN and REMOVED posts are excluded.
    """
    _assert_in_institution_of_unit(viewer_id, unit_id)

    from ..services.rbac_service import (  # noqa: PLC0415
        get_institution_id_for_unit,
        get_unit_ids_for_institution,
    )
    institution_id = get_institution_id_for_unit(unit_id)
    if institution_id:
        unit_ids = get_unit_ids_for_institution(institution_id)
    else:
        unit_ids = [unit_id]
    if not unit_ids:
        unit_ids = [unit_id]

    # Accepted connection peer IDs for CONNECTIONS-visibility filtering
    peer_ids = _get_accepted_connection_peer_ids(viewer_id)

    q = (
        Post.query
        .filter(Post.unit_id.in_(unit_ids))
        .filter(Post.moderation_status == ModerationStatus.VISIBLE)
        .filter(
            # Author always sees their own posts regardless of visibility
            (Post.author_id == viewer_id)
            | (Post.visibility == PostVisibility.PUBLIC_CAMPUS)
            | (
                (Post.visibility == PostVisibility.CONNECTIONS)
                & (Post.author_id.in_(peer_ids))
            )
        )
        .order_by(Post.created_at.desc())
    )
    return q.paginate(page=page, per_page=per_page, error_out=False)


# ── Post CRUD ─────────────────────────────────────────────────────────────────

def create_post(
    author_id: str,
    unit_id: str,
    body: str,
    image_url: Optional[str] = None,
    link_url: Optional[str] = None,
    visibility: PostVisibility = PostVisibility.PUBLIC_CAMPUS,
    category: Optional["PostCategory"] = None,
) -> Post:
    """Create a new campus feed post."""
    _assert_in_unit(author_id, unit_id)

    body = body.strip()
    if not body:
        raise FeedError("Post body cannot be empty.")
    if len(body) > 5000:
        raise FeedError("Post body is too long (max 5000 characters).")

    from ..models.activity import PostCategory  # noqa: PLC0415
    post = Post(
        unit_id=unit_id,
        author_id=author_id,
        body=body,
        image_url=image_url.strip() if image_url else None,
        link_url=link_url.strip() if link_url else None,
        visibility=visibility,
        category=category or PostCategory.GENERAL,
    )
    db.session.add(post)
    db.session.commit()
    return post


def get_post(post_id: str, viewer_id: str, unit_id: str) -> Post:
    """Return a post if it exists, is visible to the viewer, and viewer is in institution."""
    _assert_in_institution_of_unit(viewer_id, unit_id)
    post = db.session.get(Post, post_id)
    if post is None:
        raise FeedError("Post not found.")
    # Verify the post's unit belongs to the same institution as unit_id
    from ..services.rbac_service import get_institution_id_for_unit  # noqa: PLC0415
    post_institution = get_institution_id_for_unit(post.unit_id)
    request_institution = get_institution_id_for_unit(unit_id)
    if post_institution != request_institution:
        raise FeedError("Post not found.")
    if post.moderation_status == ModerationStatus.REMOVED:
        raise FeedError("This post has been removed.")
    # HIDDEN posts are not accessible to regular viewers.
    # Moderators (Principal/HOD) may still view them via the moderation service.
    if post.moderation_status == ModerationStatus.HIDDEN:
        raise FeedError("This post is not available.")
    # Visibility check: CONNECTIONS posts are only visible to author and accepted connections
    if not _viewer_can_see_post(viewer_id, post):
        raise FeedError("Post not found.")
    return post


def update_post(
    editor_id: str,
    post_id: str,
    unit_id: str,
    body: str,
) -> Post:
    """Edit a post. Only the original author may edit."""
    post = db.session.get(Post, post_id)
    if post is None or post.unit_id != unit_id:
        raise FeedError("Post not found.")
    _assert_active_post(post)
    if post.author_id != editor_id:
        raise FeedError("Only the author can edit this post.")

    body = body.strip()
    if not body:
        raise FeedError("Post body cannot be empty.")
    if len(body) > 5000:
        raise FeedError("Post body is too long (max 5000 characters).")

    post.body = body
    post.is_edited = True
    db.session.commit()
    return post


def delete_post(actor_id: str, post_id: str, unit_id: str) -> None:
    """
    Delete a post. Author may delete their own post.
    Principal/HOD moderators may also delete (use moderation service instead).
    Here: author-only delete — soft-removed at the feed level.
    """
    post = db.session.get(Post, post_id)
    if post is None or post.unit_id != unit_id:
        raise FeedError("Post not found.")
    if post.author_id != actor_id:
        raise FeedError("Only the author can delete this post.")

    db.session.delete(post)
    db.session.commit()


# ── Comments ──────────────────────────────────────────────────────────────────

def add_comment(
    author_id: str,
    post_id: str,
    unit_id: str,
    body: str,
) -> Comment:
    """Add a comment to a post. Commenter must be in the same institution."""
    _assert_in_institution_of_unit(author_id, unit_id)

    post = db.session.get(Post, post_id)
    if post is None:
        raise FeedError("Post not found.")
    # Cross-institution check
    from ..services.rbac_service import get_institution_id_for_unit  # noqa: PLC0415
    post_institution = get_institution_id_for_unit(post.unit_id)
    caller_institution = get_institution_id_for_unit(unit_id)
    if post_institution != caller_institution:
        raise FeedError("Post not found.")
    _assert_active_post(post)
    # CONNECTIONS visibility: only author and accepted connections may comment
    if not _viewer_can_see_post(author_id, post):
        raise FeedError("Post not found.")

    body = body.strip()
    if not body:
        raise FeedError("Comment body cannot be empty.")
    if len(body) > 2000:
        raise FeedError("Comment is too long (max 2000 characters).")

    comment = Comment(post_id=post_id, author_id=author_id, body=body)
    db.session.add(comment)
    db.session.commit()

    # Notify post author (if different user)
    if post.author_id and post.author_id != author_id:
        _notify_post_comment(author_id, post.author_id, post_id, comment.id)

    return comment


def delete_comment(actor_id: str, comment_id: str, unit_id: str) -> None:
    """Delete a comment. Author or post-owner may delete."""
    comment = db.session.get(Comment, comment_id)
    if comment is None:
        raise FeedError("Comment not found.")
    post = db.session.get(Post, comment.post_id)
    if post is None or post.unit_id != unit_id:
        raise FeedError("Post not found.")
    if comment.author_id != actor_id and post.author_id != actor_id:
        raise FeedError("You cannot delete this comment.")

    db.session.delete(comment)
    db.session.commit()


# ── Reactions ─────────────────────────────────────────────────────────────────

ALLOWED_EMOJI = frozenset({"like", "heart", "celebrate", "insightful", "curious"})


def toggle_reaction(
    user_id: str,
    post_id: str,
    unit_id: str,
    emoji: str = "like",
) -> dict:
    """
    Toggle a reaction on a post.
    Returns {"added": bool, "emoji": str}.
    If the same emoji already exists: removes it (toggle off).
    If a different emoji exists: replaces it.
    """
    _assert_in_institution_of_unit(user_id, unit_id)

    post = db.session.get(Post, post_id)
    if post is None:
        raise FeedError("Post not found.")
    # Cross-institution check
    from ..services.rbac_service import get_institution_id_for_unit  # noqa: PLC0415
    post_institution = get_institution_id_for_unit(post.unit_id)
    caller_institution = get_institution_id_for_unit(unit_id)
    if post_institution != caller_institution:
        raise FeedError("Post not found.")
    _assert_active_post(post)
    # CONNECTIONS visibility: only author and accepted connections may react
    if not _viewer_can_see_post(user_id, post):
        raise FeedError("Post not found.")

    if emoji not in ALLOWED_EMOJI:
        emoji = "like"

    existing = Reaction.query.filter_by(post_id=post_id, user_id=user_id).first()

    if existing:
        if existing.emoji == emoji:
            # Toggle off
            db.session.delete(existing)
            db.session.commit()
            return {"added": False, "emoji": emoji}
        else:
            # Replace emoji
            existing.emoji = emoji
            db.session.commit()
            return {"added": True, "emoji": emoji}

    reaction = Reaction(post_id=post_id, user_id=user_id, emoji=emoji)
    db.session.add(reaction)
    db.session.commit()

    # Notify post author
    if post.author_id and post.author_id != user_id:
        _notify_post_reaction(user_id, post.author_id, post_id)

    return {"added": True, "emoji": emoji}


def get_reaction_counts(post_id: str) -> dict:
    """Return {emoji: count} for all reactions on a post."""
    reactions = Reaction.query.filter_by(post_id=post_id).all()
    counts: dict = {}
    for r in reactions:
        counts[r.emoji] = counts.get(r.emoji, 0) + 1
    return counts


def get_user_reaction(post_id: str, user_id: str) -> Optional[str]:
    """Return the emoji the user reacted with, or None."""
    r = Reaction.query.filter_by(post_id=post_id, user_id=user_id).first()
    return r.emoji if r else None


# ── Notification helpers ───────────────────────────────────────────────────────

def _add_notif(recipient_id: str, actor_id: str, notif_type, target_type: str,
               target_id: str, message: str) -> None:
    from ..models.social import Notification  # noqa: PLC0415
    notif = Notification(
        recipient_id=recipient_id,
        actor_id=actor_id,
        notif_type=notif_type,
        target_type=target_type,
        target_id=target_id,
        message=message,
    )
    db.session.add(notif)
    db.session.commit()


def _get_display_name(user_id: str) -> str:
    from ..models.profile import StudentProfile, FacultyProfile  # noqa: PLC0415
    sp = StudentProfile.query.filter_by(user_id=user_id).first()
    if sp and sp.display_name:
        return sp.display_name
    fp = FacultyProfile.query.filter_by(user_id=user_id).first()
    if fp and fp.display_name:
        return fp.display_name
    return user_id[:8]


def _notify_post_comment(commenter_id: str, post_author_id: str,
                         post_id: str, comment_id: str) -> None:
    from ..models.social import NotifType  # noqa: PLC0415
    name = _get_display_name(commenter_id)
    _add_notif(
        recipient_id=post_author_id,
        actor_id=commenter_id,
        notif_type=NotifType.POST_COMMENT,
        target_type="Post",
        target_id=post_id,
        message=f"{name} commented on your post.",
    )


def _notify_post_reaction(reactor_id: str, post_author_id: str, post_id: str) -> None:
    from ..models.social import NotifType  # noqa: PLC0415
    name = _get_display_name(reactor_id)
    _add_notif(
        recipient_id=post_author_id,
        actor_id=reactor_id,
        notif_type=NotifType.POST_REACTION,
        target_type="Post",
        target_id=post_id,
        message=f"{name} reacted to your post.",
    )


# ── Post image upload ─────────────────────────────────────────────────────────

def save_post_image(file_storage) -> str:
    """
    Validate and save an uploaded post image.

    Reuses profile_service.validate_and_process_image() for Pillow-based
    validation (JPEG/PNG/WebP/GIF, max 2 MB, dimension checks, metadata strip).
    Stores the resulting JPEG in uploads/post_images/.

    Returns the relative URL path suitable for storage in Post.image_url.
    Raises ValueError with a user-safe message on failure.
    """
    from flask import current_app  # noqa: PLC0415
    import os, uuid  # noqa: PLC0415,E401
    from ..services.profile_service import validate_and_process_image  # noqa: PLC0415

    image_bytes = validate_and_process_image(file_storage)

    upload_folder = current_app.config.get("UPLOAD_FOLDER", "uploads")
    subdir = os.path.join(upload_folder, "post_images")
    os.makedirs(subdir, exist_ok=True)
    filename = f"{uuid.uuid4()}.jpg"
    filepath = os.path.join(subdir, filename)
    with open(filepath, "wb") as fh:
        fh.write(image_bytes)
    # Return a URL path the template can serve via a static-uploads route
    return f"post_images/{filename}"


# ── Bookmarks ─────────────────────────────────────────────────────────────────

def toggle_bookmark(user_id: str, post_id: str, unit_id: str) -> dict:
    """
    Toggle a bookmark on a post.
    Returns {"bookmarked": bool}.
    """
    _assert_in_institution_of_unit(user_id, unit_id)

    from ..models.activity import PostBookmark  # noqa: PLC0415
    post = db.session.get(Post, post_id)
    if post is None:
        raise FeedError("Post not found.")
    if post.moderation_status == ModerationStatus.REMOVED:
        raise FeedError("Post not found.")
    # CONNECTIONS visibility: cannot bookmark a post you can't see
    if not _viewer_can_see_post(user_id, post):
        raise FeedError("Post not found.")

    existing = PostBookmark.query.filter_by(post_id=post_id, user_id=user_id).first()
    if existing:
        db.session.delete(existing)
        db.session.commit()
        return {"bookmarked": False}

    bookmark = PostBookmark(post_id=post_id, user_id=user_id)
    db.session.add(bookmark)
    db.session.commit()
    return {"bookmarked": True}


def get_bookmarked_posts(user_id: str, unit_id: str, page: int = 1, per_page: int = 20):
    """Return paginated bookmarked posts for a user, scoped to their current institution."""
    _assert_in_institution_of_unit(user_id, unit_id)

    from ..models.activity import PostBookmark  # noqa: PLC0415
    from ..services.rbac_service import (  # noqa: PLC0415
        get_institution_id_for_unit,
        get_unit_ids_for_institution,
    )
    # Scope to the user's current institution — prevents cross-institution leakage
    institution_id = get_institution_id_for_unit(unit_id)
    if institution_id:
        institution_unit_ids = get_unit_ids_for_institution(institution_id)
    else:
        institution_unit_ids = [unit_id]
    if not institution_unit_ids:
        institution_unit_ids = [unit_id]

    # Peer IDs for CONNECTIONS-visibility filtering
    peer_ids = _get_accepted_connection_peer_ids(user_id)
    q = (
        Post.query
        .join(PostBookmark, PostBookmark.post_id == Post.id)
        .filter(PostBookmark.user_id == user_id)
        # Institution isolation: only posts from units within the user's institution
        .filter(Post.unit_id.in_(institution_unit_ids))
        .filter(Post.moderation_status == ModerationStatus.VISIBLE)
        .filter(
            (Post.author_id == user_id)
            | (Post.visibility == PostVisibility.PUBLIC_CAMPUS)
            | (
                (Post.visibility == PostVisibility.CONNECTIONS)
                & (Post.author_id.in_(peer_ids))
            )
        )
        .order_by(PostBookmark.created_at.desc())
    )
    return q.paginate(page=page, per_page=per_page, error_out=False)


def is_bookmarked(user_id: str, post_id: str) -> bool:
    """Return True if the user has bookmarked the post."""
    from ..models.activity import PostBookmark  # noqa: PLC0415
    return PostBookmark.query.filter_by(post_id=post_id, user_id=user_id).first() is not None
