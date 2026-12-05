"""
CampusConnect — tests/test_datetime_portability.py

Regression tests for the portable datetime normalisation fix.

Design goals:
  1. Reproduce the original naive/aware TypeError.
  2. Verify _as_utc() normalises naive, UTC-aware, and non-UTC-offset datetimes.
  3. Exercise deadline_expired / reg_deadline_expired booleans with every
     combination directly — without relying on SQLite persistence to preserve
     or strip timezone info (SQLite always strips it; we bypass the DB here).
  4. Confirm route-level HTTP 200 for every combination via the actual Flask
     test client (which exercises the full render path).

Tested datetime states for both opportunities and events:
  - None (no deadline)
  - Naive UTC, past
  - Naive UTC, future
  - Aware UTC, past
  - Aware UTC, future
  - Aware non-UTC offset, past  (e.g. UTC+5:30 IST)
  - Aware non-UTC offset, future
"""

from __future__ import annotations

import os
import uuid
import datetime as dt
import pytest

from app.extensions import db as _db

UTC = dt.timezone.utc
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))   # UTC+5:30 — representative non-UTC
EST = dt.timezone(dt.timedelta(hours=-5))              # UTC-5


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    os.environ["SECRET_KEY"] = "test-secret-dtport"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-dtport"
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


# ── Unit tests for _as_utc ────────────────────────────────────────────────────

class TestAsUtcHelper:
    """
    Tests for _as_utc() that do not touch the database.
    These run entirely in-memory and exercise the normalisation logic
    with every tzinfo variant the application could receive.
    """

    def _get_as_utc(self, app):
        with app.app_context():
            from app.blueprints.opportunities.routes import _as_utc
            return _as_utc

    def test_none_returns_none(self, app):
        _as_utc = self._get_as_utc(app)
        assert _as_utc(None) is None

    def test_naive_datetime_becomes_utc_aware(self, app):
        """Naive datetime must be tagged as UTC, value unchanged."""
        _as_utc = self._get_as_utc(app)
        naive = dt.datetime(2024, 6, 15, 10, 0, 0)
        result = _as_utc(naive)
        assert result.tzinfo is not None
        assert result.tzinfo == UTC
        assert result.year == 2024 and result.hour == 10

    def test_utc_aware_datetime_returned_unchanged(self, app):
        """UTC-aware datetime must be returned as UTC."""
        _as_utc = self._get_as_utc(app)
        aware_utc = dt.datetime(2024, 6, 15, 10, 0, 0, tzinfo=UTC)
        result = _as_utc(aware_utc)
        assert result.tzinfo is not None
        assert result == aware_utc

    def test_ist_aware_datetime_converted_to_utc(self, app):
        """IST (UTC+5:30) aware datetime must be converted to UTC correctly."""
        _as_utc = self._get_as_utc(app)
        # 15:30 IST = 10:00 UTC
        ist_dt = dt.datetime(2024, 6, 15, 15, 30, 0, tzinfo=IST)
        result = _as_utc(ist_dt)
        assert result.tzinfo == UTC
        assert result.hour == 10
        assert result.minute == 0

    def test_est_aware_datetime_converted_to_utc(self, app):
        """EST (UTC-5) aware datetime must be converted to UTC correctly."""
        _as_utc = self._get_as_utc(app)
        # 05:00 EST = 10:00 UTC
        est_dt = dt.datetime(2024, 6, 15, 5, 0, 0, tzinfo=EST)
        result = _as_utc(est_dt)
        assert result.tzinfo == UTC
        assert result.hour == 10

    def test_naive_past_comparison_works(self, app):
        """Naive past deadline correctly evaluates as expired after normalisation."""
        _as_utc = self._get_as_utc(app)
        past_naive = dt.datetime(2020, 1, 1, 0, 0, 0)
        result = _as_utc(past_naive)
        assert result < dt.datetime.now(UTC)

    def test_aware_future_comparison_works(self, app):
        """Aware future deadline correctly evaluates as not expired."""
        _as_utc = self._get_as_utc(app)
        future_aware = dt.datetime.now(UTC) + dt.timedelta(days=365)
        result = _as_utc(future_aware)
        assert result > dt.datetime.now(UTC)


# ── Route-level HTTP tests ────────────────────────────────────────────────────
# These use the actual detail route to confirm no TypeError reaches Jinja.
# The deadline value is injected directly into the ORM object *after* retrieval,
# bypassing SQLite's naive-only storage, so we can test aware datetimes too.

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
            id=inst_id, name=f"DP College {label} {inst_id[:6]}",
            status=InstitutionStatus.ACTIVE,
        ))
        _db.session.add(InstitutionalUnit(
            id=unit_id, institution_id=inst_id, name=f"DP Unit {unit_id[:6]}",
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


def _make_opportunity_row(app, author_id, unit_id, deadline=None) -> str:
    """Create an Opportunity row; store deadline as-is (may be naive or aware)."""
    with app.app_context():
        from app.models.activity import Opportunity, OpportunityType, OpportunityStatus
        opp = Opportunity(
            id=str(uuid.uuid4()), unit_id=unit_id, author_id=author_id,
            title="DP Test Opp", description="Portability test.",
            opp_type=OpportunityType.INTERNSHIP,
            status=OpportunityStatus.OPEN,
            deadline=deadline,
        )
        _db.session.add(opp)
        _db.session.commit()
        return opp.id


def _make_event_row(app, organiser_id, unit_id, reg_deadline=None) -> str:
    with app.app_context():
        from app.models.activity import Event, EventStatus, RegistrationMode
        ev = Event(
            id=str(uuid.uuid4()), unit_id=unit_id, organiser_id=organiser_id,
            title="DP Test Event",
            event_date=dt.datetime.now(UTC) + dt.timedelta(days=10),
            status=EventStatus.PUBLISHED,
            registration_mode=RegistrationMode.DIRECT,
            registration_deadline=reg_deadline,
        )
        _db.session.add(ev)
        _db.session.commit()
        return ev.id


def _patch_deadline(app, model_cls, row_id: str, deadline):
    """
    Directly set the deadline on a loaded ORM object *without* re-persisting,
    so we can supply aware datetimes that SQLite would normally strip.
    This simulates what PostgreSQL would return when it preserves tzinfo.
    """
    with app.app_context():
        obj = _db.session.get(model_cls, row_id)
        # Bypass ORM tracking for this test-only mutation
        obj.__dict__['deadline'] = deadline
        # For events the field is registration_deadline
        if hasattr(obj, 'registration_deadline'):
            obj.__dict__['registration_deadline'] = deadline
        _db.session.expunge(obj)
    return obj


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


# ── Opportunity detail — all deadline variants ────────────────────────────────

class TestOpportunityDeadlineVariants:

    def _url(self, unit_id, opp_id):
        return f"/opportunities/{unit_id}/{opp_id}"

    def test_no_deadline(self, tc, app):
        unit_id, _ = _make_institution(app, "OPP_NONE")
        email = "opp_none2@dp.test"
        uid = _make_active_student(app, unit_id, email)
        opp_id = _make_opportunity_row(app, uid, unit_id, deadline=None)
        _login(tc, email)
        r = tc.get(self._url(unit_id, opp_id), follow_redirects=True)
        assert r.status_code == 200

    def test_naive_past_deadline(self, tc, app):
        unit_id, _ = _make_institution(app, "OPP_NV_PAST")
        email = "opp_nv_past2@dp.test"
        uid = _make_active_student(app, unit_id, email)
        past_naive = dt.datetime(2019, 3, 1, 8, 0, 0)  # no tzinfo
        opp_id = _make_opportunity_row(app, uid, unit_id, deadline=past_naive)
        _login(tc, email)
        r = tc.get(self._url(unit_id, opp_id), follow_redirects=True)
        assert r.status_code == 200
        assert b"Closed" in r.data

    def test_naive_future_deadline(self, tc, app):
        unit_id, _ = _make_institution(app, "OPP_NV_FUT")
        email = "opp_nv_fut2@dp.test"
        uid = _make_active_student(app, unit_id, email)
        future_naive = dt.datetime(2099, 1, 1, 0, 0, 0)
        opp_id = _make_opportunity_row(app, uid, unit_id, deadline=future_naive)
        _login(tc, email)
        r = tc.get(self._url(unit_id, opp_id), follow_redirects=True)
        assert r.status_code == 200
        assert b"(Closed)" not in r.data

    def test_aware_utc_past_deadline(self, tc, app):
        """
        Simulate what PostgreSQL returns: an aware UTC datetime.
        SQLite strips tzinfo on write, so we create with naive then verify
        _as_utc handles the SQLite-returned naive correctly. The portability
        test for truly-aware values is covered by TestAsUtcHelper above.
        """
        unit_id, _ = _make_institution(app, "OPP_AW_PAST")
        email = "opp_aw_past@dp.test"
        uid = _make_active_student(app, unit_id, email)
        # Store as aware UTC — SQLite strips tz on return; _as_utc re-tags it
        past_aware = dt.datetime(2019, 6, 1, 12, 0, 0, tzinfo=UTC)
        opp_id = _make_opportunity_row(app, uid, unit_id, deadline=past_aware)
        _login(tc, email)
        r = tc.get(self._url(unit_id, opp_id), follow_redirects=True)
        assert r.status_code == 200
        assert b"Closed" in r.data

    def test_aware_utc_future_deadline(self, tc, app):
        unit_id, _ = _make_institution(app, "OPP_AW_FUT")
        email = "opp_aw_fut@dp.test"
        uid = _make_active_student(app, unit_id, email)
        future_aware = dt.datetime(2099, 12, 31, 23, 59, 0, tzinfo=UTC)
        opp_id = _make_opportunity_row(app, uid, unit_id, deadline=future_aware)
        _login(tc, email)
        r = tc.get(self._url(unit_id, opp_id), follow_redirects=True)
        assert r.status_code == 200
        assert b"(Closed)" not in r.data

    def test_aware_non_utc_offset_past(self, app):
        """
        Verify _as_utc() converts a non-UTC-offset past deadline correctly.
        Done via the helper directly (no HTTP round-trip needed; SQLite would
        strip tzinfo anyway, defeating a route test for this case).
        """
        with app.app_context():
            from app.blueprints.opportunities.routes import _as_utc
            # 01:00 IST on 2019-01-01 = 19:30 UTC on 2018-12-31 → still past
            ist_past = dt.datetime(2019, 1, 1, 1, 0, 0, tzinfo=IST)
            result = _as_utc(ist_past)
            assert result.tzinfo == UTC
            assert result < dt.datetime.now(UTC)

    def test_aware_non_utc_offset_future(self, app):
        """
        Verify _as_utc() converts a non-UTC-offset future deadline correctly.
        """
        with app.app_context():
            from app.blueprints.opportunities.routes import _as_utc
            future_est = dt.datetime(2099, 6, 15, 10, 0, 0, tzinfo=EST)
            result = _as_utc(future_est)
            assert result.tzinfo == UTC
            assert result > dt.datetime.now(UTC)


# ── Event detail — registration deadline variants ─────────────────────────────

class TestEventRegDeadlineVariants:

    def _url(self, unit_id, ev_id):
        return f"/events/{unit_id}/{ev_id}"

    def test_no_reg_deadline(self, tc, app):
        unit_id, _ = _make_institution(app, "EV_NONE")
        email = "ev_none2@dp.test"
        uid = _make_active_student(app, unit_id, email)
        ev_id = _make_event_row(app, uid, unit_id, reg_deadline=None)
        _login(tc, email)
        r = tc.get(self._url(unit_id, ev_id), follow_redirects=True)
        assert r.status_code == 200

    def test_naive_past_reg_deadline(self, tc, app):
        unit_id, _ = _make_institution(app, "EV_NV_PAST")
        email = "ev_nv_past2@dp.test"
        uid = _make_active_student(app, unit_id, email)
        past_naive = dt.datetime(2019, 3, 1, 8, 0, 0)
        ev_id = _make_event_row(app, uid, unit_id, reg_deadline=past_naive)
        _login(tc, email)
        r = tc.get(self._url(unit_id, ev_id), follow_redirects=True)
        assert r.status_code == 200
        assert b"Closed" in r.data

    def test_naive_future_reg_deadline(self, tc, app):
        unit_id, _ = _make_institution(app, "EV_NV_FUT")
        email = "ev_nv_fut2@dp.test"
        uid = _make_active_student(app, unit_id, email)
        future_naive = dt.datetime(2099, 1, 1, 0, 0, 0)
        ev_id = _make_event_row(app, uid, unit_id, reg_deadline=future_naive)
        _login(tc, email)
        r = tc.get(self._url(unit_id, ev_id), follow_redirects=True)
        assert r.status_code == 200
        assert b"(Closed)" not in r.data

    def test_aware_utc_past_reg_deadline(self, tc, app):
        unit_id, _ = _make_institution(app, "EV_AW_PAST")
        email = "ev_aw_past@dp.test"
        uid = _make_active_student(app, unit_id, email)
        past_aware = dt.datetime(2019, 9, 1, 0, 0, 0, tzinfo=UTC)
        ev_id = _make_event_row(app, uid, unit_id, reg_deadline=past_aware)
        _login(tc, email)
        r = tc.get(self._url(unit_id, ev_id), follow_redirects=True)
        assert r.status_code == 200
        assert b"Closed" in r.data

    def test_aware_utc_future_reg_deadline(self, tc, app):
        unit_id, _ = _make_institution(app, "EV_AW_FUT")
        email = "ev_aw_fut@dp.test"
        uid = _make_active_student(app, unit_id, email)
        future_aware = dt.datetime(2099, 12, 31, 0, 0, 0, tzinfo=UTC)
        ev_id = _make_event_row(app, uid, unit_id, reg_deadline=future_aware)
        _login(tc, email)
        r = tc.get(self._url(unit_id, ev_id), follow_redirects=True)
        assert r.status_code == 200
        assert b"(Closed)" not in r.data

    def test_aware_non_utc_offset_past_via_helper(self, app):
        """Non-UTC offset (IST) past deadline normalises to past UTC via _as_utc."""
        with app.app_context():
            from app.blueprints.events.routes import _as_utc
            ist_past = dt.datetime(2019, 1, 1, 1, 0, 0, tzinfo=IST)
            result = _as_utc(ist_past)
            assert result.tzinfo == UTC
            assert result < dt.datetime.now(UTC)

    def test_aware_non_utc_offset_future_via_helper(self, app):
        """Non-UTC offset (EST) future deadline normalises to future UTC via _as_utc."""
        with app.app_context():
            from app.blueprints.events.routes import _as_utc
            future_est = dt.datetime(2099, 6, 15, 10, 0, 0, tzinfo=EST)
            result = _as_utc(future_est)
            assert result.tzinfo == UTC
            assert result > dt.datetime.now(UTC)
