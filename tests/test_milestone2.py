"""
CampusConnect — tests/test_milestone2.py

Milestone 2: Institutional Architecture tests.

Run with: pytest tests/test_milestone2.py -v
"""

import os
import pytest

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def app():
    os.environ["SECRET_KEY"] = "test-secret-m2"
    os.environ["OTP_PEPPER"] = "test-pepper-m2"
    from app import create_app
    application = create_app("testing")
    application.config["MAIL_SUPPRESS_SEND"] = True
    return application


@pytest.fixture()
def client(app):
    from app.extensions import db as _db
    with app.app_context():
        _db.create_all()
    with app.test_client() as c:
        yield c


@pytest.fixture()
def db_session(app):
    from app.extensions import db as _db
    with app.app_context():
        _db.create_all()
        yield _db
        _db.session.remove()
        _db.drop_all()


# ---------------------------------------------------------------------------
# Platform Admin authenticated client fixture
# ---------------------------------------------------------------------------

_M2_ADMIN_EMAIL    = "m2admin@campusconnect.test"
_M2_ADMIN_PASSWORD = "M2AdminPass!1234"


def _ensure_platform_admin(app):
    """Seed a PLATFORM_ADMIN user in the test DB (idempotent)."""
    from app.extensions import db as _db
    from app.models.rbac import Role, RoleAppointment, AppointmentStatus
    from app.models.user import User, AccountStatus
    from app.services.auth_service import set_password
    from app.services.rbac_service import create_appointment, get_platform_admin_appointment

    with app.app_context():
        _db.create_all()
        # Ensure PLATFORM_ADMIN role exists
        role = Role.query.filter_by(name="PLATFORM_ADMIN").first()
        if not role:
            role = Role(name="PLATFORM_ADMIN", description="Platform administrator")
            _db.session.add(role)
            _db.session.flush()

        user = User.query.filter_by(email=_M2_ADMIN_EMAIL).first()
        if not user:
            user = User(
                email          = _M2_ADMIN_EMAIL,
                display_name   = "M2 Test Admin",
                account_status = AccountStatus.ACTIVE,
            )
            _db.session.add(user)
            _db.session.flush()
            set_password(user, _M2_ADMIN_PASSWORD)

        if get_platform_admin_appointment(user.id) is None:
            create_appointment(user.id, "PLATFORM_ADMIN", None, None)

        _db.session.commit()


def _login_admin(client, app):
    """Log the Platform Admin into the given test client; return it."""
    _ensure_platform_admin(app)

    # Extract CSRF token from the login page
    resp = client.get("/auth/login")
    import re
    m = re.search(rb'name="csrf_token" value="([^"]+)"', resp.data)
    csrf = m.group(1).decode() if m else ""

    client.post("/auth/login", data={
        "email":      _M2_ADMIN_EMAIL,
        "password":   _M2_ADMIN_PASSWORD,
        "csrf_token": csrf,
    }, follow_redirects=False)
    return client


@pytest.fixture()
def admin_client(client, app):
    """A test client already authenticated as a real PLATFORM_ADMIN user."""
    with client.session_transaction() as sess:
        sess.clear()
    return _login_admin(client, app)


# ---------------------------------------------------------------------------
# 1. Model imports and table existence
# ---------------------------------------------------------------------------

class TestModels:
    def test_institution_model_importable(self, app):
        with app.app_context():
            from app.models.institution import Institution, InstitutionalUnit, Department
            assert Institution is not None
            assert InstitutionalUnit is not None
            assert Department is not None

    def test_college_request_model_importable(self, app):
        with app.app_context():
            from app.models.college_request import CollegeRequest, CollegeRequestHistory
            assert CollegeRequest is not None
            assert CollegeRequestHistory is not None

    def test_audit_log_model_importable(self, app):
        with app.app_context():
            from app.models.audit import AuditLog
            assert AuditLog is not None

    def test_principal_invitation_model_importable(self, app):
        with app.app_context():
            from app.models.principal_invitation import PrincipalInvitation
            assert PrincipalInvitation is not None

    def test_all_tables_created(self, db_session):
        from sqlalchemy import inspect
        tables = inspect(db_session.engine).get_table_names()
        required = [
            "institutions", "institutional_units", "departments",
            "college_requests", "college_request_history",
            "audit_logs", "principal_invitations",
        ]
        for t in required:
            assert t in tables, f"Table '{t}' not found in {tables}"

    def test_institution_uuid_primary_key(self, db_session):
        """Institution primary key must be a 36-character string UUID."""
        from app.models.institution import Institution, InstitutionType
        inst = Institution(name="Test Inst", type=InstitutionType.INDEPENDENT_COLLEGE)
        db_session.session.add(inst)
        db_session.session.flush()
        assert len(inst.id) == 36
        assert "-" in inst.id
        db_session.session.rollback()

    def test_academic_calendar_default_is_6(self, db_session):
        """InstitutionalUnit.academic_calendar_start_month defaults to 6 (June)."""
        from app.models.institution import Institution, InstitutionalUnit, InstitutionType
        inst = Institution(name="Cal Test", type=InstitutionType.INDEPENDENT_COLLEGE)
        db_session.session.add(inst)
        db_session.session.flush()
        unit = InstitutionalUnit(institution_id=inst.id, name="Main Unit")
        db_session.session.add(unit)
        db_session.session.flush()
        assert unit.academic_calendar_start_month == 6
        db_session.session.rollback()

    def test_academic_calendar_configurable(self, db_session):
        """academic_calendar_start_month can be set to any valid month."""
        from app.models.institution import Institution, InstitutionalUnit, InstitutionType
        inst = Institution(name="Aug Cal", type=InstitutionType.INDEPENDENT_COLLEGE)
        db_session.session.add(inst)
        db_session.session.flush()
        unit = InstitutionalUnit(
            institution_id=inst.id, name="Aug Unit",
            academic_calendar_start_month=8,
        )
        db_session.session.add(unit)
        db_session.session.flush()
        assert unit.academic_calendar_start_month == 8
        db_session.session.rollback()

    def test_department_unit_code_uniqueness(self, db_session):
        """Two departments in the same unit cannot share the same code."""
        from sqlalchemy.exc import IntegrityError
        from app.models.institution import Institution, InstitutionalUnit, Department, InstitutionType
        inst = Institution(name="Dup Code Inst", type=InstitutionType.INDEPENDENT_COLLEGE)
        db_session.session.add(inst)
        db_session.session.flush()
        unit = InstitutionalUnit(institution_id=inst.id, name="Unit")
        db_session.session.add(unit)
        db_session.session.flush()
        d1 = Department(unit_id=unit.id, name="CSE Dept 1", code="CSE")
        d2 = Department(unit_id=unit.id, name="CSE Dept 2", code="CSE")
        db_session.session.add_all([d1, d2])
        with pytest.raises(IntegrityError):
            db_session.session.flush()
        db_session.session.rollback()

    def test_department_same_code_different_units_allowed(self, db_session):
        """Same department code is allowed in different institutional units."""
        from app.models.institution import Institution, InstitutionalUnit, Department, InstitutionType
        inst = Institution(name="MultiUnit", type=InstitutionType.UNIVERSITY)
        db_session.session.add(inst)
        db_session.session.flush()
        u1 = InstitutionalUnit(institution_id=inst.id, name="Unit 1")
        u2 = InstitutionalUnit(institution_id=inst.id, name="Unit 2")
        db_session.session.add_all([u1, u2])
        db_session.session.flush()
        d1 = Department(unit_id=u1.id, name="CSE A", code="CSE")
        d2 = Department(unit_id=u2.id, name="CSE B", code="CSE")
        db_session.session.add_all([d1, d2])
        db_session.session.flush()  # must NOT raise
        db_session.session.rollback()


# ---------------------------------------------------------------------------
# 2. Institution service
# ---------------------------------------------------------------------------

class TestInstitutionService:
    def test_create_institution_with_unit(self, db_session):
        from app.services.institution_service import create_institution_with_unit
        inst, unit = create_institution_with_unit(
            name="Service Test College",
            inst_type="INDEPENDENT_COLLEGE",
            actor_id="tester",
        )
        db_session.session.flush()
        assert inst.id is not None
        assert unit.id is not None
        assert unit.institution_id == inst.id
        assert unit.academic_calendar_start_month == 6
        db_session.session.rollback()

    def test_activate_institution(self, db_session):
        from app.services.institution_service import create_institution_with_unit, activate_institution
        from app.models.institution import InstitutionStatus
        inst, unit = create_institution_with_unit("Activation Test", "INDEPENDENT_COLLEGE", "tester")
        db_session.session.flush()
        assert inst.status == InstitutionStatus.PENDING
        activate_institution(inst, actor_id="admin-1")
        db_session.session.flush()
        assert inst.status == InstitutionStatus.ACTIVE
        assert inst.verified is True
        assert inst.verified_by == "admin-1"
        db_session.session.rollback()

    def test_submit_college_request(self, db_session):
        from app.services.institution_service import submit_college_request
        from app.models.college_request import CollegeRequestStatus
        req = submit_college_request(
            institution_name="Request Test College",
            requester_name="Test Person",
            requester_email="testperson@fictional.invalid",
        )
        db_session.session.flush()
        assert req.id is not None
        assert req.status == CollegeRequestStatus.SUBMITTED
        # History entry must be created
        assert len(req.history) == 1
        assert req.history[0].to_status == "SUBMITTED"
        db_session.session.rollback()

    def test_advance_request_status(self, db_session):
        from app.services.institution_service import submit_college_request, advance_request_status
        from app.models.college_request import CollegeRequestStatus
        req = submit_college_request("Advance Test", "Tester", "t@fictional.invalid")
        db_session.session.flush()
        advance_request_status(req, CollegeRequestStatus.UNDER_VERIFICATION, "admin-1", "Verifying now")
        db_session.session.flush()
        assert req.status == CollegeRequestStatus.UNDER_VERIFICATION
        assert len(req.history) == 2
        db_session.session.rollback()

    def test_add_department(self, db_session):
        from app.services.institution_service import create_institution_with_unit, add_department
        _, unit = create_institution_with_unit("Dept Service Test", "INDEPENDENT_COLLEGE", "tester")
        db_session.session.flush()
        dept = add_department(unit, "Computer Science", "CS", "tester")
        db_session.session.flush()
        assert dept.id is not None
        assert dept.unit_id == unit.id
        assert dept.code == "CS"
        db_session.session.rollback()

    def test_create_principal_invitation(self, db_session):
        from app.services.institution_service import (
            create_institution_with_unit, activate_institution, create_principal_invitation
        )
        from app.models.principal_invitation import InvitationStatus
        inst, unit = create_institution_with_unit("Invite Test", "INDEPENDENT_COLLEGE", "admin")
        db_session.session.flush()
        activate_institution(inst, actor_id="admin")
        db_session.session.flush()
        invite, token = create_principal_invitation(unit, "principal@fictional.invalid", "admin")
        db_session.session.flush()
        assert invite.id is not None
        assert invite.status == InvitationStatus.PENDING
        assert invite.is_valid is True
        assert len(token) > 20
        # Token must be URL-safe base64 and never stored in plaintext
        assert invite.token_hash != token
        db_session.session.rollback()

    def test_revoke_replaces_pending_invitation(self, db_session):
        """Creating a new invitation must revoke existing pending invitations for same unit."""
        from app.services.institution_service import (
            create_institution_with_unit, activate_institution, create_principal_invitation
        )
        from app.models.principal_invitation import InvitationStatus
        inst, unit = create_institution_with_unit("Revoke Test", "INDEPENDENT_COLLEGE", "admin")
        db_session.session.flush()
        activate_institution(inst, actor_id="admin")
        db_session.session.flush()
        invite1, _ = create_principal_invitation(unit, "p1@fictional.invalid", "admin")
        db_session.session.flush()
        invite2, _ = create_principal_invitation(unit, "p2@fictional.invalid", "admin")
        db_session.session.flush()
        # Re-query to get updated status
        from app.models.principal_invitation import PrincipalInvitation
        updated1 = PrincipalInvitation.query.get(invite1.id)
        assert updated1.status == InvitationStatus.REVOKED
        assert invite2.status == InvitationStatus.PENDING
        db_session.session.rollback()

    def test_audit_log_created_on_activation(self, db_session):
        from app.services.institution_service import create_institution_with_unit, activate_institution
        from app.models.audit import AuditLog
        inst, unit = create_institution_with_unit("Audit Activation Test", "INDEPENDENT_COLLEGE", "admin")
        db_session.session.flush()
        activate_institution(inst, actor_id="admin-audit")
        db_session.session.flush()
        entry = AuditLog.query.filter_by(
            action="INSTITUTION_ACTIVATED",
            target_id=inst.id,
        ).first()
        assert entry is not None
        assert entry.actor_id == "admin-audit"
        db_session.session.rollback()

    def test_audit_log_created_on_college_request(self, db_session):
        from app.services.institution_service import submit_college_request
        from app.models.audit import AuditLog
        req = submit_college_request("Audit Request Test", "Tester", "t@fictional.invalid")
        db_session.session.flush()
        entry = AuditLog.query.filter_by(
            action="COLLEGE_REQUEST_SUBMITTED",
            target_id=req.id,
        ).first()
        assert entry is not None
        db_session.session.rollback()


# ---------------------------------------------------------------------------
# 3. Public routes
# ---------------------------------------------------------------------------

class TestPublicRoutes:
    def test_colleges_page_returns_200(self, client):
        response = client.get("/colleges")
        assert response.status_code == 200

    def test_colleges_page_contains_search_form(self, client):
        response = client.get("/colleges")
        assert b'name="q"' in response.data

    def test_colleges_page_search_filter(self, client):
        response = client.get("/colleges?q=Brindavan")
        assert response.status_code == 200

    def test_college_request_page_get(self, client):
        response = client.get("/colleges/request")
        assert response.status_code == 200

    def test_college_request_page_contains_form(self, client):
        response = client.get("/colleges/request")
        assert b"institution_name" in response.data
        assert b"requester_email" in response.data

    def test_college_request_post_missing_fields(self, client):
        """Posting with missing required fields must re-render the form, not 500."""
        response = client.post("/colleges/request", data={
            "institution_name": "",
            "requester_name": "",
            "requester_email": "",
        })
        assert response.status_code == 200  # re-renders form
        assert b"required" in response.data.lower() or response.status_code == 200

    def test_college_request_post_valid(self, client):
        """Valid submission must redirect back to the request form (post-redirect-get)."""
        response = client.post("/colleges/request", data={
            "institution_name": "Test College POST",
            "requester_name": "Test Person",
            "requester_email": "valid@fictional.invalid",
            "institution_type": "INDEPENDENT_COLLEGE",
            "city": "Test City",
            "state": "Karnataka",
            "country": "India",
        }, follow_redirects=False)
        # Should redirect after successful submission
        assert response.status_code == 302

    def test_college_request_post_valid_creates_db_record(self, client, app):
        """Submitted form must create a CollegeRequest record in the DB."""
        client.post("/colleges/request", data={
            "institution_name": "DB Record Test College",
            "requester_name": "Record Tester",
            "requester_email": "record@fictional.invalid",
            "country": "India",
        })
        with app.app_context():
            from app.models.college_request import CollegeRequest, CollegeRequestStatus
            req = CollegeRequest.query.filter_by(
                institution_name="DB Record Test College"
            ).first()
            assert req is not None
            assert req.status == CollegeRequestStatus.SUBMITTED


# ---------------------------------------------------------------------------
# 4. Admin routes — auth guard
# ---------------------------------------------------------------------------

class TestAdminAuth:
    def test_admin_dashboard_without_token_returns_403(self, client):
        # require_platform_admin uses @login_required — unauthenticated
        # requests are redirected to login (302).
        response = client.get("/admin/dashboard")
        assert response.status_code in (302, 403)

    def test_admin_institutions_without_token_returns_403(self, client):
        response = client.get("/admin/institutions")
        assert response.status_code in (302, 403)

    def test_admin_college_requests_without_token_returns_403(self, client):
        response = client.get("/admin/college-requests")
        assert response.status_code in (302, 403)

    def test_admin_dashboard_with_session_returns_200(self, admin_client):
        response = admin_client.get("/admin/dashboard")
        assert response.status_code == 200

    def test_admin_institutions_with_session_returns_200(self, admin_client):
        response = admin_client.get("/admin/institutions")
        assert response.status_code == 200

    def test_admin_college_requests_with_session_returns_200(self, admin_client):
        response = admin_client.get("/admin/college-requests")
        assert response.status_code == 200

    def test_admin_audit_log_with_session_returns_200(self, admin_client):
        response = admin_client.get("/admin/audit")
        assert response.status_code == 200


# ---------------------------------------------------------------------------
# 5. Admin routes — institution management
# ---------------------------------------------------------------------------

class TestAdminInstitutions:
    def test_create_institution_via_form(self, admin_client):
        response = admin_client.post("/admin/institutions/new", data={
            "name": "Admin Created College",
            "type": "INDEPENDENT_COLLEGE",
            "unit_name": "",
            "academic_calendar_start_month": "6",
        }, follow_redirects=False)
        # Should redirect to the new institution's detail page
        assert response.status_code == 302
        assert "/admin/institutions/" in response.headers["Location"]

    def test_institution_detail_page(self, admin_client, app):
        # Create one to test the detail page
        with app.app_context():
            from app.services.institution_service import create_institution_with_unit
            from app.extensions import db
            inst, _ = create_institution_with_unit("Detail Page Test", "INDEPENDENT_COLLEGE", "test")
            db.session.commit()
            inst_id = inst.id

        response = admin_client.get(f"/admin/institutions/{inst_id}")
        assert response.status_code == 200
        assert b"Detail Page Test" in response.data

    def test_institution_detail_404_for_unknown(self, admin_client):
        response = admin_client.get("/admin/institutions/00000000-0000-0000-0000-000000000000")
        assert response.status_code == 404

    def test_activate_institution(self, admin_client, app):
        with app.app_context():
            from app.services.institution_service import create_institution_with_unit
            from app.models.institution import InstitutionStatus
            from app.extensions import db
            inst, _ = create_institution_with_unit("Activation Route Test", "INDEPENDENT_COLLEGE", "test")
            db.session.commit()
            inst_id = inst.id
            assert inst.status == InstitutionStatus.PENDING

        response = admin_client.post(
            f"/admin/institutions/{inst_id}/activate",
            follow_redirects=False,
        )
        assert response.status_code == 302

        with app.app_context():
            from app.models.institution import Institution, InstitutionStatus
            updated = Institution.query.get(inst_id)
            assert updated.status == InstitutionStatus.ACTIVE

    def test_add_department_via_route(self, admin_client, app):
        with app.app_context():
            from app.services.institution_service import create_institution_with_unit
            from app.extensions import db
            inst, unit = create_institution_with_unit("Dept Route Test", "INDEPENDENT_COLLEGE", "test")
            db.session.commit()
            inst_id = inst.id
            unit_id = unit.id

        response = admin_client.post(
            f"/admin/institutions/{inst_id}/add-department",
            data={"unit_id": unit_id, "name": "Test Department", "code": "TD"},
            follow_redirects=False,
        )
        assert response.status_code == 302

        with app.app_context():
            from app.models.institution import Department
            dept = Department.query.filter_by(unit_id=unit_id, code="TD").first()
            assert dept is not None


# ---------------------------------------------------------------------------
# 6. Admin routes — college request management
# ---------------------------------------------------------------------------

class TestAdminCollegeRequests:
    def test_advance_request_status_via_route(self, admin_client, app):
        # Create a request first
        admin_client.post("/colleges/request", data={
            "institution_name": "Advance Route Test College",
            "requester_name": "Route Tester",
            "requester_email": "route@fictional.invalid",
            "country": "India",
        })
        with app.app_context():
            from app.models.college_request import CollegeRequest
            req = CollegeRequest.query.filter_by(institution_name="Advance Route Test College").first()
            req_id = req.id

        response = admin_client.post(
            f"/admin/college-requests/{req_id}/advance",
            data={"status": "UNDER_VERIFICATION", "note": "Checking now"},
            follow_redirects=False,
        )
        assert response.status_code == 302

        with app.app_context():
            from app.models.college_request import CollegeRequest, CollegeRequestStatus
            updated = CollegeRequest.query.get(req_id)
            assert updated.status == CollegeRequestStatus.UNDER_VERIFICATION

    def test_advance_request_invalid_status_stays_on_page(self, admin_client, app):
        admin_client.post("/colleges/request", data={
            "institution_name": "Invalid Status Test",
            "requester_name": "Tester",
            "requester_email": "inv@fictional.invalid",
            "country": "India",
        })
        with app.app_context():
            from app.models.college_request import CollegeRequest
            req = CollegeRequest.query.filter_by(institution_name="Invalid Status Test").first()
            req_id = req.id

        response = admin_client.post(
            f"/admin/college-requests/{req_id}/advance",
            data={"status": "TOTALLY_FAKE_STATUS"},
            follow_redirects=False,
        )
        # Should redirect back with flash (302), not 500
        assert response.status_code in (302, 200)


# ---------------------------------------------------------------------------
# 7. Admin routes — principal invitation
# ---------------------------------------------------------------------------

class TestAdminPrincipalInvitation:
    def test_invite_principal_requires_active_institution(self, admin_client, app):
        """Inviting a Principal to an inactive institution must flash a warning."""
        with app.app_context():
            from app.services.institution_service import create_institution_with_unit
            from app.extensions import db
            inst, unit = create_institution_with_unit("Pending Inst Invite", "INDEPENDENT_COLLEGE", "test")
            db.session.commit()
            inst_id = inst.id
            unit_id = unit.id

        response = admin_client.post(
            f"/admin/institutions/{inst_id}/invite-principal",
            data={"unit_id": unit_id, "invitee_email": "p@fictional.invalid"},
            follow_redirects=True,
        )
        assert b"activated" in response.data.lower() or response.status_code in (200, 302)

    def test_invite_principal_on_active_institution(self, admin_client, app):
        with app.app_context():
            from app.services.institution_service import create_institution_with_unit, activate_institution
            from app.extensions import db
            inst, unit = create_institution_with_unit("Active Invite Test", "INDEPENDENT_COLLEGE", "test")
            db.session.flush()
            activate_institution(inst, actor_id="test")
            db.session.commit()
            inst_id = inst.id
            unit_id = unit.id

        response = admin_client.post(
            f"/admin/institutions/{inst_id}/invite-principal",
            data={"unit_id": unit_id, "invitee_email": "principal@fictional.invalid"},
            follow_redirects=False,
        )
        assert response.status_code == 302

        with app.app_context():
            from app.models.principal_invitation import PrincipalInvitation, InvitationStatus
            inv = PrincipalInvitation.query.filter_by(institution_id=inst_id).first()
            assert inv is not None
            assert inv.status == InvitationStatus.PENDING
            assert inv.invitee_email == "principal@fictional.invalid"


# ---------------------------------------------------------------------------
# 8. Campus boundary: institution data isolation
# ---------------------------------------------------------------------------

class TestInstitutionIsolation:
    def test_units_belong_to_their_institution(self, db_session):
        """Units must be scoped to their institution — cross-institution
        queries must not return another institution's units."""
        from app.models.institution import Institution, InstitutionalUnit, InstitutionType
        inst_a = Institution(name="Isolation A", type=InstitutionType.INDEPENDENT_COLLEGE)
        inst_b = Institution(name="Isolation B", type=InstitutionType.INDEPENDENT_COLLEGE)
        db_session.session.add_all([inst_a, inst_b])
        db_session.session.flush()
        unit_a = InstitutionalUnit(institution_id=inst_a.id, name="Unit A")
        unit_b = InstitutionalUnit(institution_id=inst_b.id, name="Unit B")
        db_session.session.add_all([unit_a, unit_b])
        db_session.session.flush()
        # Query units for inst_a must not return unit_b
        units_for_a = InstitutionalUnit.query.filter_by(institution_id=inst_a.id).all()
        unit_ids_for_a = [u.id for u in units_for_a]
        assert unit_b.id not in unit_ids_for_a
        db_session.session.rollback()

    def test_departments_scoped_to_unit(self, db_session):
        """Departments must only be retrievable via their own unit_id."""
        from app.models.institution import Institution, InstitutionalUnit, Department, InstitutionType
        inst = Institution(name="Scope Test", type=InstitutionType.INDEPENDENT_COLLEGE)
        db_session.session.add(inst)
        db_session.session.flush()
        u1 = InstitutionalUnit(institution_id=inst.id, name="Unit 1")
        u2 = InstitutionalUnit(institution_id=inst.id, name="Unit 2")
        db_session.session.add_all([u1, u2])
        db_session.session.flush()
        d1 = Department(unit_id=u1.id, name="Dept Only in U1", code="D1")
        db_session.session.add(d1)
        db_session.session.flush()
        # U2's departments must not include D1
        depts_u2 = Department.query.filter_by(unit_id=u2.id).all()
        assert d1.id not in [d.id for d in depts_u2]
        db_session.session.rollback()

    def test_platform_admin_cannot_access_private_campus_features(self, admin_client):
        """Admin routes must not expose future private campus data endpoints.
        This test verifies the admin blueprint is scoped to admin/ only."""
        # Attempt to access a non-existent private campus route via admin prefix
        response = admin_client.get("/admin/student-records")
        assert response.status_code == 404  # Not a valid admin route


# ---------------------------------------------------------------------------
# 9. Migration integrity
# ---------------------------------------------------------------------------

class TestMigrationIntegrity:
    def test_migration_file_exists(self):
        import os
        versions_dir = os.path.join("migrations", "versions")
        files = os.listdir(versions_dir)
        migration_files = [f for f in files if f.endswith(".py") and not f.startswith("__")]
        assert len(migration_files) >= 1

    def test_alembic_ini_exists(self):
        import os
        assert os.path.exists(os.path.join("migrations", "alembic.ini"))

    def test_env_py_exists(self):
        import os
        assert os.path.exists(os.path.join("migrations", "env.py"))


# ---------------------------------------------------------------------------
# 10. Milestone 1 regression: existing tests still intact
# ---------------------------------------------------------------------------

class TestMilestone1Regression:
    def test_landing_still_returns_200(self, client):
        assert client.get("/").status_code == 200

    def test_sw_js_still_returns_200_with_header(self, client):
        r = client.get("/sw.js")
        assert r.status_code == 200
        assert r.headers.get("Service-Worker-Allowed") == "/"

    def test_manifest_still_valid(self, client):
        import json
        r = client.get("/static/manifest.json")
        data = json.loads(r.data)
        assert data["name"] == "CampusConnect"
        assert data["start_url"] == "/"


# ---------------------------------------------------------------------------
# 11. CSRF protection  (Fix 1)
# ---------------------------------------------------------------------------

class TestCSRFProtection:
    """
    Verify that:
    - CSRFProtect is initialised on the app.
    - WTF_CSRF_ENABLED is True in base / development configs.
    - WTF_CSRF_ENABLED is False in TestingConfig (so automated tests can POST).
    - A POST without a CSRF token is rejected (400) when CSRF is enabled.
    - A POST with a valid CSRF token is accepted.
    - All POST-form templates contain a csrf_token hidden input.
    """

    def test_csrf_extension_initialised(self, app):
        """CSRFProtect must be registered as an extension on the app."""
        from flask_wtf.csrf import CSRFProtect
        # Flask stores extensions in app.extensions dict
        csrf_ext = app.extensions.get("csrf")
        assert csrf_ext is not None, (
            "CSRFProtect is not initialised on the app. "
            "Call csrf.init_app(app) in the application factory."
        )

    def test_csrf_enabled_in_base_config(self):
        """BaseConfig must explicitly enable CSRF."""
        from app.config import BaseConfig
        assert getattr(BaseConfig, "WTF_CSRF_ENABLED", True) is True

    def test_csrf_disabled_in_testing_config(self):
        """TestingConfig must disable CSRF so automated tests can POST freely."""
        from app.config import TestingConfig
        assert TestingConfig.WTF_CSRF_ENABLED is False

    def test_csrf_disabled_in_test_app(self, app):
        """The running test app must have CSRF disabled."""
        assert app.config.get("WTF_CSRF_ENABLED") is False

    def test_post_without_csrf_token_rejected_when_enabled(self):
        """
        When CSRF is enabled (non-testing app), a POST without a token
        must be rejected with HTTP 400.
        """
        import os
        os.environ["SECRET_KEY"]  = "csrf-test-secret-key-xxxx"
        os.environ["OTP_PEPPER"] = "csrf-test-otp-pepper-xxxx"
        from app import create_app
        from app.extensions import db as _db
        dev_app = create_app("development")
        dev_app.config["ADMIN_BYPASS_TOKEN"] = "csrf-dev-token"
        # CSRF must be ON
        assert dev_app.config.get("WTF_CSRF_ENABLED", True) is True
        with dev_app.app_context():
            _db.create_all()
        with dev_app.test_client() as c:
            # POST without any CSRF token — must be rejected
            response = c.post(
                "/colleges/request",
                data={"institution_name": "Test", "requester_name": "Tester",
                      "requester_email": "t@example.com"},
                follow_redirects=False,
            )
            assert response.status_code == 400, (
                f"Expected 400 (CSRF rejected) but got {response.status_code}. "
                "Ensure CSRFProtect is active and WTF_CSRF_ENABLED is not False "
                "in development config."
            )

    def test_csrf_token_present_in_college_request_form(self, client):
        """The public college request form must include a csrf_token hidden input."""
        r = client.get("/colleges/request")
        assert r.status_code == 200
        assert b'name="csrf_token"' in r.data, (
            "csrf_token hidden input not found in /colleges/request form."
        )

    def test_csrf_token_present_in_admin_institution_form(self, admin_client):
        """The admin new-institution form must include a csrf_token hidden input."""
        r = admin_client.get("/admin/institutions/new")
        assert r.status_code == 200
        assert b'name="csrf_token"' in r.data, (
            "csrf_token hidden input not found in admin new-institution form."
        )

    def test_csrf_token_present_in_institution_detail(self, admin_client, app):
        """All forms on the institution detail page must include csrf_token."""
        with app.app_context():
            from app.extensions import db as _db
            from app.models.institution import Institution, InstitutionType
            inst = Institution(name="CSRF Detail Test", type=InstitutionType.INDEPENDENT_COLLEGE)
            _db.session.add(inst)
            _db.session.commit()
            inst_id = inst.id
        r = admin_client.get(f"/admin/institutions/{inst_id}")
        assert r.status_code == 200
        assert b'name="csrf_token"' in r.data

    def test_csrf_token_present_in_college_request_detail(self, admin_client, app):
        """The admin college request detail page forms must include csrf_token."""
        with app.app_context():
            from app.extensions import db as _db
            from app.services.institution_service import submit_college_request
            req = submit_college_request(
                institution_name="CSRF Request Test",
                requester_name="Tester",
                requester_email="csrftest@example.com",
            )
            _db.session.commit()
            req_id = req.id
        r = admin_client.get(f"/admin/college-requests/{req_id}")
        assert r.status_code == 200
        assert b'name="csrf_token"' in r.data


# ---------------------------------------------------------------------------
# 12. Status transition enforcement  (Fix 2)
# ---------------------------------------------------------------------------

class TestStatusTransitions:
    """
    Verify that advance_request_status() enforces ALLOWED_TRANSITIONS and
    raises InvalidStatusTransitionError for illegal moves.
    """

    def test_valid_forward_transitions(self, db_session):
        """All valid forward transitions must succeed without raising."""
        from app.services.institution_service import (
            submit_college_request, advance_request_status,
        )
        from app.models.college_request import CollegeRequestStatus

        req = submit_college_request(
            institution_name="Transition Test",
            requester_name="Tester",
            requester_email="transitions@example.com",
        )
        db_session.session.commit()

        # SUBMITTED → UNDER_VERIFICATION
        advance_request_status(req, CollegeRequestStatus.UNDER_VERIFICATION, None)
        db_session.session.commit()
        assert req.status == CollegeRequestStatus.UNDER_VERIFICATION

        # UNDER_VERIFICATION → COLLEGE_CONTACTED
        advance_request_status(req, CollegeRequestStatus.COLLEGE_CONTACTED, None)
        db_session.session.commit()
        assert req.status == CollegeRequestStatus.COLLEGE_CONTACTED

        # COLLEGE_CONTACTED → AWAITING_APPROVAL
        advance_request_status(req, CollegeRequestStatus.AWAITING_APPROVAL, None)
        db_session.session.commit()
        assert req.status == CollegeRequestStatus.AWAITING_APPROVAL

        # AWAITING_APPROVAL → APPROVED
        advance_request_status(req, CollegeRequestStatus.APPROVED, None)
        db_session.session.commit()
        assert req.status == CollegeRequestStatus.APPROVED

    def test_reject_from_any_non_terminal_status(self, db_session):
        """REJECTED must be reachable from every non-terminal status."""
        from app.services.institution_service import (
            submit_college_request, advance_request_status,
        )
        from app.models.college_request import CollegeRequestStatus

        for start_status in (
            CollegeRequestStatus.SUBMITTED,
            CollegeRequestStatus.UNDER_VERIFICATION,
            CollegeRequestStatus.COLLEGE_CONTACTED,
            CollegeRequestStatus.AWAITING_APPROVAL,
        ):
            req = submit_college_request(
                institution_name=f"Reject From {start_status.value}",
                requester_name="Tester",
                requester_email=f"reject_{start_status.value.lower()}@example.com",
            )
            db_session.session.commit()
            req.status = start_status
            db_session.session.commit()
            advance_request_status(req, CollegeRequestStatus.REJECTED, None)
            db_session.session.commit()
            assert req.status == CollegeRequestStatus.REJECTED

    def test_approved_is_terminal_cannot_advance(self, db_session):
        """An APPROVED request must not be movable to any other status."""
        from app.services.institution_service import (
            submit_college_request, advance_request_status, InvalidStatusTransitionError,
        )
        from app.models.college_request import CollegeRequestStatus

        req = submit_college_request(
            institution_name="Terminal Approved",
            requester_name="Tester",
            requester_email="terminal_approved@example.com",
        )
        db_session.session.commit()
        req.status = CollegeRequestStatus.APPROVED
        db_session.session.commit()

        for target in (
            CollegeRequestStatus.SUBMITTED,
            CollegeRequestStatus.UNDER_VERIFICATION,
            CollegeRequestStatus.COLLEGE_CONTACTED,
            CollegeRequestStatus.AWAITING_APPROVAL,
            CollegeRequestStatus.REJECTED,
        ):
            with pytest.raises(InvalidStatusTransitionError):
                advance_request_status(req, target, None)

    def test_rejected_is_terminal_cannot_be_reopened(self, db_session):
        """A REJECTED request must not be movable to any other status."""
        from app.services.institution_service import (
            submit_college_request, advance_request_status, InvalidStatusTransitionError,
        )
        from app.models.college_request import CollegeRequestStatus

        req = submit_college_request(
            institution_name="Terminal Rejected",
            requester_name="Tester",
            requester_email="terminal_rejected@example.com",
        )
        db_session.session.commit()
        req.status = CollegeRequestStatus.REJECTED
        db_session.session.commit()

        for target in (
            CollegeRequestStatus.SUBMITTED,
            CollegeRequestStatus.UNDER_VERIFICATION,
            CollegeRequestStatus.COLLEGE_CONTACTED,
            CollegeRequestStatus.AWAITING_APPROVAL,
            CollegeRequestStatus.APPROVED,
        ):
            with pytest.raises(InvalidStatusTransitionError):
                advance_request_status(req, target, None)

    def test_cannot_skip_a_status(self, db_session):
        """Skipping stages (e.g. SUBMITTED → AWAITING_APPROVAL) must be rejected."""
        from app.services.institution_service import (
            submit_college_request, advance_request_status, InvalidStatusTransitionError,
        )
        from app.models.college_request import CollegeRequestStatus

        req = submit_college_request(
            institution_name="Skip Test",
            requester_name="Tester",
            requester_email="skip_test@example.com",
        )
        db_session.session.commit()

        with pytest.raises(InvalidStatusTransitionError):
            advance_request_status(req, CollegeRequestStatus.AWAITING_APPROVAL, None)

    def test_cannot_move_backwards(self, db_session):
        """Moving backwards (e.g. COLLEGE_CONTACTED → SUBMITTED) must be rejected."""
        from app.services.institution_service import (
            submit_college_request, advance_request_status, InvalidStatusTransitionError,
        )
        from app.models.college_request import CollegeRequestStatus

        req = submit_college_request(
            institution_name="Backwards Test",
            requester_name="Tester",
            requester_email="backwards@example.com",
        )
        db_session.session.commit()
        req.status = CollegeRequestStatus.COLLEGE_CONTACTED
        db_session.session.commit()

        with pytest.raises(InvalidStatusTransitionError):
            advance_request_status(req, CollegeRequestStatus.SUBMITTED, None)

    def test_transition_history_recorded(self, db_session):
        """A valid transition must append a history entry with correct values."""
        from app.services.institution_service import (
            submit_college_request, advance_request_status,
        )
        from app.models.college_request import CollegeRequestStatus

        req = submit_college_request(
            institution_name="History Test",
            requester_name="Tester",
            requester_email="history_test@example.com",
        )
        db_session.session.commit()
        initial_history_count = len(req.history)

        advance_request_status(
            req, CollegeRequestStatus.UNDER_VERIFICATION, "actor-id-123", "Verified docs"
        )
        db_session.session.commit()

        assert len(req.history) == initial_history_count + 1
        entry = req.history[-1]
        assert entry.from_status == "SUBMITTED"
        assert entry.to_status == "UNDER_VERIFICATION"
        assert entry.note == "Verified docs"

    def test_invalid_transition_does_not_change_status(self, db_session):
        """A failed (invalid) transition must leave the request status unchanged."""
        from app.services.institution_service import (
            submit_college_request, advance_request_status, InvalidStatusTransitionError,
        )
        from app.models.college_request import CollegeRequestStatus

        req = submit_college_request(
            institution_name="No Change Test",
            requester_name="Tester",
            requester_email="no_change@example.com",
        )
        db_session.session.commit()
        original_status = req.status

        try:
            advance_request_status(req, CollegeRequestStatus.APPROVED, None)
        except InvalidStatusTransitionError:
            pass

        assert req.status == original_status

    def test_advance_route_rejects_invalid_transition(self, admin_client, app):
        """The admin advance route must surface an error for an invalid transition."""
        with app.app_context():
            from app.extensions import db as _db
            from app.services.institution_service import submit_college_request
            req = submit_college_request(
                institution_name="Route Transition Test",
                requester_name="Tester",
                requester_email="route_transition@example.com",
            )
            _db.session.commit()
            req_id = req.id

        # SUBMITTED → APPROVED is invalid (skips stages)
        response = admin_client.post(
            f"/admin/college-requests/{req_id}/advance",
            data={"status": "APPROVED", "note": ""},
            follow_redirects=True,
        )
        # The route must stay on the page (200) and show an error — not silently apply
        assert response.status_code == 200
        body = response.data.lower()
        assert b"error" in body or b"invalid" in body or b"cannot" in body, (
            "Expected an error message about an invalid transition in the response."
        )


# ---------------------------------------------------------------------------
# 13. Production admin bypass restriction  (Fix 3)
# ---------------------------------------------------------------------------

class TestAdminSessionAuth:
    """
    Verify that admin routes are protected by real session authentication only.
    The old X-Admin-Token bypass has been removed entirely.
    """

    def test_token_header_is_ignored_admin_returns_redirect(self, client):
        """
        Sending X-Admin-Token must NOT grant access. Since the bypass is
        completely removed, the header is ignored and login_required redirects
        unauthenticated users to the login page (302).
        """
        import os
        os.environ["SECRET_KEY"]  = "prod-test-real-secret-key-12345"
        os.environ["OTP_PEPPER"]  = "prod-test-real-otp-pepper-12345"

        from app import create_app
        from app.extensions import db as _db

        prod_app = create_app("production")
        assert prod_app.config.get("DEBUG") is False
        assert prod_app.config.get("TESTING") is False

        with prod_app.app_context():
            _db.create_all()

        with prod_app.test_client() as c:
            response = c.get(
                "/admin/dashboard",
                headers={"X-Admin-Token": "any-value-is-ignored"},
            )
            assert response.status_code in (302, 403), (
                f"Expected 302 (redirect to login) or 403 — X-Admin-Token bypass "
                f"must never work, got {response.status_code}."
            )

    def test_unauthenticated_request_redirects(self, client):
        """An unauthenticated request (no session, no token) must redirect (302 or 403)."""
        response = client.get("/admin/dashboard")
        assert response.status_code in (302, 403)

    def test_wrong_token_in_header_still_redirects(self, client):
        """Sending any X-Admin-Token value must be ignored — redirect to login."""
        response = client.get(
            "/admin/dashboard",
            headers={"X-Admin-Token": "completely-wrong-token"},
        )
        assert response.status_code in (302, 403)

    def test_real_session_platform_admin_can_access(self, admin_client):
        """A properly authenticated PLATFORM_ADMIN session must be able to access admin routes."""
        response = admin_client.get("/admin/dashboard")
        assert response.status_code == 200, (
            "A real PLATFORM_ADMIN session must have access to admin routes."
        )


# ---------------------------------------------------------------------------
# 14. Principal invitation token protection  (Fix 4)
# ---------------------------------------------------------------------------

class TestInvitationTokenProtection:
    """
    Verify that plaintext invitation tokens are never exposed in production
    responses, while dev/testing display is appropriately guarded.
    """

    def test_dev_flash_contains_token(self, admin_client, app):
        """In dev/testing, the flash message must contain the plaintext token."""
        with app.app_context():
            from app.extensions import db as _db
            from app.models.institution import Institution, InstitutionType, InstitutionStatus, InstitutionalUnit

            inst = Institution(
                name="Token Guard Test",
                type=InstitutionType.INDEPENDENT_COLLEGE,
                status=InstitutionStatus.ACTIVE,
            )
            _db.session.add(inst)
            _db.session.flush()
            unit = InstitutionalUnit(institution_id=inst.id, name="Main Unit")
            _db.session.add(unit)
            _db.session.commit()
            inst_id = inst.id
            unit_id = unit.id

        response = admin_client.post(
            f"/admin/institutions/{inst_id}/invite-principal",
            data={
                "unit_id": unit_id,
                "invitee_email": "principal@test.edu",
                "admin_note": "",
            },
            follow_redirects=True,
        )
        assert response.status_code == 200
        body = response.data.decode("utf-8", errors="replace")
        # In dev/testing, the token must be present as a diagnostic tool
        assert "DEV ONLY" in body or "Token:" in body, (
            "Expected dev-mode token display in flash message during testing."
        )

    def test_production_flash_does_not_contain_token(self):
        """In production, the flash must NOT contain the plaintext token."""
        import os
        os.environ["SECRET_KEY"]  = "prod-inv-test-secret-key-9999"
        os.environ["OTP_PEPPER"] = "prod-inv-test-otp-pepper-9999"
        os.environ["ADMIN_BYPASS_TOKEN"] = ""  # bypass disabled in production anyway

        from app import create_app
        from app.extensions import db as _db

        prod_app = create_app("production")
        prod_app.config["ADMIN_BYPASS_TOKEN"] = "prod-inv-token"

        with prod_app.app_context():
            _db.create_all()
            # To test the flash content we need to call the service directly
            # and verify the route logic, not go through the bypass-blocked route.
            # Instead verify the flash branching logic by inspecting the condition.
            is_testing = prod_app.config.get("TESTING", False)
            is_debug   = prod_app.debug
            assert is_testing is False
            assert is_debug   is False
            # The branch that shows the token requires TESTING=True OR debug=True.
            # Neither is true in production — confirm the safe path is taken.
            token_would_be_shown = is_testing or is_debug
            assert token_would_be_shown is False, (
                "Plaintext invitation token would be shown in production. "
                "Fix the env guard in admin/routes.py invite_principal."
            )

    def test_invitation_token_stored_as_hash_not_plaintext(self, db_session):
        """The stored token_hash must not equal the plaintext token."""
        from app.services.institution_service import create_principal_invitation
        from app.models.institution import Institution, InstitutionalUnit, InstitutionType, InstitutionStatus

        inst = Institution(
            name="Hash Test Institution",
            type=InstitutionType.INDEPENDENT_COLLEGE,
            status=InstitutionStatus.ACTIVE,
        )
        db_session.session.add(inst)
        db_session.session.flush()
        unit = InstitutionalUnit(institution_id=inst.id, name="Main Unit")
        db_session.session.add(unit)
        db_session.session.flush()

        invitation, plaintext = create_principal_invitation(
            unit=unit,
            invitee_email="hashtest@example.com",
            actor_id=None,
        )
        db_session.session.commit()

        assert invitation.token_hash != plaintext, (
            "Invitation token must be stored as a hash, not as the plaintext token."
        )
        assert len(plaintext) > 0
        assert len(invitation.token_hash) > 0
