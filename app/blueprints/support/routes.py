"""
CampusConnect — app/blueprints/support/routes.py

Support ticket routes.

URL prefix: /support

Routes
──────
GET  /support/                        — public help / submit ticket page
POST /support/submit                  — submit a support ticket (public + authenticated)
GET  /support/my-tickets              — logged-in user's ticket history
GET  /support/my-tickets/<ticket_id>  — ticket detail + reply (submitter)
POST /support/my-tickets/<ticket_id>/reply  — submitter adds reply
GET  /support/queue                   — staff / admin support queue (PLATFORM_ADMIN or PRINCIPAL)
GET  /support/queue/<ticket_id>       — ticket detail + reply (staff)
POST /support/queue/<ticket_id>/reply        — staff reply
POST /support/queue/<ticket_id>/status       — update status
POST /support/queue/<ticket_id>/assign       — assign to staff member
"""

from __future__ import annotations

from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import current_user, login_required

from . import support_bp
from ...extensions import db
from ...models.support import SupportTicket, TicketStatus, TicketCategory
from ...services import support_service
from ...services.rbac_service import user_has_role, user_is_staff_for_support


def _is_staff() -> bool:
    """
    Return True if the current user holds an active PLATFORM_ADMIN or PRINCIPAL
    role appointment.  Delegates entirely to the canonical rbac_service helper
    so that effective_until, revoked_at and AppointmentStatus checks are
    enforced in exactly one place.
    """
    if not current_user.is_authenticated:
        return False
    return user_is_staff_for_support(current_user.id)


# ── Public submit ─────────────────────────────────────────────────────────────

@support_bp.route("/", methods=["GET"])
def index():
    return render_template("support/index.html")


@support_bp.route("/submit", methods=["POST"])
def submit():
    email       = request.form.get("email", "").strip()
    category    = request.form.get("category", "OTHER").strip()
    subject     = request.form.get("subject", "").strip()
    description = request.form.get("description", "").strip()

    # For authenticated users use their account email if not provided
    user_id = None
    if current_user.is_authenticated:
        user_id = current_user.id
        if not email:
            email = current_user.email

    try:
        ticket = support_service.submit_ticket(
            email, category, subject, description, user_id=user_id,
        )
        db.session.commit()
        flash(
            f"Ticket #{ticket.id[:8]} submitted. "
            "We will respond via email.",
            "success",
        )
    except support_service.SupportError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("support.index"))
    except Exception as exc:
        db.session.rollback()
        flash(f"Error submitting ticket: {exc}", "danger")
        return redirect(url_for("support.index"))

    if current_user.is_authenticated:
        return redirect(url_for("support.my_tickets"))
    return redirect(url_for("support.index"))


# ── My tickets (submitter) ────────────────────────────────────────────────────

@support_bp.route("/my-tickets")
@login_required
def my_tickets():
    tickets = (
        SupportTicket.query
        .filter_by(user_id=current_user.id)
        .order_by(SupportTicket.created_at.desc())
        .all()
    )
    return render_template("support/my_tickets.html", tickets=tickets)


@support_bp.route("/my-tickets/<ticket_id>")
@login_required
def my_ticket_detail(ticket_id: str):
    ticket = support_service.get_ticket(
        ticket_id, requester_id=current_user.id, is_staff=False,
    )
    if ticket is None:
        abort(404)
    return render_template("support/ticket_detail.html", ticket=ticket, is_staff=False)


@support_bp.route("/my-tickets/<ticket_id>/reply", methods=["POST"])
@login_required
def my_ticket_reply(ticket_id: str):
    ticket = support_service.get_ticket(
        ticket_id, requester_id=current_user.id, is_staff=False,
    )
    if ticket is None:
        abort(404)

    body = request.form.get("body", "").strip()
    try:
        support_service.add_reply(ticket_id, body, author_id=current_user.id, is_staff=False)
        db.session.commit()
        flash("Reply added.", "success")
    except support_service.SupportError as exc:
        flash(str(exc), "danger")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error: {exc}", "danger")

    return redirect(url_for("support.my_ticket_detail", ticket_id=ticket_id))


# ── Staff queue ───────────────────────────────────────────────────────────────

@support_bp.route("/queue")
@login_required
def queue():
    if not _is_staff():
        abort(403)

    page     = request.args.get("page", 1, type=int)
    status   = request.args.get("status", "")
    category = request.args.get("category", "")

    tickets, total = support_service.list_tickets(
        status=status or None,
        category=category or None,
        page=page,
    )

    return render_template(
        "support/queue.html",
        tickets=tickets,
        total=total,
        page=page,
        per_page=20,
        pages=(total + 19) // 20,
        status_filter=status,
        category_filter=category,
        statuses=[s.value for s in TicketStatus],
        categories=[c.value for c in TicketCategory],
    )


@support_bp.route("/queue/<ticket_id>")
@login_required
def queue_detail(ticket_id: str):
    if not _is_staff():
        abort(403)

    ticket = db.session.get(SupportTicket, ticket_id)
    if ticket is None:
        abort(404)

    return render_template(
        "support/ticket_detail.html",
        ticket=ticket,
        is_staff=True,
        statuses=[s.value for s in TicketStatus],
    )


@support_bp.route("/queue/<ticket_id>/reply", methods=["POST"])
@login_required
def staff_reply(ticket_id: str):
    if not _is_staff():
        abort(403)

    ticket = db.session.get(SupportTicket, ticket_id)
    if ticket is None:
        abort(404)

    body = request.form.get("body", "").strip()
    try:
        support_service.add_reply(ticket_id, body, author_id=current_user.id, is_staff=True)
        db.session.commit()
        flash("Reply sent.", "success")
    except support_service.SupportError as exc:
        flash(str(exc), "danger")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error: {exc}", "danger")

    return redirect(url_for("support.queue_detail", ticket_id=ticket_id))


@support_bp.route("/queue/<ticket_id>/status", methods=["POST"])
@login_required
def update_status(ticket_id: str):
    if not _is_staff():
        abort(403)

    new_status = request.form.get("status", "").strip()
    try:
        support_service.update_status(ticket_id, new_status, actor_id=current_user.id)
        db.session.commit()
        flash(f"Status updated to {new_status}.", "success")
    except support_service.SupportError as exc:
        flash(str(exc), "danger")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error: {exc}", "danger")

    return redirect(url_for("support.queue_detail", ticket_id=ticket_id))


@support_bp.route("/queue/<ticket_id>/assign", methods=["POST"])
@login_required
def assign_ticket(ticket_id: str):
    if not _is_staff():
        abort(403)

    assignee_id = request.form.get("assignee_id", "").strip()
    if not assignee_id:
        flash("Assignee is required.", "danger")
        return redirect(url_for("support.queue_detail", ticket_id=ticket_id))

    try:
        support_service.assign_ticket(ticket_id, assignee_id, actor_id=current_user.id)
        db.session.commit()
        flash("Ticket assigned.", "success")
    except support_service.SupportError as exc:
        flash(str(exc), "danger")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error: {exc}", "danger")

    return redirect(url_for("support.queue_detail", ticket_id=ticket_id))
