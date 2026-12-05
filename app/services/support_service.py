"""
CampusConnect — app/services/support_service.py

Business logic for the support ticket system.

Public API
──────────
submit_ticket(email, category, subject, description, *, user_id=None)
    → SupportTicket

get_ticket(ticket_id, *, requester_id=None, is_staff=False)
    → SupportTicket | None

list_tickets(*, status=None, page=1, per_page=20)
    → (list[SupportTicket], total_count)

add_reply(ticket_id, body, *, author_id, is_staff=False)
    → TicketReply

update_status(ticket_id, new_status, *, actor_id)
    → SupportTicket

assign_ticket(ticket_id, assignee_id, *, actor_id)
    → SupportTicket
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from ..extensions import db
from ..models.support import SupportTicket, TicketReply, TicketStatus, TicketCategory
from . import audit_service


class SupportError(Exception):
    """Raised when a support service operation fails."""


def submit_ticket(
    email: str,
    category: str,
    subject: str,
    description: str,
    *,
    user_id: Optional[str] = None,
) -> SupportTicket:
    """
    Create a new support ticket.  Caller must commit the session.
    Both authenticated users (user_id provided) and anonymous visitors
    (user_id=None) may submit tickets.
    """
    if not email or "@" not in email:
        raise SupportError("A valid contact email is required.")
    if not subject or not subject.strip():
        raise SupportError("Subject is required.")
    if not description or not description.strip():
        raise SupportError("Description is required.")

    try:
        cat = TicketCategory(category)
    except ValueError:
        cat = TicketCategory.OTHER

    ticket = SupportTicket(
        user_id     = user_id,
        email       = email.strip().lower(),
        category    = cat,
        subject     = subject.strip()[:200],
        description = description.strip(),
        status      = TicketStatus.OPEN,
    )
    db.session.add(ticket)
    return ticket


def get_ticket(
    ticket_id: str,
    *,
    requester_id: Optional[str] = None,
    is_staff: bool = False,
) -> Optional[SupportTicket]:
    """
    Return the ticket if the requester is allowed to view it.
    Staff may view any ticket.  Regular users may only view their own.
    """
    ticket = db.session.get(SupportTicket, ticket_id)
    if ticket is None:
        return None
    if is_staff:
        return ticket
    if requester_id and ticket.user_id == requester_id:
        return ticket
    return None


def list_tickets(
    *,
    status: Optional[str] = None,
    category: Optional[str] = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[SupportTicket], int]:
    """Return a page of tickets for the support queue (staff only)."""
    q = SupportTicket.query.order_by(SupportTicket.created_at.desc())
    if status:
        try:
            q = q.filter(SupportTicket.status == TicketStatus(status))
        except ValueError:
            pass
    if category:
        try:
            q = q.filter(SupportTicket.category == TicketCategory(category))
        except ValueError:
            pass
    total = q.count()
    items = q.offset((page - 1) * per_page).limit(per_page).all()
    return items, total


def add_reply(
    ticket_id: str,
    body: str,
    *,
    author_id: Optional[str],
    is_staff: bool = False,
) -> TicketReply:
    """
    Append a reply to an existing ticket.  Caller must commit.
    Automatically advances status to IN_PROGRESS on first staff reply.
    """
    if not body or not body.strip():
        raise SupportError("Reply body is required.")

    ticket = db.session.get(SupportTicket, ticket_id)
    if ticket is None:
        raise SupportError("Ticket not found.")
    if ticket.status in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
        raise SupportError("Cannot reply to a resolved or closed ticket.")

    reply = TicketReply(
        ticket_id = ticket_id,
        author_id = author_id,
        body      = body.strip(),
        is_staff  = is_staff,
    )
    db.session.add(reply)

    # Auto-advance status on first staff reply
    if is_staff and ticket.status == TicketStatus.OPEN:
        ticket.status = TicketStatus.IN_PROGRESS
        ticket.updated_at = datetime.now(timezone.utc)

    return reply


def update_status(
    ticket_id: str,
    new_status: str,
    *,
    actor_id: str,
) -> SupportTicket:
    """Update ticket status.  Caller must commit."""
    ticket = db.session.get(SupportTicket, ticket_id)
    if ticket is None:
        raise SupportError("Ticket not found.")
    try:
        status = TicketStatus(new_status)
    except ValueError:
        raise SupportError(f"Invalid status: {new_status}")

    old_status = ticket.status
    ticket.status = status
    ticket.updated_at = datetime.now(timezone.utc)

    audit_service.record(
        "SUPPORT_TICKET_STATUS_CHANGED",
        actor_id    = actor_id,
        target_type = "SupportTicket",
        target_id   = ticket_id,
        metadata    = {"old_status": old_status.value, "new_status": status.value},
    )
    return ticket


def assign_ticket(
    ticket_id: str,
    assignee_id: str,
    *,
    actor_id: str,
) -> SupportTicket:
    """
    Assign a ticket to a staff member.  Caller must commit.

    The assignee must:
      - Exist as a User record.
      - Have account_status == ACTIVE (suspended/deactivated accounts are rejected).
      - Hold an active PLATFORM_ADMIN or PRINCIPAL role appointment with no
        revocation and a valid effective_until window.
    """
    from ..models.user import User, AccountStatus  # noqa: PLC0415
    from ..models.rbac import Role, RoleAppointment, AppointmentStatus  # noqa: PLC0415
    from datetime import datetime as _dt  # noqa: PLC0415

    ticket = db.session.get(SupportTicket, ticket_id)
    if ticket is None:
        raise SupportError("Ticket not found.")

    # Validate assignee exists
    assignee = db.session.get(User, assignee_id)
    if assignee is None:
        raise SupportError("Assignee user not found.")

    # Validate assignee account is active (suspended/deactivated must not be assigned)
    if assignee.account_status != AccountStatus.ACTIVE:
        raise SupportError(
            "The assignee's account is not active and cannot be assigned support tickets."
        )

    # Validate assignee holds a staff role (PLATFORM_ADMIN or PRINCIPAL)
    now = _dt.now(timezone.utc)
    staff_roles = {"PLATFORM_ADMIN", "PRINCIPAL"}
    is_staff = (
        db.session.query(RoleAppointment)
        .join(Role, RoleAppointment.role_id == Role.id)
        .filter(
            RoleAppointment.user_id == assignee_id,
            RoleAppointment.status == AppointmentStatus.ACTIVE,
            RoleAppointment.revoked_at.is_(None),
            Role.name.in_(staff_roles),
        )
        .filter(
            (RoleAppointment.effective_until.is_(None))
            | (RoleAppointment.effective_until > now)
        )
        .first()
    ) is not None

    if not is_staff:
        raise SupportError(
            "The assignee must be an active Platform Administrator or Principal."
        )

    ticket.assigned_to = assignee_id
    ticket.updated_at  = datetime.now(timezone.utc)

    audit_service.record(
        "SUPPORT_TICKET_ASSIGNED",
        actor_id    = actor_id,
        target_type = "SupportTicket",
        target_id   = ticket_id,
        metadata    = {"assigned_to": assignee_id},
    )
    return ticket
