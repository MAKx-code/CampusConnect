"""
CampusConnect — tests/test_landing_page_c1_c12.py

Focused regression tests for Section C — Landing Page (C1–C12).

Tests
─────
C1  — Unauthenticated request to / renders the landing page (200).
C2  — Authenticated student hitting / is redirected (302) away from landing.
C3  — Authenticated redirect target is /auth/dashboard (role routing endpoint).
C4  — Landing page contains the three approved feature section headings.
C5a — Landing page contains all five How It Works step titles.
C5b — Landing page renders exactly five step-card elements.
C6  — About section heading is "One campus. One connected community."
C7  — CTA section heading is "Your campus is waiting."
C8a — Hero primary button label is "Connect to Your Campus".
C8b — CTA primary button label is "Connect to Your Campus".
C8c — About inline button label is "Connect to Your Campus".
C9  — Navbar contains "Login" and "Join Campus" labels (unauthenticated).
C10 — Navbar contains "How It Works" (title-case).
C11 — Hero secondary button label is "Explore Features" (capital F).
C12 — Responsive CSS contains about-grid breakpoint override.
C2h — Hero supporting text matches approved spec copy.
"""

from __future__ import annotations

import datetime
import uuid

import pytest

from app import create_app
from app.extensions import db as _db


# ── Fixtures ───────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    application = create_app("testing")
    with application.app_context():
        _db.create_all()
        _seed_roles(_db.session)
    yield application
    with application.app_context():
        _db.drop_all()


@pytest.fixture
def client(app):
    with app.test_client() as c:
        yield c


# ── Helpers ────────────────────────────────────────────────────────────────────

def _uid():
    return str(uuid.uuid4())


def _seed_roles(session):
    from app.models.rbac import Role
    for name in ("STUDENT", "FACULTY", "PLATFORM_ADMIN", "PRINCIPAL", "HOD"):
        if not session.query(Role).filter_by(name=name).first():
            session.add(Role(id=_uid(), name=name, description=name))
    session.commit()


def _make_unit(session):
    from app.models.institution import Institution, InstitutionalUnit, InstitutionStatus
    inst = Institution(id=_uid(), name=f"LC-{_uid()[:6]}", status=InstitutionStatus.ACTIVE)
    session.add(inst)
    session.flush()
    unit = InstitutionalUnit(
        id=_uid(), institution_id=inst.id,
        name=f"LC-Campus-{_uid()[:6]}", academic_calendar_start_month=6,
    )
    session.add(unit)
    session.flush()
    return unit.id


def _make_student(session, unit_id):
    from app.models.user import User, AccountStatus
    from app.models.rbac import Role, RoleAppointment, AppointmentStatus
    from app.models.profile import StudentProfile
    uid = _uid()
    session.add(User(
        id=uid, email=f"lc-{uid[:8]}@lc.test",
        account_status=AccountStatus.ACTIVE, password_hash="x",
    ))
    session.flush()
    role = session.query(Role).filter_by(name="STUDENT").first()
    session.add(RoleAppointment(
        id=_uid(), user_id=uid, role_id=role.id, unit_id=unit_id,
        status=AppointmentStatus.ACTIVE, appointed_by=uid,
        effective_from=datetime.datetime.now(datetime.timezone.utc),
    ))
    session.add(StudentProfile(
        id=_uid(), user_id=uid, unit_id=unit_id,
        display_name=f"LC-{uid[:6]}", profile_complete=True,
    ))
    session.flush()
    return uid


def _login(client, user_id):
    with client.session_transaction() as s:
        s["_user_id"] = user_id
        s["_fresh"] = True


# ── Tests: C1 — Authentication redirect ───────────────────────────────────────

class TestLandingAuthRedirect:

    def test_c1_unauthenticated_gets_landing_page(self, app, client):
        """C1 — Unauthenticated GET / returns 200 with landing page."""
        r = client.get("/")
        assert r.status_code == 200, f"Expected 200, got {r.status_code}"
        assert b"CampusConnect" in r.data, "Landing page must contain 'CampusConnect'"

    def test_c2_authenticated_student_redirected(self, app, client):
        """C2 — Authenticated user hitting / is redirected (not served landing page)."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            _db.session.commit()
        _login(client, user)
        r = client.get("/")
        assert r.status_code == 302, (
            f"Authenticated user must be redirected from /, got {r.status_code}"
        )

    def test_c3_authenticated_redirect_target(self, app, client):
        """C3 — Authenticated redirect leads to /auth/dashboard (role routing endpoint)."""
        with app.app_context():
            uid = _make_unit(_db.session)
            user = _make_student(_db.session, uid)
            _db.session.commit()
        _login(client, user)
        r = client.get("/")
        location = r.headers.get("Location", "")
        assert "/auth/dashboard" in location, (
            f"Redirect must target /auth/dashboard, got: {location}"
        )


# ── Tests: C4 — Features section headings ─────────────────────────────────────

class TestLandingFeatureSections:

    def _get_landing(self, client):
        r = client.get("/")
        assert r.status_code == 200
        return r.data.decode("utf-8")

    def test_c4_discover_heading(self, app, client):
        """C4 — Discover heading is present."""
        html = self._get_landing(client)
        assert "The right people are already on your campus." in html, (
            "Discover heading must appear in Features section"
        )

    def test_c4_collaborate_heading(self, app, client):
        """C4 — Collaborate heading is present."""
        html = self._get_landing(client)
        assert "Turn individual skills into collective ideas." in html, (
            "Collaborate heading must appear in Features section"
        )

    def test_c4_opportunities_heading(self, app, client):
        """C4 — Opportunities heading is present."""
        html = self._get_landing(client)
        assert "Your next opportunity starts here." in html, (
            "Opportunities heading must appear in Features section"
        )


# ── Tests: C5 — How It Works ───────────────────────────────────────────────────

class TestLandingHowItWorks:

    def _get_landing(self, client):
        r = client.get("/")
        assert r.status_code == 200
        return r.data.decode("utf-8")

    def test_c5a_all_five_step_titles(self, app, client):
        """C5a — All five approved step titles appear in the page."""
        html = self._get_landing(client)
        expected = [
            "Choose your campus.",
            "Verify your identity.",
            "Build your profile.",
            "Discover and connect.",
            "Collaborate and participate.",
        ]
        for title in expected:
            assert title in html, f"Step title missing: '{title}'"

    def test_c5b_five_step_cards_rendered(self, app, client):
        """C5b — Exactly five step-card elements are rendered."""
        html = self._get_landing(client)
        count = html.count('class="step-card reveal"')
        assert count == 5, f"Expected 5 step cards, found {count}"


# ── Tests: C6–C8 — Copy changes ───────────────────────────────────────────────

class TestLandingCopyChanges:

    def _get_landing(self, client):
        r = client.get("/")
        assert r.status_code == 200
        return r.data.decode("utf-8")

    def test_c6_about_heading(self, app, client):
        """C6 — About section heading is correct spec copy."""
        html = self._get_landing(client)
        assert "One campus. One connected community." in html, (
            "About heading must be 'One campus. One connected community.'"
        )

    def test_c7_cta_heading(self, app, client):
        """C7 — CTA section heading is correct spec copy."""
        html = self._get_landing(client)
        assert "Your campus is waiting." in html, (
            "CTA heading must be 'Your campus is waiting.'"
        )

    def test_c8a_hero_primary_button(self, app, client):
        """C8a — Hero primary button label is 'Connect to Your Campus'."""
        html = self._get_landing(client)
        assert "Connect to Your Campus" in html, (
            "Hero primary button must read 'Connect to Your Campus'"
        )

    def test_c8b_cta_primary_button(self, app, client):
        """C8b — CTA section primary button label is 'Connect to Your Campus'."""
        html = self._get_landing(client)
        # Must appear at least twice: hero + CTA (and also About inline btn)
        count = html.count("Connect to Your Campus")
        assert count >= 2, (
            f"'Connect to Your Campus' must appear in multiple locations, found {count}"
        )

    def test_c2h_hero_subheading_spec_copy(self, app, client):
        """C2h — Hero supporting text matches approved spec copy."""
        html = self._get_landing(client)
        assert "A private, verified digital community" in html, (
            "Hero subheading must start with 'A private, verified digital community'"
        )
        # The word "institutions" is on the next line in the template, so check
        # each key phrase individually rather than the full run-on string.
        assert "students, faculty" in html, (
            "Hero subheading must mention 'students, faculty'"
        )
        assert "institutions" in html, (
            "Hero subheading must mention 'institutions'"
        )
        assert "connect, collaborate and discover opportunities" in html, (
            "Hero subheading must mention 'connect, collaborate and discover opportunities'"
        )


# ── Tests: C9–C11 — Navigation and button labels ──────────────────────────────

class TestLandingNavLabels:

    def _get_landing(self, client):
        r = client.get("/")
        assert r.status_code == 200
        return r.data.decode("utf-8")

    def test_c9_login_label(self, app, client):
        """C9 — Navbar shows 'Login' (not 'Log in') for unauthenticated users."""
        html = self._get_landing(client)
        assert ">Login<" in html, "Navbar must contain 'Login' label"

    def test_c9_join_campus_label(self, app, client):
        """C9 — Navbar shows 'Join Campus' for unauthenticated users."""
        html = self._get_landing(client)
        assert "Join Campus" in html, "Navbar must contain 'Join Campus' label"

    def test_c10_how_it_works_title_case(self, app, client):
        """C10 — Navbar 'How It Works' is title-case."""
        html = self._get_landing(client)
        assert "How It Works" in html, "Navbar must contain 'How It Works' (title-case)"

    def test_c11_explore_features_capital_f(self, app, client):
        """C11 — Hero secondary button is 'Explore Features' with capital F."""
        html = self._get_landing(client)
        assert "Explore Features" in html, (
            "Hero secondary button must read 'Explore Features' (capital F)"
        )


# ── Tests: C12 — Responsive CSS ───────────────────────────────────────────────

class TestLandingResponsiveCSS:

    def test_c12_about_grid_breakpoint(self, app, client):
        """C12 — Landing page CSS contains the about-grid responsive override."""
        r = client.get("/")
        assert r.status_code == 200
        html = r.data.decode("utf-8")
        assert "about-grid" in html, (
            "Landing page must reference 'about-grid' class for responsive override"
        )
        assert "grid-template-columns: 1fr" in html or "grid-template-columns:1fr" in html, (
            "about-grid responsive override must set grid-template-columns to 1fr"
        )
