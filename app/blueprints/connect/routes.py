"""
CampusConnect — app/blueprints/connect/routes.py

Connection management routes.

Routes
──────
GET  /connect/<unit_id>/                   — connections dashboard (list + requests)
POST /connect/<unit_id>/send/<target_id>   — send a connection request
POST /connect/<unit_id>/accept/<conn_id>   — accept incoming request
POST /connect/<unit_id>/reject/<conn_id>   — reject incoming request
POST /connect/<unit_id>/cancel/<conn_id>   — cancel outgoing request
POST /connect/<unit_id>/remove/<conn_id>   — remove accepted connection
POST /connect/<unit_id>/block/<target_id>  — block a user
POST /connect/<unit_id>/unblock/<target_id>— unblock a user

Security:
  - All routes require @require_active_user (fresh DB status check).
  - unit_id boundary enforced: viewer must have an active appointment in the unit.
  - All state-change operations are POST-only with CSRF.
"""

from __future__ import annotations

from flask import render_template, redirect, url_for, request, flash, abort, jsonify
from flask_login import current_user

from . import connect_bp
from ...extensions import db
from ...services.rbac_service import require_active_user, get_active_appointment_any_role
from ...services import connection_service as cs


def _assert_in_unit(unit_id: str) -> None:
    """Abort 403 if current user has no active appointment in unit_id."""
    if get_active_appointment_any_role(current_user.id, unit_id) is None:
        abort(403)


@connect_bp.route("/<unit_id>/")
@require_active_user
def connections_dashboard(unit_id: str):
    """Show accepted connections, incoming requests, and outgoing requests."""
    _assert_in_unit(unit_id)

    accepted  = cs.get_connections(current_user.id, cs.ConnectionStatus.ACCEPTED)
    incoming  = cs.get_incoming_requests(current_user.id)
    outgoing  = cs.get_outgoing_requests(current_user.id)

    # Build peer profile display names for the template
    peers = _enrich_connections(accepted + incoming + outgoing)

    return render_template(
        "connect/dashboard.html",
        unit_id=unit_id,
        accepted=accepted,
        incoming=incoming,
        outgoing=outgoing,
        peers=peers,
    )


@connect_bp.route("/<unit_id>/send/<target_id>", methods=["POST"])
@require_active_user
def send_request(unit_id: str, target_id: str):
    _assert_in_unit(unit_id)
    intro = request.form.get("intro_message", "").strip()
    try:
        cs.send_connection_request(
            sender_id=current_user.id,
            recipient_id=target_id,
            unit_id=unit_id,
            intro_message=intro or None,
        )
        flash("Connection request sent.", "success")
    except cs.ConnectionError as exc:
        flash(str(exc), "warning")
    return _back_or(url_for("connect.connections_dashboard", unit_id=unit_id))


@connect_bp.route("/<unit_id>/accept/<conn_id>", methods=["POST"])
@require_active_user
def accept_request(unit_id: str, conn_id: str):
    _assert_in_unit(unit_id)
    try:
        cs.accept_connection_request(current_user.id, conn_id)
        flash("Connection accepted.", "success")
    except cs.ConnectionError as exc:
        flash(str(exc), "warning")
    return _back_or(url_for("connect.connections_dashboard", unit_id=unit_id))


@connect_bp.route("/<unit_id>/reject/<conn_id>", methods=["POST"])
@require_active_user
def reject_request(unit_id: str, conn_id: str):
    _assert_in_unit(unit_id)
    try:
        cs.reject_connection_request(current_user.id, conn_id)
        flash("Request declined.", "info")
    except cs.ConnectionError as exc:
        flash(str(exc), "warning")
    return _back_or(url_for("connect.connections_dashboard", unit_id=unit_id))


@connect_bp.route("/<unit_id>/cancel/<conn_id>", methods=["POST"])
@require_active_user
def cancel_request(unit_id: str, conn_id: str):
    _assert_in_unit(unit_id)
    try:
        cs.cancel_connection_request(current_user.id, conn_id)
        flash("Request cancelled.", "info")
    except cs.ConnectionError as exc:
        flash(str(exc), "warning")
    return _back_or(url_for("connect.connections_dashboard", unit_id=unit_id))


@connect_bp.route("/<unit_id>/remove/<conn_id>", methods=["POST"])
@require_active_user
def remove_connection(unit_id: str, conn_id: str):
    _assert_in_unit(unit_id)
    try:
        cs.remove_connection(current_user.id, conn_id)
        flash("Connection removed.", "info")
    except cs.ConnectionError as exc:
        flash(str(exc), "warning")
    return _back_or(url_for("connect.connections_dashboard", unit_id=unit_id))


@connect_bp.route("/<unit_id>/block/<target_id>", methods=["POST"])
@require_active_user
def block_user(unit_id: str, target_id: str):
    _assert_in_unit(unit_id)
    try:
        cs.block_user(current_user.id, target_id)
        flash("User blocked.", "success")
    except cs.ConnectionError as exc:
        flash(str(exc), "warning")
    return _back_or(url_for("connect.connections_dashboard", unit_id=unit_id))


@connect_bp.route("/<unit_id>/unblock/<target_id>", methods=["POST"])
@require_active_user
def unblock_user(unit_id: str, target_id: str):
    _assert_in_unit(unit_id)
    cs.unblock_user(current_user.id, target_id)
    flash("User unblocked. Any previous connection was not restored.", "info")
    return _back_or(url_for("connect.blocked_accounts", unit_id=unit_id))


@connect_bp.route("/<unit_id>/blocked")
@require_active_user
def blocked_accounts(unit_id: str):
    """View and manage blocked users."""
    _assert_in_unit(unit_id)

    from ...models.social import Block  # noqa: PLC0415
    blocks = Block.query.filter_by(blocker_id=current_user.id).all()

    # Enrich with display info
    from ...models.profile import StudentProfile, FacultyProfile  # noqa: PLC0415
    enriched = []
    for b in blocks:
        sp = StudentProfile.query.filter_by(user_id=b.blocked_id).first()
        fp = FacultyProfile.query.filter_by(user_id=b.blocked_id).first()
        name = (sp and sp.display_name) or (fp and fp.display_name) or b.blocked_id[:8]
        enriched.append({"block": b, "display_name": name})

    return render_template(
        "connect/blocked.html",
        unit_id=unit_id,
        blocked=enriched,
    )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _back_or(fallback: str) -> str:
    """Redirect to referrer if safe, otherwise to fallback."""
    from ...blueprints.auth.routes import _is_safe_redirect_url  # noqa: PLC0415
    ref = request.referrer
    if ref and _is_safe_redirect_url(ref):
        return redirect(ref)
    return redirect(fallback)


def _enrich_connections(connections):
    """Return a dict mapping connection_id → peer display info."""
    from ...models.profile import StudentProfile, FacultyProfile  # noqa: PLC0415
    result = {}
    for conn in connections:
        peer_id = conn.other_user_id(current_user.id)
        sp = StudentProfile.query.filter_by(user_id=peer_id).first()
        fp = FacultyProfile.query.filter_by(user_id=peer_id).first()
        display_name = (sp and sp.display_name) or (fp and fp.display_name) or peer_id[:8]
        result[conn.id] = {
            "peer_id": peer_id,
            "display_name": display_name,
        }
    return result
