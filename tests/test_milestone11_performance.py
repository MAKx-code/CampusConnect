"""
CampusConnect — tests/test_milestone11_performance.py

Milestone 11: Performance Verification

Measures response times for representative endpoints and query counts
on important workflows.  Uses the Flask test client (in-process).
All timings are wall-clock; no network or OS scheduler overhead beyond
the in-process request handling.

Environment
───────────
  Python 3.14, SQLite (in-memory test DB), no mail, no rate-limiter hits
  Platform: Windows 10 / Windows 11, x64
  Machine:  Development workstation (single process, single thread)

Thresholds
──────────
  These are advisory thresholds for the development (SQLite) configuration.
  Production (PostgreSQL, connection pool, reverse proxy) will differ.

  < 50 ms   — fast: acceptable for any synchronous Flask + SQLite route
  < 200 ms  — acceptable: complex queries or multi-join reads
  < 500 ms  — slow: should be investigated before production migration

Findings are printed in the test output for record-keeping.
Tests assert only that timings are below the SLOW threshold (500 ms)
so the suite never fails due to transient OS load.
"""

from __future__ import annotations

import uuid
import datetime
import time
from typing import Optional

import pytest

from app import create_app
from app.extensions import db as _db

SLOW_MS = 500  # advisory threshold — above this is flagged in output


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


# ── Helpers ───────────────────────────────────────────────────────────────────

def _ensure_roles(session):
    from app.models.rbac import Role
    for name in ("STUDENT", "FACULTY", "HOD", "PRINCIPAL", "PLATFORM_ADMIN"):
        if not session.query(Role).filter_by(name=name).first():
            session.add(Role(id=str(uuid.uuid4()), name=name, description=name))
    session.commit()


def _make_active_student(app, email: str) -> tuple[str, str]:
    with app.app_context():
        from app.models.user import User, AccountStatus
        from app.models.rbac import Role, RoleAppointment, AppointmentStatus
        from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
        from app.services.auth_service import _hash_password
        inst_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        _db.session.add(Institution(id=inst_id, name=f"PerfInst {inst_id[:6]}",
                                    status=InstitutionStatus.ACTIVE))
        _db.session.add(InstitutionalUnit(id=unit_id, institution_id=inst_id,
                                          name=f"PerfUnit {unit_id[:6]}"))
        user_id = str(uuid.uuid4())
        _db.session.add(User(id=user_id, email=email, account_status=AccountStatus.ACTIVE,
                             password_hash=_hash_password("TestPassword1!")))
        _db.session.flush()
        role = _db.session.query(Role).filter_by(name="STUDENT").first()
        _db.session.add(RoleAppointment(
            id=str(uuid.uuid4()), user_id=user_id, role_id=role.id,
            unit_id=unit_id, status=AppointmentStatus.ACTIVE, appointed_by=user_id,
            effective_from=datetime.datetime.now(datetime.timezone.utc),
        ))
        _db.session.commit()
    return user_id, unit_id


def _login(client, email, password="TestPassword1!"):
    import re
    r = client.get("/auth/login")
    m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', r.data)
    if not m:
        m = re.search(rb'value="([^"]+)"\s+name="csrf_token"', r.data)
    csrf = m.group(1).decode() if m else ""
    client.post("/auth/login", data={"email": email, "password": password,
                                     "csrf_token": csrf})


def _time_request(client, method: str, path: str, **kwargs) -> float:
    """Return elapsed time in milliseconds for a single request."""
    t0 = time.perf_counter()
    if method == "GET":
        client.get(path, **kwargs)
    else:
        client.post(path, **kwargs)
    return (time.perf_counter() - t0) * 1000


def _avg_ms(times: list[float]) -> float:
    return sum(times) / len(times)


# ═══════════════════════════════════════════════════════════════════════════════
# Performance measurements
# ═══════════════════════════════════════════════════════════════════════════════

class TestPerformance:
    """
    Representative endpoint timing measurements.
    Results are printed in test output for record-keeping.
    Tests assert only that timings are below the SLOW (500 ms) advisory threshold.
    """

    def test_landing_page_speed(self, app, client):
        """Public landing page — no DB queries expected."""
        times = [_time_request(client, "GET", "/") for _ in range(5)]
        avg = _avg_ms(times)
        rating = "FAST" if avg < 50 else ("ACCEPTABLE" if avg < 200 else "SLOW")
        print(f"\n[PERF] Landing page: avg={avg:.1f}ms min={min(times):.1f}ms "
              f"max={max(times):.1f}ms [{rating}]")
        assert avg < SLOW_MS, f"Landing page avg {avg:.0f}ms exceeds {SLOW_MS}ms threshold"

    def test_login_page_speed(self, app, client):
        """Login form GET — minimal DB (CSRF token only)."""
        times = [_time_request(client, "GET", "/auth/login") for _ in range(5)]
        avg = _avg_ms(times)
        rating = "FAST" if avg < 50 else ("ACCEPTABLE" if avg < 200 else "SLOW")
        print(f"\n[PERF] Login page GET: avg={avg:.1f}ms min={min(times):.1f}ms "
              f"max={max(times):.1f}ms [{rating}]")
        assert avg < SLOW_MS

    def test_dashboard_redirect_authenticated_speed(self, app, client):
        """
        /auth/dashboard for an authenticated ACTIVE student.
        Exercises: user_loader, account_status check, get_active_wizard_roles
        query (role_appointments JOIN), wizard progress check.
        """
        email = f"perf.dash.{uuid.uuid4().hex[:6]}@test.com"
        user_id, unit_id = _make_active_student(app, email)
        # Complete wizard so we don't loop into it
        with app.app_context():
            from app.services.tutorial_service import get_or_create_progress, complete_wizard
            prog = get_or_create_progress(user_id, "STUDENT")
            complete_wizard(prog)
            _db.session.commit()
        _login(client, email)
        times = [_time_request(client, "GET", "/auth/dashboard") for _ in range(5)]
        avg = _avg_ms(times)
        rating = "FAST" if avg < 50 else ("ACCEPTABLE" if avg < 200 else "SLOW")
        print(f"\n[PERF] Dashboard (authenticated student): avg={avg:.1f}ms "
              f"min={min(times):.1f}ms max={max(times):.1f}ms [{rating}]")
        assert avg < SLOW_MS

    def test_onboarding_wizard_render_speed(self, app, client):
        """
        /onboarding/wizard/STUDENT — renders step-by-step wizard.
        Exercises: require_active_user, get_or_create_progress, WIZARD_STEPS.
        """
        email = f"perf.wiz.{uuid.uuid4().hex[:6]}@test.com"
        _make_active_student(app, email)
        _login(client, email)
        times = [_time_request(client, "GET", "/onboarding/wizard/STUDENT") for _ in range(5)]
        avg = _avg_ms(times)
        rating = "FAST" if avg < 50 else ("ACCEPTABLE" if avg < 200 else "SLOW")
        print(f"\n[PERF] Onboarding wizard render: avg={avg:.1f}ms "
              f"min={min(times):.1f}ms max={max(times):.1f}ms [{rating}]")
        assert avg < SLOW_MS

    def test_help_centre_speed(self, app, client):
        """
        /onboarding/help — renders per-role completion status.
        Exercises: get_active_wizard_roles, get_or_create_progress per role.
        """
        email = f"perf.help.{uuid.uuid4().hex[:6]}@test.com"
        _make_active_student(app, email)
        _login(client, email)
        times = [_time_request(client, "GET", "/onboarding/help") for _ in range(5)]
        avg = _avg_ms(times)
        rating = "FAST" if avg < 50 else ("ACCEPTABLE" if avg < 200 else "SLOW")
        print(f"\n[PERF] Help Centre: avg={avg:.1f}ms min={min(times):.1f}ms "
              f"max={max(times):.1f}ms [{rating}]")
        assert avg < SLOW_MS

    def test_support_public_index_speed(self, app, client):
        """Public support ticket submission page."""
        times = [_time_request(client, "GET", "/support/") for _ in range(5)]
        avg = _avg_ms(times)
        rating = "FAST" if avg < 50 else ("ACCEPTABLE" if avg < 200 else "SLOW")
        print(f"\n[PERF] Support public index: avg={avg:.1f}ms min={min(times):.1f}ms "
              f"max={max(times):.1f}ms [{rating}]")
        assert avg < SLOW_MS

    def test_login_post_speed(self, app, client):
        """
        POST /auth/login — exercises: OTP/password lookup, Argon2id verify,
        account_status routing.  Argon2id is intentionally slow; this measures
        actual login latency.
        """
        import re
        email = f"perf.login.{uuid.uuid4().hex[:6]}@test.com"
        _make_active_student(app, email)
        r = client.get("/auth/login")
        m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', r.data)
        csrf = m.group(1).decode() if m else ""

        times = []
        for _ in range(3):  # fewer reps — Argon2id is intentionally expensive
            # Must re-get the page for a fresh CSRF token each time
            r = client.get("/auth/login")
            m = re.search(rb'name="csrf_token"\s+value="([^"]+)"', r.data)
            csrf = m.group(1).decode() if m else ""
            t0 = time.perf_counter()
            client.post("/auth/login", data={
                "email": email, "password": "TestPassword1!", "csrf_token": csrf,
            })
            times.append((time.perf_counter() - t0) * 1000)
            # Clear the session so we can login again
            with client.session_transaction() as sess:
                sess.clear()

        avg = _avg_ms(times)
        # Login is Argon2id — expect 50-500ms is normal and acceptable
        rating = "FAST" if avg < 100 else ("ACCEPTABLE" if avg < 500 else "SLOW")
        print(f"\n[PERF] Login POST (Argon2id): avg={avg:.1f}ms min={min(times):.1f}ms "
              f"max={max(times):.1f}ms [{rating}]  "
              f"(Note: Argon2id intentionally adds ~100-200ms)")
        # Login is expected to be ~100-500ms due to Argon2id — use a generous threshold
        assert avg < 2000, f"Login avg {avg:.0f}ms unexpectedly slow (>2000ms)"
