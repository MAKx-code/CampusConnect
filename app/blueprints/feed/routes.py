"""
CampusConnect — app/blueprints/feed/routes.py

Campus Feed routes.

GET  /feed/<unit_id>/                             — feed list (paginated)
GET  /feed/<unit_id>/post/<post_id>               — post detail + comments
POST /feed/<unit_id>/create                       — create post (multipart)
GET  /feed/<unit_id>/image/<filename>             — serve post image
POST /feed/<unit_id>/post/<post_id>/edit          — edit post
POST /feed/<unit_id>/post/<post_id>/delete        — delete post
POST /feed/<unit_id>/post/<post_id>/comment       — add comment
POST /feed/<unit_id>/post/<post_id>/comment/<cid>/delete — delete comment
POST /feed/<unit_id>/post/<post_id>/react         — toggle reaction
"""

from __future__ import annotations

import os
import re

from flask import render_template, redirect, url_for, request, flash, abort, jsonify, send_file, current_app
from flask_login import current_user

from . import feed_bp
from ...services.rbac_service import require_active_user, get_active_appointment_any_role
from ...services import feed_service as fs
from ...models.activity import PostVisibility


def _assert_in_unit(unit_id: str) -> None:
    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)


def _get_display_name(user_id: str) -> str:
    from ...models.profile import StudentProfile, FacultyProfile  # noqa: PLC0415
    sp = StudentProfile.query.filter_by(user_id=user_id).first()
    if sp and sp.display_name:
        return sp.display_name
    fp = FacultyProfile.query.filter_by(user_id=user_id).first()
    if fp and fp.display_name:
        return fp.display_name
    return user_id[:8]


def _get_author_meta(user_id: str, unit_id: str) -> dict:
    """
    Return display_name, photo_filename, and profile_url for a user in a unit.
    Used to enrich feed posts with clickable author info.
    """
    from ...models.profile import StudentProfile, FacultyProfile  # noqa: PLC0415
    sp = StudentProfile.query.filter_by(user_id=user_id, unit_id=unit_id).first()
    if sp:
        return {
            "name": sp.display_name or user_id[:8],
            "photo": sp.photo_filename,
            "profile_url": url_for("profile.view_profile",
                                   unit_id=unit_id, user_uuid=user_id),
        }
    fp = FacultyProfile.query.filter_by(user_id=user_id, unit_id=unit_id).first()
    if fp:
        return {
            "name": fp.display_name or user_id[:8],
            "photo": fp.photo_filename,
            "profile_url": url_for("profile.view_profile",
                                   unit_id=unit_id, user_uuid=user_id),
        }
    return {"name": user_id[:8], "photo": None, "profile_url": None}


def _enrich_post(post, unit_id: str, viewer_id: str) -> dict:
    """Build the per-post dict for template rendering."""
    author_meta = (_get_author_meta(post.author_id, unit_id)
                   if post.author_id else
                   {"name": "Unknown", "photo": None, "profile_url": None})
    shared = None
    if post.share_of_id and post.shared_post:
        orig = post.shared_post
        orig_meta = (_get_author_meta(orig.author_id, unit_id)
                     if orig.author_id else
                     {"name": "Unknown", "photo": None, "profile_url": None})
        # Content gate: original body/image is shown only when BOTH conditions hold:
        #   1. The original post is VISIBLE (not HIDDEN or REMOVED by moderation).
        #   2. The viewer is authorised (PUBLIC_CAMPUS, or CONNECTIONS peer).
        from ...models.activity import ModerationStatus  # noqa: PLC0415
        orig_moderated = orig.moderation_status != ModerationStatus.VISIBLE
        orig_visible = (not orig_moderated) and fs._viewer_can_see_post(viewer_id, orig)
        shared = {
            "post": orig,
            "author_name": orig_meta["name"],
            "author_photo": orig_meta["photo"],
            "post_url": url_for("feed.post_detail",
                                unit_id=unit_id, post_id=orig.id),
            "content_visible": orig_visible,
        }
    from ...models.activity import PostBookmark  # noqa: PLC0415
    is_bookmarked = PostBookmark.query.filter_by(
        post_id=post.id, user_id=viewer_id
    ).first() is not None
    return {
        "post": post,
        "author_name": author_meta["name"],
        "author_photo": author_meta["photo"],
        "author_profile_url": author_meta["profile_url"],
        "reaction_counts": fs.get_reaction_counts(post.id),
        "user_reaction": fs.get_user_reaction(post.id, viewer_id),
        "comment_count": post.comments.filter_by().count(),
        "shared": shared,
        "is_own": post.author_id == viewer_id,
        "is_bookmarked": is_bookmarked,
    }


@feed_bp.route("/<unit_id>/")
@require_active_user
def feed(unit_id: str):
    _assert_in_unit(unit_id)
    page = request.args.get("page", 1, type=int)
    try:
        pagination = fs.get_feed(current_user.id, unit_id, page=page)
    except fs.FeedError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("feed.feed", unit_id=unit_id))

    posts_data = [_enrich_post(p, unit_id, current_user.id) for p in pagination.items]

    return render_template(
        "feed/feed.html",
        unit_id=unit_id,
        posts_data=posts_data,
        pagination=pagination,
        allowed_emoji=list(fs.ALLOWED_EMOJI),
    )


@feed_bp.route("/<unit_id>/post/<post_id>")
@require_active_user
def post_detail(unit_id: str, post_id: str):
    _assert_in_unit(unit_id)
    try:
        post = fs.get_post(post_id, current_user.id, unit_id)
    except fs.FeedError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("feed.feed", unit_id=unit_id))

    from ...models.activity import ModerationStatus  # noqa: PLC0415
    visible_comments = post.comments.filter_by(
        moderation_status=ModerationStatus.VISIBLE
    ).all()

    comment_data = []
    for c in visible_comments:
        cmeta = (_get_author_meta(c.author_id, unit_id)
                 if c.author_id else
                 {"name": "Unknown", "photo": None, "profile_url": None})
        comment_data.append({
            "comment": c,
            "author_name": cmeta["name"],
            "author_photo": cmeta["photo"],
            "author_profile_url": cmeta["profile_url"],
            "is_own": c.author_id == current_user.id,
        })

    post_enriched = _enrich_post(post, unit_id, current_user.id)

    return render_template(
        "feed/post_detail.html",
        unit_id=unit_id,
        post=post,
        author_name=post_enriched["author_name"],
        author_photo=post_enriched["author_photo"],
        author_profile_url=post_enriched["author_profile_url"],
        shared=post_enriched["shared"],
        reaction_counts=fs.get_reaction_counts(post.id),
        user_reaction=fs.get_user_reaction(post.id, current_user.id),
        comment_data=comment_data,
        allowed_emoji=list(fs.ALLOWED_EMOJI),
        is_own_post=post.author_id == current_user.id,
    )


# Safe filename pattern for post images (UUID.jpg)
_POST_IMG_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.jpg$', re.IGNORECASE)


@feed_bp.route("/<unit_id>/image/<filename>")
@require_active_user
def serve_post_image(unit_id: str, filename: str):
    """
    Serve a post image with full post-visibility enforcement.

    1. Viewer must be in the same institution as the unit.
    2. The image filename must resolve to an owned, VISIBLE post — orphaned
       files and files owned by HIDDEN/REMOVED posts return 404.
    3. Institution isolation is checked against the owning post's unit.
    4. CONNECTIONS visibility is enforced (author + accepted connections only).
    """
    from ...models.activity import Post, ModerationStatus  # noqa: PLC0415
    # Institution-level membership check (not just unit)
    try:
        fs._assert_in_institution_of_unit(current_user.id, unit_id)
    except fs.FeedError:
        abort(403)

    safe = os.path.basename(filename)
    if not _POST_IMG_RE.match(safe):
        abort(400)

    # Resolve image to its owning post — orphaned files return 404
    image_url_path = f"post_images/{safe}"
    post = Post.query.filter_by(image_url=image_url_path).first()
    if post is None:
        abort(404)

    # Moderation check: HIDDEN and REMOVED posts deny image access
    if post.moderation_status != ModerationStatus.VISIBLE:
        abort(404)

    # Institution isolation
    from ...services.rbac_service import get_institution_id_for_unit  # noqa: PLC0415
    post_inst = get_institution_id_for_unit(post.unit_id)
    req_inst  = get_institution_id_for_unit(unit_id)
    if post_inst != req_inst:
        abort(403)

    # CONNECTIONS visibility check
    if not fs._viewer_can_see_post(current_user.id, post):
        abort(403)

    upload_folder = current_app.config.get("UPLOAD_FOLDER", "uploads")
    filepath = os.path.join(upload_folder, "post_images", safe)
    if not os.path.isfile(filepath):
        abort(404)
    response = send_file(filepath, mimetype="image/jpeg")
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@feed_bp.route("/<unit_id>/create", methods=["POST"])
@require_active_user
def create_post(unit_id: str):
    _assert_in_unit(unit_id)
    body = request.form.get("body", "").strip()
    # Category support
    from ...models.activity import PostCategory, PostVisibility as PV  # noqa: PLC0415
    category_str = request.form.get("category", "GENERAL")
    try:
        category = PostCategory(category_str)
    except ValueError:
        category = PostCategory.GENERAL
    # Visibility (CONNECTIONS or PUBLIC_CAMPUS)
    visibility_str = request.form.get("visibility", "PUBLIC_CAMPUS")
    try:
        visibility = PV(visibility_str)
    except ValueError:
        visibility = PV.PUBLIC_CAMPUS

    # Optional image upload
    image_url: str | None = None
    image_file = request.files.get("image")
    if image_file and image_file.filename:
        try:
            image_url = fs.save_post_image(image_file)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("feed.feed", unit_id=unit_id))

    try:
        post = fs.create_post(
            author_id=current_user.id,
            unit_id=unit_id,
            body=body,
            image_url=image_url,
            category=category,
            visibility=visibility,
        )
        flash("Post shared.", "success")
        return redirect(url_for("feed.post_detail", unit_id=unit_id, post_id=post.id))
    except fs.FeedError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("feed.feed", unit_id=unit_id))


@feed_bp.route("/<unit_id>/post/<post_id>/edit", methods=["POST"])
@require_active_user
def edit_post(unit_id: str, post_id: str):
    _assert_in_unit(unit_id)
    body = request.form.get("body", "").strip()
    try:
        fs.update_post(current_user.id, post_id, unit_id, body)
        flash("Post updated.", "success")
    except fs.FeedError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("feed.post_detail", unit_id=unit_id, post_id=post_id))


@feed_bp.route("/<unit_id>/post/<post_id>/delete", methods=["POST"])
@require_active_user
def delete_post(unit_id: str, post_id: str):
    _assert_in_unit(unit_id)
    try:
        fs.delete_post(current_user.id, post_id, unit_id)
        flash("Post deleted.", "info")
    except fs.FeedError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("feed.feed", unit_id=unit_id))


@feed_bp.route("/<unit_id>/post/<post_id>/comment", methods=["POST"])
@require_active_user
def add_comment(unit_id: str, post_id: str):
    _assert_in_unit(unit_id)
    body = request.form.get("body", "").strip()
    try:
        fs.add_comment(current_user.id, post_id, unit_id, body)
        flash("Comment added.", "success")
    except fs.FeedError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("feed.post_detail", unit_id=unit_id, post_id=post_id))


@feed_bp.route("/<unit_id>/post/<post_id>/comment/<cid>/delete", methods=["POST"])
@require_active_user
def delete_comment(unit_id: str, post_id: str, cid: str):
    _assert_in_unit(unit_id)
    try:
        fs.delete_comment(current_user.id, cid, unit_id)
        flash("Comment deleted.", "info")
    except fs.FeedError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("feed.post_detail", unit_id=unit_id, post_id=post_id))


@feed_bp.route("/<unit_id>/post/<post_id>/react", methods=["POST"])
@require_active_user
def react(unit_id: str, post_id: str):
    _assert_in_unit(unit_id)
    emoji = request.form.get("emoji", "like")
    try:
        result = fs.toggle_reaction(current_user.id, post_id, unit_id, emoji)
    except fs.FeedError as exc:
        if request.accept_mimetypes.accept_json:
            return jsonify({"ok": False, "error": str(exc)}), 400
        flash(str(exc), "danger")
        return redirect(url_for("feed.post_detail", unit_id=unit_id, post_id=post_id))

    if request.accept_mimetypes.accept_json:
        return jsonify({
            "ok": True,
            "added": result["added"],
            "emoji": result["emoji"],
            "counts": fs.get_reaction_counts(post_id),
        })
    return redirect(url_for("feed.post_detail", unit_id=unit_id, post_id=post_id))


@feed_bp.route("/<unit_id>/post/<post_id>/share", methods=["POST"])
@require_active_user
def share_post(unit_id: str, post_id: str):
    """
    Create a repost of an existing feed post.

    Rules:
    - Only posts within the same institution can be shared.
    - Sharing a share creates a new share of the original post (no chain).
    - Original post must be VISIBLE (not removed/hidden).
    - One cannot share their own deleted post.
    - Visibility: the share post inherits the original's visibility so that a
      CONNECTIONS-only post cannot be promoted to PUBLIC_CAMPUS via sharing.
    - Authorization: viewer must have an active appointment in this unit.
    """
    _assert_in_unit(unit_id)
    comment = request.form.get("comment", "").strip()
    try:
        orig_post = fs.get_post(post_id, current_user.id, unit_id)
    except fs.FeedError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("feed.feed", unit_id=unit_id))

    # Prevent sharing a share-of-share — resolve to the ultimate original
    root_id = orig_post.share_of_id or orig_post.id
    # Resolve to the root post to inherit the correct visibility
    from ...extensions import db  # noqa: PLC0415
    from ...models.activity import Post, PostVisibility  # noqa: PLC0415
    root_post = db.session.get(Post, root_id)
    # Inherit the original post's visibility — a CONNECTIONS post must not become
    # PUBLIC_CAMPUS when shared; preserve the author's privacy intent.
    inherited_visibility = (
        root_post.visibility if root_post is not None else PostVisibility.PUBLIC_CAMPUS
    )

    body = comment if comment else "Shared a post."
    shared = Post(
        unit_id=unit_id,
        author_id=current_user.id,
        body=body,
        visibility=inherited_visibility,
        share_of_id=root_id,
    )
    db.session.add(shared)
    db.session.commit()
    flash("Post shared to your feed.", "success")
    return redirect(url_for("feed.post_detail", unit_id=unit_id, post_id=shared.id))


@feed_bp.route("/<unit_id>/post/<post_id>/bookmark", methods=["POST"])
@require_active_user
def bookmark_post(unit_id: str, post_id: str):
    """Toggle bookmark on a post. AJAX-aware.

    Returns JSON only when the request explicitly asks for it via the
    X-Requested-With: XMLHttpRequest header (set by the feed JS).
    Normal browser form POSTs receive a redirect so the user never sees
    a raw JSON response.
    """
    _assert_in_unit(unit_id)
    _is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    try:
        result = fs.toggle_bookmark(current_user.id, post_id, unit_id)
    except fs.FeedError as exc:
        if _is_ajax:
            return jsonify({"ok": False, "error": str(exc)}), 400
        flash(str(exc), "danger")
        return redirect(url_for("feed.feed", unit_id=unit_id))

    if _is_ajax:
        return jsonify({"ok": True, "bookmarked": result["bookmarked"]})
    flash("Post bookmarked." if result["bookmarked"] else "Bookmark removed.", "success")
    return redirect(url_for("feed.post_detail", unit_id=unit_id, post_id=post_id))


@feed_bp.route("/<unit_id>/bookmarks")
@require_active_user
def bookmarks(unit_id: str):
    """View bookmarked posts."""
    _assert_in_unit(unit_id)
    page = request.args.get("page", 1, type=int)
    try:
        pagination = fs.get_bookmarked_posts(current_user.id, unit_id, page=page)
    except fs.FeedError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("feed.feed", unit_id=unit_id))

    posts_data = [_enrich_post(p, unit_id, current_user.id) for p in pagination.items]
    return render_template(
        "feed/bookmarks.html",
        unit_id=unit_id,
        posts_data=posts_data,
        pagination=pagination,
        allowed_emoji=list(fs.ALLOWED_EMOJI),
    )
