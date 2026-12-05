"""
CampusConnect — app/services/audit_service.py

Utility for recording audit log entries.

All sensitive administrative actions must be audited.
This service is called from routes and other services — never from models.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from flask import request as flask_request

from ..extensions import db
from ..models.audit import AuditLog


def record(
    action: str,
    *,
    target_type: str | None = None,
    target_id: str | None = None,
    actor_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    """
    Create and persist an AuditLog entry within the current DB session.

    Callers are responsible for committing the session.  This allows audit
    entries to be written atomically with the action they describe.

    Parameters
    ----------
    action:      Machine-readable action code, e.g. "INSTITUTION_ACTIVATED".
    target_type: Entity type string, e.g. "Institution".
    target_id:   UUID string of the affected entity.
    actor_id:    UUID of the performing user.  None = system / unauthenticated.
    metadata:    Optional dict serialised to JSON for supplementary context.
    """
    ip: str | None = None
    try:
        ip = flask_request.remote_addr
    except RuntimeError:
        # Called outside a request context (e.g. seeding scripts)
        pass

    entry = AuditLog(
        action=action,
        target_type=target_type,
        target_id=target_id,
        actor_id=actor_id,
        metadata_json=json.dumps(metadata) if metadata else None,
        ip_address=ip,
        created_at=datetime.now(timezone.utc),
    )
    db.session.add(entry)
    return entry
