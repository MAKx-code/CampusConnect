"""
CampusConnect — tests/test_event_registration_fix.py

Regression tests for the duplicate event registration bug:
  sqlalchemy.exc.IntegrityError: UNIQUE constraint failed:
      event_registrations.event_id, event_registrations.registrant_id

Root cause:
  register_for_event() only checked for REGISTERED/PENDING/APPROVED rows.
  A CANCELLED or REJECTED row still exists in the table and occupies the
  UNIQUE constraint slot. A re-registration attempt hit the constraint and
  raised IntegrityError → HTTP 500.

Fix:
  - Check for ANY existing row (all statuses).
  - For active rows (REGISTERED/PENDING/APPROVED): raise RegistrationError.
  - For CANCELLED/REJECTED: reactivate the row (UPDATE status) instead of INSERT.
  - Wrap both commit() calls with rollback + RegistrationError as a concurrency
    safety net for the rare duplicate-commit race.

Tests:
  1. First-time registration succeeds.
  2. Repeated registration (same status active) is rejected cleanly.
  3. Re-registration after CANCEL reactivates the existing row (no HTTP 500).
  4. Re-registration after REJECT reactivates the existing row (no HTTP 500).
  5. Existing registration status is preserved for active registrations.
  6. Different users can register independently.
  7. Capacity limit blocks further registrations.
  8. Expired registration deadline blocks registration.
  9. Event detail page reflects REGISTERED status (not the Register form).
 10. Session is usable after a simulated IntegrityError rollback.
"""

from __future__ import annotations

import os
import uuid
import datetime as dt
import pytest

from app.extensions import db as _db

UTC = dt.timezone.utc


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    os.environ["SECRET_KEY"] = "test-secret-evreg"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-evreg"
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


def _make_institution(app, label="") -> tuple:
    with app.app_context():
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(
            id=inst_id, name=f"ER College {label} {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id, name=f"ER Unit {unit_id[:6]}",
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
        now = dt.datetime.now(UTC)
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


def _make_event(app, organiser_id: str, unit_id: str,
                reg_deadline=None, capacity=None,
                reg_mode: str = "DIRECT") -> str:
    with app.app_context():
        from app.models.activity import Event, EventStatus, RegistrationMode
        ev = Event(
            id=str(uuid.uuid4()),
            unit_id=unit_id,
            organiser_id=organiser_id,
            title="ER Test Event",
            event_date=dt.datetime.now(UTC) + dt.timedelta(days=10),
            status=EventStatus.PUBLISHED,
            registration_mode=RegistrationMode(reg_mode),
            registration_deadline=reg_deadline,
            capacity=capacity,
        )
        _db.session.add(ev)
        _db.session.commit()
        return ev.id


def _force_registration_status(app, event_id: str, user_id: str, status_str: str):
    """Directly set a registration's status (bypass service for test setup)."""
    with app.app_context():
        from app.models.activity import EventRegistration, RegistrationStatus
        reg = EventRegistration.query.filter_by(
            event_id=event_id, registrant_id=user_id,
        ).first()
        assert reg is not None, "No registration to update"
        reg.status = RegistrationStatus(status_str)
        _db.session.commit()
        return reg.id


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
    tc.delete_cookie("session")
    r = tc.get("/auth/login")
    csrf = _get_csrf(r.data)
    assert csrf, f"No CSRF for {email}"
    tc.post("/auth/login", data={
        "email": email, "password": "TestPassword1!", "csrf_token": csrf,
    }, follow_redirects=True)


def _register_via_service(app, user_id: str, event_id: str, unit_id: str):
    with app.app_context():
        from app.services.event_service import register_for_event
        return register_for_event(user_id, event_id, unit_id)


# ── Service-layer tests ────────────────────────────────────────────────────────

class TestRegisterForEvent:

    def test_first_registration_succeeds(self, app):
        """Clean first-time registration creates a REGISTERED row."""
        unit_id, _ = _make_institution(app, "REG1")
        organiser = _make_active_student(app, unit_id, "reg1_org@er.test")
        student   = _make_active_student(app, unit_id, "reg1_stu@er.test")
        ev_id = _make_event(app, organiser, unit_id)

        reg = _register_via_service(app, student, ev_id, unit_id)
        with app.app_context():
            from app.models.activity import EventRegistration, RegistrationStatus
            row = EventRegistration.query.filter_by(
                event_id=ev_id, registrant_id=student,
            ).first()
            assert row is not None
            assert row.status == RegistrationStatus.REGISTERED

    def test_repeated_registration_raises_not_500(self, app):
        """
        Registering a second time (while still REGISTERED) raises RegistrationError,
        not IntegrityError / HTTP 500.
        """
        unit_id, _ = _make_institution(app, "REG2")
        organiser = _make_active_student(app, unit_id, "reg2_org@er.test")
        student   = _make_active_student(app, unit_id, "reg2_stu@er.test")
        ev_id = _make_event(app, organiser, unit_id)

        _register_via_service(app, student, ev_id, unit_id)

        with app.app_context():
            from app.services.event_service import register_for_event, RegistrationError
            with pytest.raises(RegistrationError, match="already registered"):
                register_for_event(student, ev_id, unit_id)

    def test_re_registration_after_cancel_reactivates_row(self, app):
        """
        A user who cancelled can re-register. Must reactivate the existing row
        (UPDATE) rather than INSERT — no IntegrityError.
        """
        unit_id, _ = _make_institution(app, "REG3")
        organiser = _make_active_student(app, unit_id, "reg3_org@er.test")
        student   = _make_active_student(app, unit_id, "reg3_stu@er.test")
        ev_id = _make_event(app, organiser, unit_id)

        # Register, then cancel
        _register_via_service(app, student, ev_id, unit_id)
        _force_registration_status(app, ev_id, student, "CANCELLED")

        # Re-register — must succeed without IntegrityError
        reg2 = _register_via_service(app, student, ev_id, unit_id)
        with app.app_context():
            from app.models.activity import EventRegistration, RegistrationStatus
            rows = EventRegistration.query.filter_by(
                event_id=ev_id, registrant_id=student,
            ).all()
            # Still exactly one row (reactivated, not duplicated)
            assert len(rows) == 1
            assert rows[0].status == RegistrationStatus.REGISTERED

    def test_rejected_registration_blocks_re_registration(self, app):
        """
        A user whose registration was rejected by the organiser must NOT be
        able to re-register automatically.

        Policy: organiser rejection is an explicit decision. The service must
        raise RegistrationError with an organiser-declined message, and the
        existing REJECTED row must remain unchanged.
        """
        unit_id, _ = _make_institution(app, "REG4")
        organiser = _make_active_student(app, unit_id, "reg4_org@er.test")
        student   = _make_active_student(app, unit_id, "reg4_stu@er.test")
        ev_id = _make_event(app, organiser, unit_id)

        _register_via_service(app, student, ev_id, unit_id)
        _force_registration_status(app, ev_id, student, "REJECTED")

        # Re-registration must be blocked with a clear error
        with app.app_context():
            from app.services.event_service import register_for_event, RegistrationError
            from app.models.activity import EventRegistration, RegistrationStatus
            with pytest.raises(RegistrationError) as exc_info:
                register_for_event(student, ev_id, unit_id)
            assert "declined" in str(exc_info.value).lower()

            # Existing row must remain REJECTED — not updated
            row = EventRegistration.query.filter_by(
                event_id=ev_id, registrant_id=student,
            ).first()
            assert row is not None
            assert row.status == RegistrationStatus.REJECTED

    def test_re_registration_after_cancel_approval_mode_gives_pending(self, app):
        """
        CANCELLED in APPROVAL-mode event → re-registration sets status back
        to PENDING (not REGISTERED), honouring the event's registration mode.
        Reactivates the existing row; does not INSERT a duplicate.
        """
        unit_id, _ = _make_institution(app, "REG4B")
        organiser = _make_active_student(app, unit_id, "reg4b_org@er.test")
        student   = _make_active_student(app, unit_id, "reg4b_stu@er.test")
        ev_id = _make_event(app, organiser, unit_id, reg_mode="APPROVAL")

        _register_via_service(app, student, ev_id, unit_id)  # → PENDING
        _force_registration_status(app, ev_id, student, "CANCELLED")
        _register_via_service(app, student, ev_id, unit_id)  # → PENDING again

        with app.app_context():
            from app.models.activity import EventRegistration, RegistrationStatus
            rows = EventRegistration.query.filter_by(
                event_id=ev_id, registrant_id=student,
            ).all()
            assert len(rows) == 1
            assert rows[0].status == RegistrationStatus.PENDING

    def test_active_registration_status_preserved(self, app):
        """PENDING status (approval mode) is preserved; re-registration raises."""
        unit_id, _ = _make_institution(app, "REG5")
        organiser = _make_active_student(app, unit_id, "reg5_org@er.test")
        student   = _make_active_student(app, unit_id, "reg5_stu@er.test")
        ev_id = _make_event(app, organiser, unit_id, reg_mode="APPROVAL")

        _register_via_service(app, student, ev_id, unit_id)

        with app.app_context():
            from app.models.activity import EventRegistration, RegistrationStatus
            row = EventRegistration.query.filter_by(
                event_id=ev_id, registrant_id=student,
            ).first()
            assert row.status == RegistrationStatus.PENDING

        with app.app_context():
            from app.services.event_service import register_for_event, RegistrationError
            with pytest.raises(RegistrationError):
                register_for_event(student, ev_id, unit_id)

    def test_different_users_register_independently(self, app):
        """Two different users can each register for the same event."""
        unit_id, _ = _make_institution(app, "REG6")
        organiser = _make_active_student(app, unit_id, "reg6_org@er.test")
        student_a = _make_active_student(app, unit_id, "reg6_a@er.test")
        student_b = _make_active_student(app, unit_id, "reg6_b@er.test")
        ev_id = _make_event(app, organiser, unit_id)

        _register_via_service(app, student_a, ev_id, unit_id)
        _register_via_service(app, student_b, ev_id, unit_id)

        with app.app_context():
            from app.models.activity import EventRegistration
            count = EventRegistration.query.filter_by(event_id=ev_id).count()
            assert count == 2

    def test_capacity_limit_blocks_registration(self, app):
        """When capacity is full, further registrations are blocked."""
        unit_id, _ = _make_institution(app, "REG7")
        organiser = _make_active_student(app, unit_id, "reg7_org@er.test")
        student_a = _make_active_student(app, unit_id, "reg7_a@er.test")
        student_b = _make_active_student(app, unit_id, "reg7_b@er.test")
        # Capacity of 1
        ev_id = _make_event(app, organiser, unit_id, capacity=1)

        _register_via_service(app, student_a, ev_id, unit_id)

        with app.app_context():
            from app.services.event_service import register_for_event, RegistrationError
            with pytest.raises(RegistrationError, match="capacity"):
                register_for_event(student_b, ev_id, unit_id)

    def test_expired_deadline_blocks_registration(self, app):
        """Registration after deadline raises RegistrationError."""
        unit_id, _ = _make_institution(app, "REG8")
        organiser = _make_active_student(app, unit_id, "reg8_org@er.test")
        student   = _make_active_student(app, unit_id, "reg8_stu@er.test")
        past_dl = dt.datetime(2019, 1, 1, 0, 0, 0)  # naive UTC, in the past
        ev_id = _make_event(app, organiser, unit_id, reg_deadline=past_dl)

        with app.app_context():
            from app.services.event_service import register_for_event, RegistrationError
            with pytest.raises(RegistrationError, match="deadline"):
                register_for_event(student, ev_id, unit_id)

    def test_session_usable_after_simulated_integrity_error(self, app):
        """
        After a simulated IntegrityError is rolled back, the session must still
        be usable for subsequent queries.
        """
        with app.app_context():
            from sqlalchemy.exc import IntegrityError
            from app.models.activity import EventRegistration

            # Trigger a rollback by attempting to flush a duplicate directly
            unit_id, _ = _make_institution(app, "REG9")
            organiser = _make_active_student(app, unit_id, "reg9_org@er.test")
            student   = _make_active_student(app, unit_id, "reg9_stu@er.test")
            ev_id = _make_event(app, organiser, unit_id)

            # Create the first row
            reg1 = EventRegistration(
                event_id=ev_id, registrant_id=student,
            )
            _db.session.add(reg1)
            _db.session.commit()

            # Attempt a duplicate INSERT directly to simulate a race condition
            reg2 = EventRegistration(
                event_id=ev_id, registrant_id=student,
            )
            _db.session.add(reg2)
            try:
                _db.session.commit()
            except IntegrityError:
                _db.session.rollback()

            # Session must still be functional after rollback
            count = EventRegistration.query.filter_by(event_id=ev_id).count()
            assert count == 1  # only the original row


# ── Route-level tests ─────────────────────────────────────────────────────────

class TestEventRegisterRoute:

    def test_register_route_succeeds_first_time(self, tc, app):
        """POST /events/<unit_id>/<event_id>/register creates registration, redirects."""
        unit_id, _ = _make_institution(app, "ROUTE1")
        email = "route1_stu@er.test"
        organiser = _make_active_student(app, unit_id, "route1_org@er.test")
        student = _make_active_student(app, unit_id, email)
        ev_id = _make_event(app, organiser, unit_id)
        _login(tc, email)

        r = tc.get(f"/events/{unit_id}/{ev_id}", follow_redirects=True)
        csrf = _get_csrf(r.data)
        resp = tc.post(
            f"/events/{unit_id}/{ev_id}/register",
            data={"csrf_token": csrf},
            follow_redirects=True,
        )
        assert resp.status_code == 200
        assert b"registered" in resp.data.lower() or b"Successfully" in resp.data

    def test_register_route_duplicate_no_500(self, tc, app):
        """
        POST /register a second time must return 200 (flash danger) — NOT 500.
        This reproduces the confirmed production failure.
        """
        unit_id, _ = _make_institution(app, "ROUTE2")
        email = "route2_stu@er.test"
        organiser = _make_active_student(app, unit_id, "route2_org@er.test")
        student = _make_active_student(app, unit_id, email)
        ev_id = _make_event(app, organiser, unit_id)
        _login(tc, email)

        r = tc.get(f"/events/{unit_id}/{ev_id}", follow_redirects=True)
        csrf = _get_csrf(r.data)

        # First registration
        tc.post(f"/events/{unit_id}/{ev_id}/register",
                data={"csrf_token": csrf}, follow_redirects=True)

        # Second registration — must NOT return 500
        resp = tc.post(
            f"/events/{unit_id}/{ev_id}/register",
            data={"csrf_token": csrf},
            follow_redirects=True,
        )
        assert resp.status_code == 200, (
            f"Expected 200, got {resp.status_code} — possible unhandled IntegrityError"
        )
        # Must NOT contain Python traceback markers
        assert b"IntegrityError" not in resp.data
        assert b"Traceback" not in resp.data
        assert b"sqlalchemy.exc" not in resp.data

    def test_register_after_cancel_no_500(self, tc, app):
        """
        Register → cancel → re-register must return 200 (not IntegrityError / 500).
        This is the primary bug scenario.
        """
        unit_id, _ = _make_institution(app, "ROUTE3")
        email = "route3_stu@er.test"
        organiser = _make_active_student(app, unit_id, "route3_org@er.test")
        student = _make_active_student(app, unit_id, email)
        ev_id = _make_event(app, organiser, unit_id)
        _login(tc, email)

        r = tc.get(f"/events/{unit_id}/{ev_id}", follow_redirects=True)
        csrf = _get_csrf(r.data)

        # Register
        tc.post(f"/events/{unit_id}/{ev_id}/register",
                data={"csrf_token": csrf}, follow_redirects=True)
        # Cancel
        tc.post(f"/events/{unit_id}/{ev_id}/unregister",
                data={"csrf_token": csrf}, follow_redirects=True)

        # Re-register — must succeed cleanly
        resp = tc.post(
            f"/events/{unit_id}/{ev_id}/register",
            data={"csrf_token": csrf},
            follow_redirects=True,
        )
        assert resp.status_code == 200
        assert b"IntegrityError" not in resp.data
        assert b"Traceback" not in resp.data
        assert b"sqlalchemy.exc" not in resp.data
        # Confirm one registration row exists
        with app.app_context():
            from app.models.activity import EventRegistration
            rows = EventRegistration.query.filter_by(
                event_id=ev_id, registrant_id=student,
            ).all()
            assert len(rows) == 1

    def test_event_detail_shows_registered_state(self, tc, app):
        """Event detail page shows the registered state, not the Register form."""
        unit_id, _ = _make_institution(app, "ROUTE4")
        email = "route4_stu@er.test"
        organiser = _make_active_student(app, unit_id, "route4_org@er.test")
        student = _make_active_student(app, unit_id, email)
        ev_id = _make_event(app, organiser, unit_id)
        _login(tc, email)

        r = tc.get(f"/events/{unit_id}/{ev_id}", follow_redirects=True)
        csrf = _get_csrf(r.data)
        tc.post(f"/events/{unit_id}/{ev_id}/register",
                data={"csrf_token": csrf}, follow_redirects=True)

        # Reload the detail page — must show registered state
        r2 = tc.get(f"/events/{unit_id}/{ev_id}", follow_redirects=True)
        assert r2.status_code == 200
        # Must show cancellation option (registered), not the Register button
        assert b"Cancel Registration" in r2.data
        # Register Now button must NOT appear for an already-registered user
        assert b"Register Now" not in r2.data

    def test_event_detail_shows_rejected_state(self, tc, app):
        """
        Event detail page shows the REJECTED state message and does NOT show
        the Register button for a user whose registration was declined.
        """
        unit_id, _ = _make_institution(app, "ROUTE5")
        email = "route5_stu@er.test"
        organiser = _make_active_student(app, unit_id, "route5_org@er.test")
        student = _make_active_student(app, unit_id, email)
        ev_id = _make_event(app, organiser, unit_id)

        # Register, then force REJECTED (simulating organiser rejection)
        _register_via_service(app, student, ev_id, unit_id)
        _force_registration_status(app, ev_id, student, "REJECTED")

        _login(tc, email)
        r = tc.get(f"/events/{unit_id}/{ev_id}", follow_redirects=True)
        assert r.status_code == 200
        # Must show the rejection message
        assert b"declined" in r.data.lower()
        # Must NOT show the Register button
        assert b"Register Now" not in r.data
        assert b"Request Registration" not in r.data
        # Must NOT show the Cancel Registration button
        assert b"Cancel Registration" not in r.data
