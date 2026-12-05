"""
CampusConnect — tests/test_milestone3.py

Milestone 3 test suite: Authentication and Verification.

Coverage:
  1. Model structure — User, StudentRegistry, FacultyRegistry, OTPRecord,
     PasswordResetToken, Role, RoleAppointment
  2. Password hashing — Argon2id / PBKDF2 fallback, constant-time compare
  3. OTP generation and HMAC — correct key, no plaintext stored
  4. Student registration — Phase A claim, OTP dispatch, claim release on SMTP fail
  5. OTP verification — success path, expired, wrong code, attempt limit
  6. Attempt limit enforcement — max 5, no bypass after exhaustion
  7. Resend — claim_token rotated, old OTP invalidated, race protection
  8. Concurrent claim prevention — duplicate claim rejected
  9. Faculty registration — new user path, PENDING_APPROVAL status, no role yet
  10. Multi-campus faculty linking — existing ACTIVE user reused, no duplicate
  11. Login — success, wrong password, suspended, rejected
  12. Password reset lifecycle — token hash, expiry, single-use, constant-time
  13. RoleAppointment RBAC — STUDENT role created on registration, FACULTY not
      created until approval
  14. PENDING_APPROVAL access restriction — routes return appropriate redirects
  15. CLI cleanup — expired OTPs released, orphaned claims cleared, idempotent
  16. Auth routes — pages render, POST flows, CSRF enforced
  17. Milestone 1+2 regression — existing tests unaffected
"""

from __future__ import annotations

import os
import pytest

# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    os.environ["SECRET_KEY"] = "test-secret-m3-xxxx"
    os.environ["OTP_PEPPER"] = "test-otp-pepper-m3"
    from app import create_app
    application = create_app("testing")
    application.config["MAIL_SUPPRESS_SEND"] = True   # suppress real email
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


@pytest.fixture()
def student_role(db_session):
    from app.models.rbac import Role
    r = Role.query.filter_by(name="STUDENT").first()
    if not r:
        r = Role(name="STUDENT", description="Verified student")
        db_session.session.add(r)
        db_session.session.commit()
    return r


@pytest.fixture()
def faculty_role(db_session):
    from app.models.rbac import Role
    r = Role.query.filter_by(name="FACULTY").first()
    if not r:
        r = Role(name="FACULTY", description="Verified faculty member")
        db_session.session.add(r)
        db_session.session.commit()
    return r


def _make_unit(db_session, name="Test Unit"):
    from app.models.institution import Institution, InstitutionalUnit, InstitutionType, InstitutionStatus
    inst = Institution(name=f"Inst for {name}", type=InstitutionType.INDEPENDENT_COLLEGE,
                       status=InstitutionStatus.ACTIVE)
    db_session.session.add(inst)
    db_session.session.flush()
    unit = InstitutionalUnit(institution_id=inst.id, name=name)
    db_session.session.add(unit)
    db_session.session.flush()
    return unit


def _make_student_reg(db_session, unit_id, usn="1TS22CS001",
                      email="student@test.edu", linked=False):
    from app.models.registry import StudentRegistry, EnrolmentStatus
    reg = StudentRegistry(
        unit_id          = unit_id,
        usn              = usn,
        name             = "Test Student",
        registered_email = email,
        enrolment_status = EnrolmentStatus.ACTIVE,
    )
    db_session.session.add(reg)
    db_session.session.flush()
    return reg


def _make_faculty_reg(db_session, unit_id, emp_id="FAC-001",
                      email="faculty@test.edu"):
    from app.models.registry import FacultyRegistry, EmploymentStatus
    reg = FacultyRegistry(
        unit_id          = unit_id,
        employee_id      = emp_id,
        name             = "Test Faculty",
        registered_email = email,
        employment_status= EmploymentStatus.ACTIVE,
    )
    db_session.session.add(reg)
    db_session.session.flush()
    return reg


# ═══════════════════════════════════════════════════════════════════════════
# 1. Model structure
# ═══════════════════════════════════════════════════════════════════════════

class TestModelStructure:
    def test_user_model_importable(self, app):
        with app.app_context():
            from app.models.user import User, AccountStatus
            assert User.__tablename__ == "users"

    def test_student_registry_importable(self, app):
        with app.app_context():
            from app.models.registry import StudentRegistry
            assert StudentRegistry.__tablename__ == "student_registry"

    def test_faculty_registry_importable(self, app):
        with app.app_context():
            from app.models.registry import FacultyRegistry
            assert FacultyRegistry.__tablename__ == "faculty_registry"

    def test_otp_record_importable(self, app):
        with app.app_context():
            from app.models.otp import OTPRecord, OTPPurpose
            assert OTPRecord.__tablename__ == "otp_records"

    def test_password_reset_token_importable(self, app):
        with app.app_context():
            from app.models.otp import PasswordResetToken
            assert PasswordResetToken.__tablename__ == "password_reset_tokens"

    def test_role_model_importable(self, app):
        with app.app_context():
            from app.models.rbac import Role
            assert Role.__tablename__ == "roles"

    def test_role_appointment_importable(self, app):
        with app.app_context():
            from app.models.rbac import RoleAppointment
            assert RoleAppointment.__tablename__ == "role_appointments"

    def test_no_user_roles_table(self, db_session):
        """user_roles must not exist — role_appointments is the sole RBAC table."""
        from app.extensions import db
        inspector = db.inspect(db.engine)
        tables = inspector.get_table_names()
        assert "user_roles" not in tables, (
            "user_roles table must not exist. "
            "role_appointments is the sole RBAC source of truth (Blocker B5)."
        )

    def test_all_m3_tables_created(self, db_session):
        from app.extensions import db
        inspector = db.inspect(db.engine)
        tables = inspector.get_table_names()
        required = [
            "users", "student_registry", "faculty_registry",
            "otp_records", "password_reset_tokens",
            "roles", "permissions", "role_permissions", "role_appointments",
            "appointment_permission_grants",
        ]
        for t in required:
            assert t in tables, f"Table '{t}' not found in schema."

    def test_user_uuid_primary_key(self, db_session):
        from app.models.user import User, AccountStatus
        import re
        u = User(email="uuid_test@test.edu", account_status=AccountStatus.PENDING_PROFILE)
        db_session.session.add(u)
        db_session.session.flush()
        assert re.match(r"[0-9a-f\-]{32,36}", u.id)

    def test_student_registry_unit_usn_unique(self, db_session):
        from sqlalchemy.exc import IntegrityError
        unit = _make_unit(db_session, "USN Unique Test Unit")
        _make_student_reg(db_session, unit.id, "1TS22CS999", "a@test.edu")
        db_session.session.commit()
        with pytest.raises(IntegrityError):
            _make_student_reg(db_session, unit.id, "1TS22CS999", "b@test.edu")
            db_session.session.commit()
        db_session.session.rollback()

    def test_faculty_registry_unit_empid_unique(self, db_session):
        from sqlalchemy.exc import IntegrityError
        unit = _make_unit(db_session, "EmpID Unique Test Unit")
        _make_faculty_reg(db_session, unit.id, "DUP-001", "x@test.edu")
        db_session.session.commit()
        with pytest.raises(IntegrityError):
            _make_faculty_reg(db_session, unit.id, "DUP-001", "y@test.edu")
            db_session.session.commit()
        db_session.session.rollback()

    def test_user_email_globally_unique(self, db_session):
        from sqlalchemy.exc import IntegrityError
        from app.models.user import User, AccountStatus
        u1 = User(email="dup@test.edu", account_status=AccountStatus.PENDING_PROFILE)
        u2 = User(email="dup@test.edu", account_status=AccountStatus.PENDING_PROFILE)
        db_session.session.add(u1)
        db_session.session.flush()
        db_session.session.add(u2)
        with pytest.raises(IntegrityError):
            db_session.session.flush()
        db_session.session.rollback()


# ═══════════════════════════════════════════════════════════════════════════
# 2. Password hashing
# ═══════════════════════════════════════════════════════════════════════════

class TestPasswordHashing:
    def test_hash_password_returns_non_plaintext(self, app):
        with app.app_context():
            from app.services.auth_service import _hash_password
            h = _hash_password("mysecretpassword")
            assert h != "mysecretpassword"
            assert len(h) > 20

    def test_verify_correct_password(self, app):
        with app.app_context():
            from app.services.auth_service import _hash_password, verify_password
            h = _hash_password("correcthorsebattery")
            assert verify_password("correcthorsebattery", h) is True

    def test_reject_wrong_password(self, app):
        with app.app_context():
            from app.services.auth_service import _hash_password, verify_password
            h = _hash_password("correcthorsebattery")
            assert verify_password("wrongpassword", h) is False

    def test_hash_is_not_stored_as_plaintext(self, app):
        with app.app_context():
            from app.services.auth_service import _hash_password
            pw = "testpassword123"
            h  = _hash_password(pw)
            assert pw not in h

    def test_two_hashes_of_same_password_differ(self, app):
        """Hashes must use a random salt — no two hashes should be identical."""
        with app.app_context():
            from app.services.auth_service import _hash_password
            h1 = _hash_password("samepassword")
            h2 = _hash_password("samepassword")
            assert h1 != h2


# ═══════════════════════════════════════════════════════════════════════════
# 3. OTP generation and HMAC
# ═══════════════════════════════════════════════════════════════════════════

class TestOTPGeneration:
    def test_otp_is_6_digits(self, app):
        with app.app_context():
            from app.services.auth_service import _generate_otp
            for _ in range(20):
                otp = _generate_otp()
                assert len(otp) == 6
                assert otp.isdigit()

    def test_otp_zero_padded(self, app):
        """Values like 5 must become '000005'."""
        with app.app_context():
            from app.services.auth_service import _generate_otp
            # Generate many — statistically some will be small
            otps = [_generate_otp() for _ in range(100)]
            for otp in otps:
                assert len(otp) == 6

    def test_otp_hmac_uses_pepper_not_secret_key(self, app):
        with app.app_context():
            from app.services.auth_service import _hmac_otp
            import hmac as hmac_lib, hashlib
            pepper = app.config["OTP_PEPPER"]
            otp    = "123456"
            expected = hmac_lib.new(pepper.encode(), otp.encode(), hashlib.sha256).hexdigest()
            assert _hmac_otp(otp) == expected

    def test_otp_hmac_not_equal_to_plaintext(self, app):
        with app.app_context():
            from app.services.auth_service import _hmac_otp
            assert _hmac_otp("123456") != "123456"

    def test_different_otps_produce_different_hmacs(self, app):
        with app.app_context():
            from app.services.auth_service import _hmac_otp
            assert _hmac_otp("111111") != _hmac_otp("222222")

    def test_otp_record_stores_hmac_not_plaintext(self, db_session, app):
        """OTPRecord.otp_hmac must never equal the plaintext."""
        from app.models.otp import OTPRecord, OTPPurpose
        from datetime import datetime, timezone, timedelta
        otp_plain = "654321"
        with app.app_context():
            from app.services.auth_service import _hmac_otp
            otp_hash = _hmac_otp(otp_plain)
        record = OTPRecord(
            email       = "hmactest@test.edu",
            purpose     = OTPPurpose.REGISTRATION,
            otp_hmac    = otp_hash,
            expires_at  = datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        db_session.session.add(record)
        db_session.session.commit()
        assert record.otp_hmac != otp_plain
        assert record.otp_hmac == otp_hash


# ═══════════════════════════════════════════════════════════════════════════
# 4. Phase A claim — atomic registry locking
# ═══════════════════════════════════════════════════════════════════════════

class TestPhaseAClaim:
    def test_claim_sets_claim_in_progress(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import _claim_student_registry
            unit = _make_unit(db_session, "Claim Test Unit 1")
            _make_student_reg(db_session, unit.id)
            db_session.session.commit()
            reg = _claim_student_registry(unit.id, "1TS22CS001", "student@test.edu")
            assert reg is not None
            assert reg.claim_in_progress is True
            assert reg.claim_token is not None
            assert reg.claim_expires_at is not None

    def test_claim_rejected_if_already_claimed(self, db_session, app):
        """A second concurrent claim attempt must be rejected."""
        with app.app_context():
            from app.services.auth_service import _claim_student_registry
            from datetime import datetime, timezone, timedelta
            unit = _make_unit(db_session, "Claim Test Unit 2")
            reg = _make_student_reg(db_session, unit.id, "1TS22CS002", "s2@test.edu")
            reg.claim_in_progress = True
            reg.claim_token       = "existing-token"
            reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=5)
            db_session.session.commit()
            result = _claim_student_registry(unit.id, "1TS22CS002", "s2@test.edu")
            assert result is None

    def test_expired_claim_can_be_taken_over(self, db_session, app):
        """An orphaned expired claim must be replaceable."""
        with app.app_context():
            from app.services.auth_service import _claim_student_registry
            from datetime import datetime, timezone, timedelta
            unit = _make_unit(db_session, "Claim Test Unit 3")
            reg = _make_student_reg(db_session, unit.id, "1TS22CS003", "s3@test.edu")
            reg.claim_in_progress = True
            reg.claim_token       = "old-expired-token"
            reg.claim_expires_at  = datetime.now(timezone.utc) - timedelta(minutes=1)
            db_session.session.commit()
            result = _claim_student_registry(unit.id, "1TS22CS003", "s3@test.edu")
            assert result is not None
            assert result.claim_token != "old-expired-token"

    def test_claim_rejected_if_already_linked(self, db_session, app):
        """A registry row with linked_user_id must not be claimed again."""
        with app.app_context():
            from app.services.auth_service import _claim_student_registry
            from app.models.user import User, AccountStatus
            unit = _make_unit(db_session, "Claim Test Unit 4")
            reg  = _make_student_reg(db_session, unit.id, "1TS22CS004", "s4@test.edu")
            user = User(email="already@test.edu", account_status=AccountStatus.ACTIVE)
            db_session.session.add(user)
            db_session.session.flush()
            reg.linked_user_id = user.id
            db_session.session.commit()
            result = _claim_student_registry(unit.id, "1TS22CS004", "s4@test.edu")
            assert result is None

    def test_claim_rejected_for_inactive_registry(self, db_session, app):
        """An INACTIVE registry record must not be claimable."""
        with app.app_context():
            from app.services.auth_service import _claim_student_registry
            from app.models.registry import StudentRegistry, EnrolmentStatus
            unit = _make_unit(db_session, "Claim Test Unit 5")
            reg  = _make_student_reg(db_session, unit.id, "1TS22CS005", "s5@test.edu")
            reg.enrolment_status = EnrolmentStatus.INACTIVE
            db_session.session.commit()
            result = _claim_student_registry(unit.id, "1TS22CS005", "s5@test.edu")
            assert result is None

    def test_claim_rejected_for_wrong_usn(self, db_session, app):
        """Wrong USN must not match any registry record."""
        with app.app_context():
            from app.services.auth_service import _claim_student_registry
            unit = _make_unit(db_session, "Claim Test Unit 6")
            _make_student_reg(db_session, unit.id, "1TS22CS006", "s6@test.edu")
            db_session.session.commit()
            result = _claim_student_registry(unit.id, "WRONG-USN", "s6@test.edu")
            assert result is None

    def test_claim_rejected_for_wrong_email(self, db_session, app):
        """Wrong email for a valid USN must not match."""
        with app.app_context():
            from app.services.auth_service import _claim_student_registry
            unit = _make_unit(db_session, "Claim Test Unit 7")
            _make_student_reg(db_session, unit.id, "1TS22CS007", "s7@test.edu")
            db_session.session.commit()
            result = _claim_student_registry(unit.id, "1TS22CS007", "wrong@test.edu")
            assert result is None


# ═══════════════════════════════════════════════════════════════════════════
# 5. OTP verification — success path
# ═══════════════════════════════════════════════════════════════════════════

class TestOTPVerification:
    def _setup_student_otp(self, db_session, app, email="verify_ok@test.edu",
                            usn="1VT22CS001"):
        """Create a registry, claim it, and insert an OTP record manually."""
        from app.models.otp import OTPRecord, OTPPurpose
        from app.services.auth_service import _hmac_otp, _generate_otp
        from datetime import datetime, timezone, timedelta
        import secrets

        unit = _make_unit(db_session, f"Verify Unit {usn}")
        reg  = _make_student_reg(db_session, unit.id, usn, email)
        token = secrets.token_hex(16)
        reg.claim_in_progress = True
        reg.claim_token       = token
        reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=10)
        db_session.session.flush()

        otp_plain = _generate_otp()
        otp_hmac  = _hmac_otp(otp_plain)
        otp_rec   = OTPRecord(
            email         = email,
            purpose       = OTPPurpose.REGISTRATION,
            otp_hmac      = otp_hmac,
            registry_uuid = reg.id,
            claim_token   = token,
            expires_at    = datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        db_session.session.add(otp_rec)
        db_session.session.commit()
        return reg, otp_plain, token

    def test_correct_otp_creates_user(self, db_session, app, student_role):
        with app.app_context():
            from app.services.auth_service import verify_student_otp
            reg, otp_plain, _ = self._setup_student_otp(db_session, app,
                                                          "correct_otp@test.edu", "1VT22CS002")
            user = verify_student_otp("correct_otp@test.edu", otp_plain)
            assert user is not None
            assert user.id is not None

    def test_correct_otp_links_registry(self, db_session, app, student_role):
        with app.app_context():
            from app.services.auth_service import verify_student_otp
            from app.models.registry import StudentRegistry
            reg, otp_plain, _ = self._setup_student_otp(db_session, app,
                                                          "link_check@test.edu", "1VT22CS003")
            user = verify_student_otp("link_check@test.edu", otp_plain)
            refreshed = db_session.session.get(StudentRegistry, reg.id)
            assert refreshed.linked_user_id == user.id
            assert refreshed.claim_in_progress is False
            assert refreshed.claim_token is None

    def test_correct_otp_sets_pending_profile_status(self, db_session, app, student_role):
        with app.app_context():
            from app.services.auth_service import verify_student_otp
            from app.models.user import AccountStatus
            reg, otp_plain, _ = self._setup_student_otp(db_session, app,
                                                          "status_check@test.edu", "1VT22CS004")
            user = verify_student_otp("status_check@test.edu", otp_plain)
            assert user.account_status == AccountStatus.PENDING_PROFILE

    def test_correct_otp_creates_student_role_appointment(self, db_session, app, student_role):
        with app.app_context():
            from app.services.auth_service import verify_student_otp
            from app.models.rbac import RoleAppointment
            reg, otp_plain, _ = self._setup_student_otp(db_session, app,
                                                          "role_check@test.edu", "1VT22CS005")
            user = verify_student_otp("role_check@test.edu", otp_plain)
            appt = RoleAppointment.query.filter_by(user_id=user.id).first()
            assert appt is not None
            assert appt.role.name == "STUDENT"
            assert appt.unit_id == reg.unit_id

    def test_wrong_otp_raises_otp_error(self, db_session, app, student_role):
        with app.app_context():
            from app.services.auth_service import verify_student_otp, OTPError
            self._setup_student_otp(db_session, app, "wrong_otp@test.edu", "1VT22CS006")
            with pytest.raises(OTPError):
                verify_student_otp("wrong_otp@test.edu", "000000")

    def test_wrong_otp_does_not_create_user(self, db_session, app, student_role):
        with app.app_context():
            from app.services.auth_service import verify_student_otp, OTPError
            from app.models.user import User
            self._setup_student_otp(db_session, app, "no_user@test.edu", "1VT22CS007")
            try:
                verify_student_otp("no_user@test.edu", "000000")
            except OTPError:
                pass
            user = User.query.filter_by(email="no_user@test.edu").first()
            assert user is None

    def test_used_otp_cannot_be_verified_again(self, db_session, app, student_role):
        """Once verified, the OTP must not work a second time."""
        with app.app_context():
            from app.services.auth_service import verify_student_otp, OTPError
            reg, otp_plain, _ = self._setup_student_otp(db_session, app,
                                                          "used_otp@test.edu", "1VT22CS008")
            verify_student_otp("used_otp@test.edu", otp_plain)
            with pytest.raises(OTPError):
                verify_student_otp("used_otp@test.edu", otp_plain)


# ═══════════════════════════════════════════════════════════════════════════
# 6. OTP expiry and attempt limits
# ═══════════════════════════════════════════════════════════════════════════

class TestOTPExpiryAndLimits:
    def test_expired_otp_raises_otp_error(self, db_session, app):
        with app.app_context():
            from app.models.otp import OTPRecord, OTPPurpose
            from app.services.auth_service import verify_student_otp, OTPError, _hmac_otp
            from datetime import datetime, timezone, timedelta
            import secrets

            unit  = _make_unit(db_session, "Expiry Test Unit")
            reg   = _make_student_reg(db_session, unit.id, "1EX22CS001", "expired@test.edu")
            token = secrets.token_hex(16)
            reg.claim_in_progress = True
            reg.claim_token       = token
            reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=10)
            db_session.session.flush()

            otp_rec = OTPRecord(
                email         = "expired@test.edu",
                purpose       = OTPPurpose.REGISTRATION,
                otp_hmac      = _hmac_otp("123456"),
                registry_uuid = reg.id,
                claim_token   = token,
                expires_at    = datetime.now(timezone.utc) - timedelta(minutes=1),  # already expired
            )
            db_session.session.add(otp_rec)
            db_session.session.commit()

            with pytest.raises(OTPError) as exc_info:
                verify_student_otp("expired@test.edu", "123456")
            assert "expired" in str(exc_info.value).lower()

    def test_attempt_limit_raises_after_five(self, db_session, app):
        with app.app_context():
            from app.models.otp import OTPRecord, OTPPurpose
            from app.services.auth_service import verify_student_otp, OTPError, _hmac_otp, _generate_otp
            from datetime import datetime, timezone, timedelta
            import secrets

            unit  = _make_unit(db_session, "Attempt Limit Unit")
            reg   = _make_student_reg(db_session, unit.id, "1AL22CS001", "attempt@test.edu")
            token = secrets.token_hex(16)
            reg.claim_in_progress = True
            reg.claim_token       = token
            reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=10)
            db_session.session.flush()

            correct_otp = _generate_otp()
            otp_rec = OTPRecord(
                email         = "attempt@test.edu",
                purpose       = OTPPurpose.REGISTRATION,
                otp_hmac      = _hmac_otp(correct_otp),
                registry_uuid = reg.id,
                claim_token   = token,
                expires_at    = datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            db_session.session.add(otp_rec)
            db_session.session.commit()

            max_attempts = app.config.get("MAX_OTP_ATTEMPTS", 5)
            # Exhaust with wrong codes
            for _ in range(max_attempts):
                try:
                    verify_student_otp("attempt@test.edu", "000000")
                except OTPError:
                    pass

            # Even correct code must now be rejected
            with pytest.raises(OTPError):
                verify_student_otp("attempt@test.edu", correct_otp)

    def test_claim_released_after_attempt_limit(self, db_session, app):
        """After attempts exhausted, the registry claim must be released."""
        with app.app_context():
            from app.models.otp import OTPRecord, OTPPurpose
            from app.models.registry import StudentRegistry
            from app.services.auth_service import verify_student_otp, OTPError, _hmac_otp
            from datetime import datetime, timezone, timedelta
            import secrets

            unit  = _make_unit(db_session, "Claim Release Unit")
            reg   = _make_student_reg(db_session, unit.id, "1CR22CS001", "release@test.edu")
            token = secrets.token_hex(16)
            reg.claim_in_progress = True
            reg.claim_token       = token
            reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=10)
            db_session.session.flush()
            reg_id = reg.id

            otp_rec = OTPRecord(
                email         = "release@test.edu",
                purpose       = OTPPurpose.REGISTRATION,
                otp_hmac      = _hmac_otp("999999"),
                registry_uuid = reg.id,
                claim_token   = token,
                expires_at    = datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            db_session.session.add(otp_rec)
            db_session.session.commit()

            max_attempts = app.config.get("MAX_OTP_ATTEMPTS", 5)
            for _ in range(max_attempts + 1):
                try:
                    verify_student_otp("release@test.edu", "000000")
                except OTPError:
                    pass

            refreshed = db_session.session.get(StudentRegistry, reg_id)
            assert refreshed.claim_in_progress is False, (
                "Registry claim must be released after OTP attempt limit is exhausted."
            )


# ═══════════════════════════════════════════════════════════════════════════
# 7. OTP resend — claim_token rotation
# ═══════════════════════════════════════════════════════════════════════════

class TestOTPResend:
    def test_resend_rotates_claim_token(self, db_session, app):
        with app.app_context():
            from app.models.otp import OTPRecord, OTPPurpose
            from app.models.registry import StudentRegistry
            from app.services.auth_service import resend_otp, _hmac_otp
            from datetime import datetime, timezone, timedelta
            import secrets

            unit  = _make_unit(db_session, "Resend Unit 1")
            reg   = _make_student_reg(db_session, unit.id, "1RO22CS001", "resend1@test.edu")
            old_token = secrets.token_hex(16)
            reg.claim_in_progress = True
            reg.claim_token       = old_token
            reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=10)
            db_session.session.flush()
            reg_id = reg.id

            otp_rec = OTPRecord(
                email         = "resend1@test.edu",
                purpose       = OTPPurpose.REGISTRATION,
                otp_hmac      = _hmac_otp("123456"),
                registry_uuid = reg.id,
                claim_token   = old_token,
                expires_at    = datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            db_session.session.add(otp_rec)
            old_otp_id = None
            db_session.session.commit()
            old_otp_id = otp_rec.id

            # Resend — will fail to send email (MAIL_SUPPRESS_SEND doesn't suppress exceptions
            # in test; we use a try/except to isolate the important side-effect)
            try:
                resend_otp("resend1@test.edu", OTPPurpose.REGISTRATION)
            except Exception:
                pass

            # The old OTP must now have used_at set (invalidated).
            # Expire the session to force a fresh read from DB.
            db_session.session.expire_all()
            from app.models.otp import OTPRecord as _OTPRecord
            old = db_session.session.get(_OTPRecord, old_otp_id)
            assert old is None or old.used_at is not None, (
                "Old OTP row must be marked used after resend."
            )

    def test_old_otp_cannot_be_used_after_resend(self, db_session, app):
        """After a resend, the old OTP code must not verify successfully."""
        with app.app_context():
            from app.models.otp import OTPRecord, OTPPurpose
            from app.services.auth_service import (
                resend_otp, verify_student_otp, OTPError, _hmac_otp, _generate_otp,
            )
            from datetime import datetime, timezone, timedelta
            import secrets

            unit  = _make_unit(db_session, "Resend Race Unit")
            reg   = _make_student_reg(db_session, unit.id, "1RR22CS001", "resend_race@test.edu")
            old_token = secrets.token_hex(16)
            reg.claim_in_progress = True
            reg.claim_token       = old_token
            reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=10)
            db_session.session.flush()

            old_plain = _generate_otp()
            otp_rec = OTPRecord(
                email         = "resend_race@test.edu",
                purpose       = OTPPurpose.REGISTRATION,
                otp_hmac      = _hmac_otp(old_plain),
                registry_uuid = reg.id,
                claim_token   = old_token,
                expires_at    = datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            db_session.session.add(otp_rec)
            db_session.session.commit()

            # Simulate resend — this marks the old OTP used and rotates claim_token
            try:
                resend_otp("resend_race@test.edu", OTPPurpose.REGISTRATION)
            except Exception:
                pass   # SMTP failure expected; the claim rotation still happened

            # The old OTP plaintext must now fail verification
            with pytest.raises(OTPError):
                verify_student_otp("resend_race@test.edu", old_plain)


# ═══════════════════════════════════════════════════════════════════════════
# 8. Faculty registration — PENDING_APPROVAL, no role_appointment
# ═══════════════════════════════════════════════════════════════════════════

class TestFacultyRegistration:
    def _setup_faculty_otp(self, db_session, app, email, emp_id):
        from app.models.otp import OTPRecord, OTPPurpose
        from app.services.auth_service import _hmac_otp, _generate_otp
        from datetime import datetime, timezone, timedelta
        import secrets

        unit  = _make_unit(db_session, f"Faculty Unit {emp_id}")
        reg   = _make_faculty_reg(db_session, unit.id, emp_id, email)
        token = secrets.token_hex(16)
        reg.claim_in_progress = True
        reg.claim_token       = token
        reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=10)
        db_session.session.flush()

        otp_plain = _generate_otp()
        otp_rec   = OTPRecord(
            email         = email,
            purpose       = OTPPurpose.FACULTY_REGISTRATION,
            otp_hmac      = _hmac_otp(otp_plain),
            registry_uuid = reg.id,
            claim_token   = token,
            expires_at    = datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        db_session.session.add(otp_rec)
        db_session.session.commit()
        return reg, otp_plain

    def test_faculty_otp_creates_pending_user(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import verify_faculty_otp
            from app.models.user import AccountStatus
            reg, otp_plain = self._setup_faculty_otp(db_session, app,
                                                      "faculty_new@test.edu", "FAC-REG-001")
            user = verify_faculty_otp("faculty_new@test.edu", otp_plain)
            assert user.account_status == AccountStatus.PENDING_APPROVAL

    def test_faculty_otp_no_role_appointment(self, db_session, app):
        """Faculty must have NO role_appointment until Principal approves."""
        with app.app_context():
            from app.services.auth_service import verify_faculty_otp
            from app.models.rbac import RoleAppointment
            reg, otp_plain = self._setup_faculty_otp(db_session, app,
                                                      "faculty_norole@test.edu", "FAC-REG-002")
            user = verify_faculty_otp("faculty_norole@test.edu", otp_plain)
            appointments = RoleAppointment.query.filter_by(user_id=user.id).all()
            assert len(appointments) == 0, (
                "Faculty must NOT receive a role_appointment before Principal approval."
            )

    def test_faculty_otp_links_registry(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import verify_faculty_otp
            from app.models.registry import FacultyRegistry
            reg, otp_plain = self._setup_faculty_otp(db_session, app,
                                                      "faculty_link@test.edu", "FAC-REG-003")
            reg_id = reg.id
            user = verify_faculty_otp("faculty_link@test.edu", otp_plain)
            refreshed = db_session.session.get(FacultyRegistry, reg_id)
            assert refreshed.linked_user_id == user.id
            assert refreshed.claim_in_progress is False


# ═══════════════════════════════════════════════════════════════════════════
# 9. Multi-campus faculty — existing user linked, not duplicated
# ═══════════════════════════════════════════════════════════════════════════

class TestMultiCampusFaculty:
    def test_additional_campus_uses_existing_user(self, db_session, app):
        """
        When verify_additional_campus_otp_code is called for an existing ACTIVE
        user, the faculty_registry row must point to the EXISTING user.id —
        no new User record is created.
        """
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.models.otp import OTPRecord, OTPPurpose
            from app.models.registry import FacultyRegistry
            from app.services.auth_service import (
                verify_additional_campus_otp_code, _hmac_otp, _generate_otp,
            )
            from datetime import datetime, timezone, timedelta
            import secrets

            # Existing ACTIVE user (e.g. registered at their primary campus already)
            existing_user = User(
                email          = "multicampus@test.edu",
                account_status = AccountStatus.ACTIVE,
            )
            db_session.session.add(existing_user)
            db_session.session.flush()
            existing_id = existing_user.id

            # New campus registration
            unit2  = _make_unit(db_session, "Second Campus Unit")
            reg2   = _make_faculty_reg(db_session, unit2.id, "FAC-CAMP2-001",
                                        "campus2@test.edu")
            token  = secrets.token_hex(16)
            reg2.claim_in_progress = True
            reg2.claim_token       = token
            reg2.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=10)
            db_session.session.flush()

            otp_plain = _generate_otp()
            otp_rec   = OTPRecord(
                email         = "campus2@test.edu",
                purpose       = OTPPurpose.FACULTY_REGISTRATION,
                otp_hmac      = _hmac_otp(otp_plain),
                registry_uuid = reg2.id,
                claim_token   = token,
                expires_at    = datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            db_session.session.add(otp_rec)
            db_session.session.commit()
            reg2_id = reg2.id

            verify_additional_campus_otp_code(existing_user, "campus2@test.edu", otp_plain)

            # Registry must point to EXISTING user
            refreshed = db_session.session.get(FacultyRegistry, reg2_id)
            assert refreshed.linked_user_id == existing_id

            # No duplicate user with the campus email must have been created
            all_users = User.query.filter_by(email="campus2@test.edu").all()
            assert len(all_users) == 0, (
                "No new User should be created for an additional-campus registration."
            )

    def test_same_user_multiple_role_appointments(self, db_session, app, faculty_role):
        """A user can hold FACULTY appointments at multiple units simultaneously."""
        from app.models.user import User, AccountStatus
        from app.models.rbac import RoleAppointment, AppointmentStatus
        from datetime import datetime, timezone

        user = User(email="multiunit@test.edu", account_status=AccountStatus.ACTIVE)
        db_session.session.add(user)
        db_session.session.flush()

        unit_a = _make_unit(db_session, "Unit A for multi")
        unit_b = _make_unit(db_session, "Unit B for multi")

        appt_a = RoleAppointment(
            user_id        = user.id,
            role_id        = faculty_role.id,
            unit_id        = unit_a.id,
            status         = AppointmentStatus.ACTIVE,
            effective_from = datetime.now(timezone.utc),
        )
        appt_b = RoleAppointment(
            user_id        = user.id,
            role_id        = faculty_role.id,
            unit_id        = unit_b.id,
            status         = AppointmentStatus.ACTIVE,
            effective_from = datetime.now(timezone.utc),
        )
        db_session.session.add_all([appt_a, appt_b])
        db_session.session.commit()

        appointments = RoleAppointment.query.filter_by(user_id=user.id).all()
        assert len(appointments) == 2
        unit_ids = {a.unit_id for a in appointments}
        assert unit_a.id in unit_ids
        assert unit_b.id in unit_ids


# ═══════════════════════════════════════════════════════════════════════════
# 10. Login
# ═══════════════════════════════════════════════════════════════════════════

class TestLogin:
    def _create_active_user(self, db_session, app, email="login_test@test.edu"):
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        user = User(
            email          = email,
            password_hash  = _hash_password("securePass123"),
            account_status = AccountStatus.ACTIVE,
        )
        db_session.session.add(user)
        db_session.session.commit()
        return user

    def test_correct_credentials_return_user(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import authenticate_user
            self._create_active_user(db_session, app, "login_ok@test.edu")
            user = authenticate_user("login_ok@test.edu", "securePass123")
            assert user.email == "login_ok@test.edu"

    def test_wrong_password_raises_auth_error(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import authenticate_user, AuthError
            self._create_active_user(db_session, app, "login_wrong_pw@test.edu")
            with pytest.raises(AuthError):
                authenticate_user("login_wrong_pw@test.edu", "wrongpassword")

    def test_unknown_email_raises_auth_error(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import authenticate_user, AuthError
            with pytest.raises(AuthError):
                authenticate_user("doesnotexist@test.edu", "password")

    def test_suspended_user_cannot_login(self, db_session, app):
        """SUSPENDED accounts must be blocked from authenticating."""
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.services.auth_service import authenticate_user, AuthError, _hash_password
            user = User(
                email          = "suspended@test.edu",
                password_hash  = _hash_password("securePass123"),
                account_status = AccountStatus.SUSPENDED,
            )
            db_session.session.add(user)
            db_session.session.commit()
            with pytest.raises(AuthError):
                authenticate_user("suspended@test.edu", "securePass123")

    def test_rejected_user_can_login_for_status_page(self, db_session, app):
        """
        REJECTED users must be able to authenticate so they can reach the
        rejected-status page.  authenticate_user must NOT raise for REJECTED.
        The route layer will redirect them to /auth/rejected-status.
        """
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.services.auth_service import authenticate_user, _hash_password
            user = User(
                email          = "rejected_login@test.edu",
                password_hash  = _hash_password("securePass123"),
                account_status = AccountStatus.REJECTED,
            )
            db_session.session.add(user)
            db_session.session.commit()
            # Must NOT raise — REJECTED user gets a session, directed to status page
            result = authenticate_user("rejected_login@test.edu", "securePass123")
            assert result.account_status == AccountStatus.REJECTED

    def test_generic_error_prevents_enumeration(self, db_session, app):
        """Wrong password and unknown email must return the same error message."""
        with app.app_context():
            from app.services.auth_service import authenticate_user, AuthError, _hash_password
            from app.models.user import User, AccountStatus
            user = User(
                email          = "enumeration@test.edu",
                password_hash  = _hash_password("goodpassword"),
                account_status = AccountStatus.ACTIVE,
            )
            db_session.session.add(user)
            db_session.session.commit()

            try:
                authenticate_user("enumeration@test.edu", "wrongpassword")
                wrong_pw_msg = ""
            except AuthError as e:
                wrong_pw_msg = str(e)

            try:
                authenticate_user("nonexistent@test.edu", "somepassword")
                no_user_msg = ""
            except AuthError as e:
                no_user_msg = str(e)

            assert wrong_pw_msg == no_user_msg, (
                "Error message for wrong password must equal error for unknown email "
                "to prevent account enumeration."
            )

    def test_login_route_returns_200(self, client):
        r = client.get("/auth/login")
        assert r.status_code == 200

    def test_login_route_post_invalid(self, client):
        r = client.post("/auth/login", data={"email": "x@x.com", "password": "wrong"},
                        follow_redirects=True)
        assert r.status_code == 200
        assert b"Invalid" in r.data or b"invalid" in r.data


# ═══════════════════════════════════════════════════════════════════════════
# 11. Password reset
# ═══════════════════════════════════════════════════════════════════════════

class TestPasswordReset:
    def _create_active_user(self, db_session, app, email):
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        user = User(
            email          = email,
            password_hash  = _hash_password("oldpassword123"),
            account_status = AccountStatus.ACTIVE,
        )
        db_session.session.add(user)
        db_session.session.commit()
        return user

    def test_create_reset_token_returns_plaintext(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import create_password_reset_token
            self._create_active_user(db_session, app, "reset_tok@test.edu")
            token = create_password_reset_token("reset_tok@test.edu")
            assert token is not None
            assert len(token) > 20

    def test_token_stored_as_hash_not_plaintext(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import create_password_reset_token
            from app.models.otp import PasswordResetToken
            self._create_active_user(db_session, app, "reset_hash@test.edu")
            token = create_password_reset_token("reset_hash@test.edu")
            record = PasswordResetToken.query.filter_by(used_at=None).first()
            assert record is not None
            assert record.token_hash != token

    def test_unknown_email_returns_none(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import create_password_reset_token
            result = create_password_reset_token("nobody@test.edu")
            assert result is None

    def test_consume_token_changes_password(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import (
                create_password_reset_token, consume_password_reset_token,
                authenticate_user,
            )
            user = self._create_active_user(db_session, app, "reset_consume@test.edu")
            token = create_password_reset_token("reset_consume@test.edu")
            ok = consume_password_reset_token(token, "newpassword123!")
            assert ok is True
            # Old password must no longer work
            from app.services.auth_service import AuthError
            with pytest.raises(AuthError):
                authenticate_user("reset_consume@test.edu", "oldpassword123")
            # New password must work
            u = authenticate_user("reset_consume@test.edu", "newpassword123!")
            assert u is not None

    def test_consumed_token_cannot_be_reused(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import (
                create_password_reset_token, consume_password_reset_token,
            )
            self._create_active_user(db_session, app, "reset_reuse@test.edu")
            token = create_password_reset_token("reset_reuse@test.edu")
            consume_password_reset_token(token, "newpassword123!")
            # Second use must fail
            ok2 = consume_password_reset_token(token, "anotherpassword999")
            assert ok2 is False

    def test_expired_token_rejected(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import (
                create_password_reset_token, consume_password_reset_token,
            )
            from app.models.otp import PasswordResetToken
            from datetime import datetime, timezone, timedelta
            self._create_active_user(db_session, app, "reset_exp@test.edu")
            token = create_password_reset_token("reset_exp@test.edu")
            # Manually expire the token
            record = PasswordResetToken.query.filter_by(used_at=None).first()
            record.expires_at = datetime.now(timezone.utc) - timedelta(hours=2)
            db_session.session.commit()
            ok = consume_password_reset_token(token, "newpassword123")
            assert ok is False

    def test_invalid_token_rejected(self, db_session, app):
        with app.app_context():
            from app.services.auth_service import consume_password_reset_token
            ok = consume_password_reset_token("completely-fake-token-xyz", "newpassword")
            assert ok is False

    def test_forgot_password_route_returns_200(self, client):
        r = client.get("/auth/forgot-password")
        assert r.status_code == 200

    def test_reset_password_route_returns_200(self, client):
        r = client.get("/auth/reset-password/fake-token")
        assert r.status_code == 200


# ═══════════════════════════════════════════════════════════════════════════
# 12. RBAC — role_appointments is the sole source of truth
# ═══════════════════════════════════════════════════════════════════════════

class TestRBACModel:
    def test_active_appointment_is_active(self, db_session, app, student_role):
        from app.models.user import User, AccountStatus
        from app.models.rbac import RoleAppointment, AppointmentStatus
        from datetime import datetime, timezone

        unit = _make_unit(db_session, "RBAC Unit 1")
        user = User(email="rbac1@test.edu", account_status=AccountStatus.ACTIVE)
        db_session.session.add(user)
        db_session.session.flush()

        appt = RoleAppointment(
            user_id        = user.id,
            role_id        = student_role.id,
            unit_id        = unit.id,
            status         = AppointmentStatus.ACTIVE,
            effective_from = datetime.now(timezone.utc),
        )
        db_session.session.add(appt)
        db_session.session.commit()
        assert appt.is_active is True

    def test_revoked_appointment_is_not_active(self, db_session, app, student_role):
        from app.models.user import User, AccountStatus
        from app.models.rbac import RoleAppointment, AppointmentStatus
        from datetime import datetime, timezone

        unit = _make_unit(db_session, "RBAC Unit 2")
        user = User(email="rbac2@test.edu", account_status=AccountStatus.ACTIVE)
        db_session.session.add(user)
        db_session.session.flush()

        appt = RoleAppointment(
            user_id        = user.id,
            role_id        = student_role.id,
            unit_id        = unit.id,
            status         = AppointmentStatus.REVOKED,
            revoked_at     = datetime.now(timezone.utc),
            effective_from = datetime.now(timezone.utc),
        )
        db_session.session.add(appt)
        db_session.session.commit()
        assert appt.is_active is False

    def test_expired_appointment_is_not_active(self, db_session, app, student_role):
        from app.models.user import User, AccountStatus
        from app.models.rbac import RoleAppointment, AppointmentStatus
        from datetime import datetime, timezone, timedelta

        unit = _make_unit(db_session, "RBAC Unit 3")
        user = User(email="rbac3@test.edu", account_status=AccountStatus.ACTIVE)
        db_session.session.add(user)
        db_session.session.flush()

        appt = RoleAppointment(
            user_id         = user.id,
            role_id         = student_role.id,
            unit_id         = unit.id,
            status          = AppointmentStatus.ACTIVE,
            effective_from  = datetime.now(timezone.utc) - timedelta(days=10),
            effective_until = datetime.now(timezone.utc) - timedelta(days=1),
        )
        db_session.session.add(appt)
        db_session.session.commit()
        assert appt.is_active is False

    def test_has_active_role_helper(self, db_session, app, student_role):
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.models.rbac import RoleAppointment, AppointmentStatus
            from datetime import datetime, timezone

            unit = _make_unit(db_session, "RBAC Unit 4")
            user = User(email="rbac4@test.edu", account_status=AccountStatus.ACTIVE)
            db_session.session.add(user)
            db_session.session.flush()

            appt = RoleAppointment(
                user_id        = user.id,
                role_id        = student_role.id,
                unit_id        = unit.id,
                status         = AppointmentStatus.ACTIVE,
                effective_from = datetime.now(timezone.utc),
            )
            db_session.session.add(appt)
            db_session.session.commit()

            assert user.has_active_role("STUDENT", unit.id) is True
            assert user.has_active_role("FACULTY", unit.id) is False
            assert user.has_active_role("STUDENT", "other-unit-id") is False

    def test_role_scoped_to_unit(self, db_session, app, student_role):
        """Role held at unit A must NOT grant access at unit B."""
        with app.app_context():
            from app.models.user import User, AccountStatus
            from app.models.rbac import RoleAppointment, AppointmentStatus
            from datetime import datetime, timezone

            unit_a = _make_unit(db_session, "RBAC Scope Unit A")
            unit_b = _make_unit(db_session, "RBAC Scope Unit B")
            user   = User(email="rbac_scope@test.edu", account_status=AccountStatus.ACTIVE)
            db_session.session.add(user)
            db_session.session.flush()

            appt = RoleAppointment(
                user_id        = user.id,
                role_id        = student_role.id,
                unit_id        = unit_a.id,
                status         = AppointmentStatus.ACTIVE,
                effective_from = datetime.now(timezone.utc),
            )
            db_session.session.add(appt)
            db_session.session.commit()

            assert user.has_active_role("STUDENT", unit_a.id) is True
            assert user.has_active_role("STUDENT", unit_b.id) is False


# ═══════════════════════════════════════════════════════════════════════════
# 13. CLI cleanup command
# ═══════════════════════════════════════════════════════════════════════════

class TestCleanupCommand:
    def test_cleanup_dry_run_does_not_delete(self, db_session, app):
        """Dry-run must report counts but make no changes."""
        with app.app_context():
            from app.models.otp import OTPRecord, OTPPurpose
            from app.models.registry import StudentRegistry
            from datetime import datetime, timezone, timedelta
            import secrets

            unit  = _make_unit(db_session, "Cleanup Dry Unit")
            reg   = _make_student_reg(db_session, unit.id, "1CD22CS001", "cleanup_dry@test.edu")
            token = secrets.token_hex(16)
            reg.claim_in_progress = True
            reg.claim_token       = token
            reg.claim_expires_at  = datetime.now(timezone.utc) - timedelta(minutes=1)
            db_session.session.flush()

            # Expired OTP row
            from app.services.auth_service import _hmac_otp
            otp_rec = OTPRecord(
                email         = "cleanup_dry@test.edu",
                purpose       = OTPPurpose.REGISTRATION,
                otp_hmac      = _hmac_otp("123456"),
                registry_uuid = reg.id,
                claim_token   = token,
                expires_at    = datetime.now(timezone.utc) - timedelta(minutes=2),
            )
            db_session.session.add(otp_rec)
            db_session.session.commit()
            otp_id = otp_rec.id
            reg_id = reg.id

            # Run cleanup in dry-run mode (no --apply)
            from click.testing import CliRunner
            from app.cli import cleanup_command
            runner = CliRunner()
            result = runner.invoke(cleanup_command, ["--quiet"])
            assert result.exit_code == 0

            # OTP row must NOT have been deleted
            still_there = db_session.session.get(OTPRecord, otp_id)
            assert still_there is not None

            # Claim must NOT have been released
            reg_check = db_session.session.get(StudentRegistry, reg_id)
            assert reg_check.claim_in_progress is True

    def test_cleanup_apply_releases_expired_otp_claim(self, db_session, app):
        """--apply must release claim when OTP is expired and tokens match."""
        with app.app_context():
            from app.models.otp import OTPRecord, OTPPurpose
            from app.models.registry import StudentRegistry
            from app.services.auth_service import _hmac_otp
            from datetime import datetime, timezone, timedelta
            import secrets

            unit  = _make_unit(db_session, "Cleanup Apply Unit")
            reg   = _make_student_reg(db_session, unit.id, "1CA22CS001", "cleanup_apply@test.edu")
            token = secrets.token_hex(16)
            reg.claim_in_progress = True
            reg.claim_token       = token
            reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=5)
            db_session.session.flush()

            otp_rec = OTPRecord(
                email         = "cleanup_apply@test.edu",
                purpose       = OTPPurpose.REGISTRATION,
                otp_hmac      = _hmac_otp("123456"),
                registry_uuid = reg.id,
                claim_token   = token,
                expires_at    = datetime.now(timezone.utc) - timedelta(minutes=1),  # expired
            )
            db_session.session.add(otp_rec)
            db_session.session.commit()
            reg_id = reg.id

            from click.testing import CliRunner
            from app.cli import cleanup_command
            runner = CliRunner()
            result = runner.invoke(cleanup_command, ["--apply", "--quiet"])
            assert result.exit_code == 0

            reg_check = db_session.session.get(StudentRegistry, reg_id)
            assert reg_check.claim_in_progress is False, (
                "Claim must be released after --apply cleanup."
            )

    def test_cleanup_apply_clears_orphaned_claims(self, db_session, app):
        """--apply must clear claim rows with no OTP record (crash between Phase A/B)."""
        with app.app_context():
            from app.models.registry import StudentRegistry
            from datetime import datetime, timezone, timedelta
            import secrets

            unit  = _make_unit(db_session, "Orphan Claim Unit")
            reg   = _make_student_reg(db_session, unit.id, "1OC22CS001", "orphan@test.edu")
            reg.claim_in_progress = True
            reg.claim_token       = secrets.token_hex(16)
            reg.claim_expires_at  = datetime.now(timezone.utc) - timedelta(minutes=5)
            db_session.session.commit()
            reg_id = reg.id

            from click.testing import CliRunner
            from app.cli import cleanup_command
            runner = CliRunner()
            result = runner.invoke(cleanup_command, ["--apply", "--quiet"])
            assert result.exit_code == 0

            reg_check = db_session.session.get(StudentRegistry, reg_id)
            assert reg_check.claim_in_progress is False
            assert reg_check.claim_token is None

    def test_cleanup_idempotent(self, db_session, app):
        """Running cleanup twice must produce the same end state."""
        with app.app_context():
            from app.models.registry import StudentRegistry
            from datetime import datetime, timezone, timedelta
            import secrets

            unit  = _make_unit(db_session, "Idempotent Cleanup Unit")
            reg   = _make_student_reg(db_session, unit.id, "1ID22CS001", "idempotent@test.edu")
            reg.claim_in_progress = True
            reg.claim_token       = secrets.token_hex(16)
            reg.claim_expires_at  = datetime.now(timezone.utc) - timedelta(minutes=5)
            db_session.session.commit()
            reg_id = reg.id

            from click.testing import CliRunner
            from app.cli import cleanup_command
            runner = CliRunner()
            runner.invoke(cleanup_command, ["--apply", "--quiet"])
            result2 = runner.invoke(cleanup_command, ["--apply", "--quiet"])
            assert result2.exit_code == 0   # must not raise on second run

            reg_check = db_session.session.get(StudentRegistry, reg_id)
            assert reg_check.claim_in_progress is False

    def test_cleanup_does_not_release_active_claim(self, db_session, app):
        """A non-expired claim must NOT be touched by cleanup."""
        with app.app_context():
            from app.models.registry import StudentRegistry
            from datetime import datetime, timezone, timedelta
            import secrets

            unit  = _make_unit(db_session, "Active Claim Unit")
            reg   = _make_student_reg(db_session, unit.id, "1AC22CS001", "active_claim@test.edu")
            reg.claim_in_progress = True
            reg.claim_token       = secrets.token_hex(16)
            reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=5)
            db_session.session.commit()
            reg_id = reg.id

            from click.testing import CliRunner
            from app.cli import cleanup_command
            runner = CliRunner()
            runner.invoke(cleanup_command, ["--apply", "--quiet"])

            reg_check = db_session.session.get(StudentRegistry, reg_id)
            assert reg_check.claim_in_progress is True, (
                "Active (non-expired) claim must NOT be released by cleanup."
            )


# ═══════════════════════════════════════════════════════════════════════════
# 14. Auth routes
# ═══════════════════════════════════════════════════════════════════════════

class TestAuthRoutes:
    def test_login_page_returns_200(self, client):
        assert client.get("/auth/login").status_code == 200

    def test_register_page_returns_200(self, client):
        assert client.get("/auth/register").status_code == 200

    def test_register_student_page_returns_200(self, client):
        assert client.get("/auth/register/student").status_code == 200

    def test_register_faculty_page_returns_200(self, client):
        assert client.get("/auth/register/faculty").status_code == 200

    def test_verify_otp_without_session_redirects(self, client):
        r = client.get("/auth/verify-otp")
        assert r.status_code in (302, 200)   # either redirect or warning page

    def test_forgot_password_returns_200(self, client):
        assert client.get("/auth/forgot-password").status_code == 200

    def test_reset_password_returns_200(self, client):
        assert client.get("/auth/reset-password/fake-token").status_code == 200

    def test_login_form_has_csrf_token(self, client):
        r = client.get("/auth/login")
        assert b'name="csrf_token"' in r.data

    def test_student_register_form_has_csrf_token(self, client):
        r = client.get("/auth/register/student")
        assert b'name="csrf_token"' in r.data


# ═══════════════════════════════════════════════════════════════════════════
# 15. Milestone 2 regression
# ═══════════════════════════════════════════════════════════════════════════

class TestMilestone2Regression:
    def test_landing_still_returns_200(self, client):
        assert client.get("/").status_code == 200

    def test_colleges_page_returns_200(self, client):
        assert client.get("/colleges").status_code == 200

    def test_admin_dashboard_requires_session(self, client):
        """Admin dashboard must redirect unauthenticated requests — bypass removed."""
        r = client.get("/admin/dashboard",
                       headers={"X-Admin-Token": "test-admin-token-m3"})
        # Token bypass is removed; must redirect to login (302) not grant access (200)
        assert r.status_code in (302, 403)


# ═══════════════════════════════════════════════════════════════════════════
# 16. Integration tests — Fix 1–4
# ═══════════════════════════════════════════════════════════════════════════

class TestAccountStateSessionHandling:
    """
    Fix 1: Flask-Login session handling for all account states.
    Verifies that is_active permits sessions for PENDING_PROFILE,
    PENDING_APPROVAL, REJECTED and blocks SUSPENDED / DEACTIVATED.
    """

    def _user_with_status(self, db_session, email, status, password="testpass123"):
        from app.models.user import User
        from app.services.auth_service import _hash_password
        u = User(email=email, password_hash=_hash_password(password), account_status=status)
        db_session.session.add(u)
        db_session.session.commit()
        return u

    def test_pending_profile_is_active_for_login(self, db_session, app):
        """PENDING_PROFILE users must have is_active=True so Flask-Login keeps their session."""
        from app.models.user import AccountStatus
        with app.app_context():
            u = self._user_with_status(db_session, "pp_session@test.edu", AccountStatus.PENDING_PROFILE)
            assert u.is_active is True

    def test_pending_approval_is_active_for_login(self, db_session, app):
        """PENDING_APPROVAL users must have is_active=True."""
        from app.models.user import AccountStatus
        with app.app_context():
            u = self._user_with_status(db_session, "pa_session@test.edu", AccountStatus.PENDING_APPROVAL)
            assert u.is_active is True

    def test_rejected_is_active_for_status_page(self, db_session, app):
        """REJECTED users must have is_active=True so they can reach the rejected-status page."""
        from app.models.user import AccountStatus
        with app.app_context():
            u = self._user_with_status(db_session, "rej_session@test.edu", AccountStatus.REJECTED)
            assert u.is_active is True

    def test_active_is_active(self, db_session, app):
        from app.models.user import AccountStatus
        with app.app_context():
            u = self._user_with_status(db_session, "active_session@test.edu", AccountStatus.ACTIVE)
            assert u.is_active is True

    def test_suspended_is_not_active(self, db_session, app):
        """SUSPENDED users must have is_active=False — Flask-Login kills their session."""
        from app.models.user import AccountStatus
        with app.app_context():
            u = self._user_with_status(db_session, "susp_session@test.edu", AccountStatus.SUSPENDED)
            assert u.is_active is False

    def test_deactivated_is_not_active(self, db_session, app):
        """DEACTIVATED users must have is_active=False."""
        from app.models.user import AccountStatus
        with app.app_context():
            u = self._user_with_status(db_session, "deact_session@test.edu", AccountStatus.DEACTIVATED)
            assert u.is_active is False

    def test_deactivated_cannot_authenticate(self, db_session, app):
        """DEACTIVATED users must be blocked by authenticate_user."""
        from app.models.user import AccountStatus
        from app.services.auth_service import authenticate_user, AuthError
        with app.app_context():
            self._user_with_status(db_session, "deact_auth@test.edu", AccountStatus.DEACTIVATED)
            with pytest.raises(AuthError):
                authenticate_user("deact_auth@test.edu", "testpass123")

    def test_suspended_cannot_authenticate(self, db_session, app):
        """SUSPENDED users must be blocked by authenticate_user."""
        from app.models.user import AccountStatus
        from app.services.auth_service import authenticate_user, AuthError
        with app.app_context():
            self._user_with_status(db_session, "susp_auth@test.edu", AccountStatus.SUSPENDED)
            with pytest.raises(AuthError):
                authenticate_user("susp_auth@test.edu", "testpass123")

    def test_deletion_pending_cannot_authenticate(self, db_session, app):
        """
        M4 correction: Permanent deletion is deferred to M11. DELETION_PENDING
        users are now blocked from logging in (same as SUSPENDED/DEACTIVATED)
        because they cannot reach this status through the UI.
        """
        from app.models.user import AccountStatus
        from app.services.auth_service import authenticate_user, AuthError
        with app.app_context():
            self._user_with_status(db_session, "delpend_auth@test.edu", AccountStatus.DELETION_PENDING)
            # Must raise AuthError — DELETION_PENDING is now a hard block
            with pytest.raises(AuthError):
                authenticate_user("delpend_auth@test.edu", "testpass123")


class TestInitialPasswordCreation:
    """
    Fix 2: Initial password creation flow.
    After OTP verification, PENDING_PROFILE users must:
    - Have NULL password_hash
    - Be directed to /auth/create-password by _post_login_redirect
    - Be able to set a password via the route
    - Have a hashed (not plaintext) password stored after submission
    """

    def _make_pending_profile_user(self, db_session, email="newuser@test.edu"):
        from app.models.user import User, AccountStatus
        u = User(email=email, password_hash=None, account_status=AccountStatus.PENDING_PROFILE)
        db_session.session.add(u)
        db_session.session.commit()
        return u

    def test_new_user_has_null_password_hash(self, db_session, app):
        """verify_student_otp creates a User with NULL password_hash."""
        with app.app_context():
            from app.models.otp import OTPRecord, OTPPurpose
            from app.services.auth_service import verify_student_otp, _hmac_otp, _generate_otp
            from datetime import datetime, timezone, timedelta
            import secrets

            from tests.test_milestone3 import _make_unit, _make_student_reg
            unit  = _make_unit(db_session, "NullPW Unit")
            reg   = _make_student_reg(db_session, unit.id, "1NP22CS001", "nullpw@test.edu")
            from app.models.rbac import Role
            r = Role.query.filter_by(name="STUDENT").first()
            if not r:
                r = Role(name="STUDENT", description="test")
                db_session.session.add(r)
                db_session.session.flush()

            token = secrets.token_hex(16)
            reg.claim_in_progress = True
            reg.claim_token       = token
            reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=10)
            db_session.session.flush()

            otp_plain = _generate_otp()
            otp_rec = OTPRecord(
                email=reg.registered_email, purpose=OTPPurpose.REGISTRATION,
                otp_hmac=_hmac_otp(otp_plain), registry_uuid=reg.id,
                claim_token=token,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            db_session.session.add(otp_rec)
            db_session.session.commit()

            user = verify_student_otp("nullpw@test.edu", otp_plain)
            assert user.password_hash is None, (
                "New user must have NULL password_hash immediately after OTP verification."
            )

    def test_create_password_route_returns_200_for_pending_profile(self, client, db_session):
        """The create-password page must be reachable with a PENDING_PROFILE session."""
        with client.session_transaction() as sess:
            from app.models.user import User, AccountStatus
            with client.application.app_context():
                u = User(email="cp_route@test.edu", password_hash=None,
                         account_status=AccountStatus.PENDING_PROFILE)
                from app.extensions import db
                db.session.add(u)
                db.session.commit()
                sess["_user_id"] = u.id
                sess["_fresh"]   = True

        r = client.get("/auth/create-password")
        assert r.status_code == 200
        assert b"password" in r.data.lower()

    def test_create_password_stores_hash_not_plaintext(self, client, db_session):
        """Submitting the create-password form must store a hash, never plaintext."""
        from app.models.user import User, AccountStatus
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="cp_hash@test.edu", password_hash=None,
                     account_status=AccountStatus.PENDING_PROFILE)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        r = client.post("/auth/create-password", data={
            "password":  "strongpassword1",
            "password2": "strongpassword1",
        }, follow_redirects=False)
        # Should redirect to onboarding
        assert r.status_code in (301, 302, 303)

        with client.application.app_context():
            user = _db.session.get(User, uid)
            assert user.password_hash is not None, "password_hash must be set after creation."
            assert user.password_hash != "strongpassword1", "Plaintext must never be stored."

    def test_create_password_minimum_length_enforced(self, client, db_session):
        """Passwords under 10 characters must be rejected."""
        from app.models.user import User, AccountStatus
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="cp_short@test.edu", password_hash=None,
                     account_status=AccountStatus.PENDING_PROFILE)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        r = client.post("/auth/create-password", data={
            "password":  "short",
            "password2": "short",
        }, follow_redirects=False)
        assert r.status_code == 200   # re-renders form with error

        with client.application.app_context():
            user = _db.session.get(User, uid)
            assert user.password_hash is None, "password_hash must remain NULL after short password rejection."

    def test_active_user_redirected_away_from_create_password(self, client, db_session):
        """An ACTIVE user must not be allowed to access create-password."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="cp_active@test.edu", password_hash=_hash_password("activepass123"),
                     account_status=AccountStatus.ACTIVE)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        r = client.get("/auth/create-password", follow_redirects=False)
        assert r.status_code in (301, 302, 303), (
            "ACTIVE user must be redirected away from /auth/create-password."
        )


class TestPendingUserAccessRestriction:
    """
    Fix 1 + 2: Pending users must not access normal application features.
    """

    def _make_user(self, client, email, status, password=None):
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db
        with client.application.app_context():
            u = User(
                email          = email,
                password_hash  = _hash_password(password or "testpass123"),
                account_status = status,
            )
            _db.session.add(u)
            _db.session.commit()
            return u.id

    def test_pending_profile_denied_dashboard(self, client, db_session):
        """PENDING_PROFILE user must be redirected away from dashboard."""
        from app.models.user import AccountStatus
        uid = self._make_user(client, "pp_dash@test.edu", AccountStatus.PENDING_PROFILE)
        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code in (301, 302, 303), (
            "PENDING_PROFILE user must be redirected from /auth/dashboard."
        )
        # Must redirect toward create-password
        assert "create-password" in r.headers.get("Location", "")

    def test_pending_approval_denied_dashboard(self, client, db_session):
        """PENDING_APPROVAL faculty must be redirected away from dashboard."""
        from app.models.user import AccountStatus
        uid = self._make_user(client, "pa_dash@test.edu", AccountStatus.PENDING_APPROVAL)
        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        assert "approval-status" in r.headers.get("Location", "")

    def test_pending_approval_can_reach_approval_status(self, client, db_session):
        """PENDING_APPROVAL user must be able to reach /auth/approval-status."""
        from app.models.user import AccountStatus
        uid = self._make_user(client, "pa_status@test.edu", AccountStatus.PENDING_APPROVAL)
        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True
        r = client.get("/auth/approval-status")
        assert r.status_code == 200

    def test_rejected_can_reach_rejected_status(self, client, db_session):
        """REJECTED user must be able to reach /auth/rejected-status."""
        from app.models.user import AccountStatus
        uid = self._make_user(client, "rej_status@test.edu", AccountStatus.REJECTED)
        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True
        r = client.get("/auth/rejected-status")
        assert r.status_code == 200

    def test_rejected_redirected_from_dashboard(self, client, db_session):
        """REJECTED user must be redirected from the dashboard."""
        from app.models.user import AccountStatus
        uid = self._make_user(client, "rej_dash@test.edu", AccountStatus.REJECTED)
        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        assert "rejected-status" in r.headers.get("Location", "")

    def test_active_user_can_reach_dashboard(self, client, db_session):
        """An ACTIVE user must reach /auth/dashboard without a redirect."""
        from app.models.user import AccountStatus
        uid = self._make_user(client, "active_dash@test.edu", AccountStatus.ACTIVE)
        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True
        r = client.get("/auth/dashboard")
        assert r.status_code == 200

    def test_approval_status_redirects_active_user(self, client, db_session):
        """An ACTIVE user accessing /auth/approval-status must be redirected."""
        from app.models.user import AccountStatus
        uid = self._make_user(client, "active_appr@test.edu", AccountStatus.ACTIVE)
        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True
        r = client.get("/auth/approval-status", follow_redirects=False)
        assert r.status_code in (301, 302, 303), (
            "ACTIVE user must be redirected away from /auth/approval-status."
        )

    def test_unauthenticated_denied_dashboard(self, client):
        """Unauthenticated request to dashboard must redirect to login."""
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        assert "login" in r.headers.get("Location", "").lower()


class TestAdditionalCampusRoute:
    """
    Fix 3: Additional-campus route is accessible to logged-in ACTIVE users.
    """

    def test_additional_campus_page_accessible_to_active(self, client, db_session):
        """ACTIVE user must be able to GET /auth/register/faculty/additional."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db
        with client.application.app_context():
            u = User(email="add_camp@test.edu",
                     password_hash=_hash_password("testpass123"),
                     account_status=AccountStatus.ACTIVE)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        r = client.get("/auth/register/faculty/additional")
        assert r.status_code == 200

    def test_additional_campus_denied_to_pending(self, client, db_session):
        """PENDING_PROFILE user must not access the additional-campus route."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db
        with client.application.app_context():
            u = User(email="add_pend@test.edu", password_hash=None,
                     account_status=AccountStatus.PENDING_PROFILE)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        r = client.get("/auth/register/faculty/additional", follow_redirects=False)
        assert r.status_code in (301, 302, 303), (
            "PENDING_PROFILE user must be redirected from additional-campus registration."
        )

    def test_additional_campus_denied_to_unauthenticated(self, client):
        """Unauthenticated request must be redirected to login."""
        r = client.get("/auth/register/faculty/additional", follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        assert "login" in r.headers.get("Location", "").lower()

    def test_additional_campus_form_has_csrf_token(self, client, db_session):
        """The additional-campus form must include a csrf_token hidden input."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db
        with client.application.app_context():
            u = User(email="add_csrf@test.edu",
                     password_hash=_hash_password("testpass123"),
                     account_status=AccountStatus.ACTIVE)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id
        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True
        r = client.get("/auth/register/faculty/additional")
        assert r.status_code == 200
        assert b'name="csrf_token"' in r.data


class TestRegistrationWithMissingRole:
    """
    Fix 4: Registration fails safely if the STUDENT role is not seeded.
    The user account must still be created (OTP verified), but no
    role_appointment is silently dropped — absence of the role is handled
    gracefully without an unhandled exception.
    """

    def test_student_registration_without_student_role_does_not_crash(
        self, db_session, app
    ):
        """
        If the STUDENT role does not exist in the database, verify_student_otp
        must still create the User (OTP verification succeeds) without raising
        an unhandled exception.  The role_appointment is simply not created.
        """
        with app.app_context():
            from app.models.otp import OTPRecord, OTPPurpose
            from app.models.rbac import RoleAppointment
            from app.services.auth_service import verify_student_otp, _hmac_otp, _generate_otp
            from datetime import datetime, timezone, timedelta
            import secrets

            from tests.test_milestone3 import _make_unit, _make_student_reg
            unit  = _make_unit(db_session, "No Role Unit")
            reg   = _make_student_reg(db_session, unit.id, "1NR22CS001", "norole@test.edu")
            # Deliberately do NOT seed a STUDENT role

            token = secrets.token_hex(16)
            reg.claim_in_progress = True
            reg.claim_token       = token
            reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=10)
            db_session.session.flush()

            otp_plain = _generate_otp()
            otp_rec   = OTPRecord(
                email=reg.registered_email, purpose=OTPPurpose.REGISTRATION,
                otp_hmac=_hmac_otp(otp_plain), registry_uuid=reg.id,
                claim_token=token,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            db_session.session.add(otp_rec)
            db_session.session.commit()

            # Must not raise — absence of STUDENT role is handled gracefully
            user = verify_student_otp("norole@test.edu", otp_plain)
            assert user is not None

            # No role_appointment should be created when role doesn't exist
            appts = RoleAppointment.query.filter_by(user_id=user.id).all()
            assert len(appts) == 0


class TestLoginRouteIntegration:
    """
    End-to-end login route tests exercising Flask sessions.
    """

    def test_login_post_with_active_user_redirects_to_dashboard(self, client, db_session):
        """A correct login for an ACTIVE user must redirect to /auth/dashboard."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="login_active@test.edu",
                     password_hash=_hash_password("strongpassword1"),
                     account_status=AccountStatus.ACTIVE)
            _db.session.add(u)
            _db.session.commit()

        r = client.post("/auth/login", data={
            "email":    "login_active@test.edu",
            "password": "strongpassword1",
        }, follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        assert "dashboard" in r.headers.get("Location", "").lower()

    def test_login_post_with_pending_profile_redirects_to_create_password(
        self, client, db_session
    ):
        """A correct login for PENDING_PROFILE must redirect to /auth/create-password."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="login_pp@test.edu",
                     password_hash=_hash_password("strongpassword1"),
                     account_status=AccountStatus.PENDING_PROFILE)
            _db.session.add(u)
            _db.session.commit()

        r = client.post("/auth/login", data={
            "email":    "login_pp@test.edu",
            "password": "strongpassword1",
        }, follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        assert "create-password" in r.headers.get("Location", "")

    def test_login_post_with_pending_approval_redirects_to_approval_status(
        self, client, db_session
    ):
        """A correct login for PENDING_APPROVAL must redirect to /auth/approval-status."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="login_pa@test.edu",
                     password_hash=_hash_password("strongpassword1"),
                     account_status=AccountStatus.PENDING_APPROVAL)
            _db.session.add(u)
            _db.session.commit()

        r = client.post("/auth/login", data={
            "email":    "login_pa@test.edu",
            "password": "strongpassword1",
        }, follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        assert "approval-status" in r.headers.get("Location", "")

    def test_login_post_with_rejected_redirects_to_rejected_status(
        self, client, db_session
    ):
        """A correct login for REJECTED must redirect to /auth/rejected-status."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="login_rej@test.edu",
                     password_hash=_hash_password("strongpassword1"),
                     account_status=AccountStatus.REJECTED)
            _db.session.add(u)
            _db.session.commit()

        r = client.post("/auth/login", data={
            "email":    "login_rej@test.edu",
            "password": "strongpassword1",
        }, follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        assert "rejected-status" in r.headers.get("Location", "")

    def test_login_post_with_suspended_returns_error(self, client, db_session):
        """A SUSPENDED user attempting login must be shown an error, not redirected in."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="login_susp@test.edu",
                     password_hash=_hash_password("strongpassword1"),
                     account_status=AccountStatus.SUSPENDED)
            _db.session.add(u)
            _db.session.commit()

        r = client.post("/auth/login", data={
            "email":    "login_susp@test.edu",
            "password": "strongpassword1",
        }, follow_redirects=False)
        # Must stay on login page (200) or show error — must NOT redirect to dashboard
        assert r.status_code == 200 or (
            r.status_code in (301, 302, 303)
            and "dashboard" not in r.headers.get("Location", "").lower()
        )

    def test_create_password_page_has_csrf_token(self, client, db_session):
        """The create-password form must include a csrf_token input."""
        from app.models.user import User, AccountStatus
        from app.extensions import db as _db
        with client.application.app_context():
            u = User(email="cp_csrf@test.edu", password_hash=None,
                     account_status=AccountStatus.PENDING_PROFILE)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id
        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True
        r = client.get("/auth/create-password")
        assert r.status_code == 200
        assert b'name="csrf_token"' in r.data


# ═══════════════════════════════════════════════════════════════════════════
# 17. Faculty initial password creation — complete flow tests
# ═══════════════════════════════════════════════════════════════════════════

class TestFacultyPasswordCreationFlow:
    """
    Verifies the complete faculty path:
      OTP verification → PENDING_APPROVAL session → create-password →
      logout → login with password → approval-status page.

    Also verifies:
      - Faculty account status remains PENDING_APPROVAL throughout.
      - No FACULTY role_appointment is granted.
      - Pending faculty cannot access normal application features.
      - Users with an existing password cannot use this route.
    """

    def _setup_pending_approval_user(self, db_session, client, email):
        """Create a PENDING_APPROVAL user with NULL password_hash via OTP verification."""
        from app.models.otp import OTPRecord, OTPPurpose
        from app.services.auth_service import _hmac_otp, _generate_otp
        from app.models.rbac import Role
        from datetime import datetime, timezone, timedelta
        from app.extensions import db as _db
        import secrets

        from tests.test_milestone3 import _make_unit, _make_faculty_reg

        with client.application.app_context():
            unit = _make_unit(db_session, f"Faculty PW Unit {email[:8]}")
            emp_id = f"FAC-PW-{email[:6].upper()}"
            reg   = _make_faculty_reg(db_session, unit.id, emp_id, email)

            token = secrets.token_hex(16)
            reg.claim_in_progress = True
            reg.claim_token       = token
            reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=10)
            db_session.session.flush()

            otp_plain = _generate_otp()
            otp_rec   = OTPRecord(
                email         = email,
                purpose       = OTPPurpose.FACULTY_REGISTRATION,
                otp_hmac      = _hmac_otp(otp_plain),
                registry_uuid = reg.id,
                claim_token   = token,
                expires_at    = datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            db_session.session.add(otp_rec)
            db_session.session.commit()

            # Verify OTP to create the PENDING_APPROVAL user
            from app.services.auth_service import verify_faculty_otp
            user = verify_faculty_otp(email, otp_plain)
            return user.id, otp_plain

    def test_faculty_user_has_null_password_after_otp(self, db_session, app):
        """verify_faculty_otp must create a User with NULL password_hash."""
        with app.app_context():
            from app.models.otp import OTPRecord, OTPPurpose
            from app.services.auth_service import _hmac_otp, _generate_otp, verify_faculty_otp
            from datetime import datetime, timezone, timedelta
            from tests.test_milestone3 import _make_unit, _make_faculty_reg
            import secrets

            unit  = _make_unit(db_session, "Faculty NULL PW Unit")
            reg   = _make_faculty_reg(db_session, unit.id, "FAC-NULL-001", "faculty_null_pw@test.edu")
            token = secrets.token_hex(16)
            reg.claim_in_progress = True
            reg.claim_token       = token
            reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(minutes=10)
            db_session.session.flush()

            otp_plain = _generate_otp()
            db_session.session.add(OTPRecord(
                email=reg.registered_email, purpose=OTPPurpose.FACULTY_REGISTRATION,
                otp_hmac=_hmac_otp(otp_plain), registry_uuid=reg.id,
                claim_token=token,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            ))
            db_session.session.commit()

            user = verify_faculty_otp("faculty_null_pw@test.edu", otp_plain)
            assert user.password_hash is None, (
                "Faculty account must have NULL password_hash immediately after OTP verification."
            )

    def test_faculty_with_no_password_directed_to_create_password(self, client, db_session):
        """
        A PENDING_APPROVAL faculty with no password must be directed to
        /auth/create-password when they access any protected page.
        """
        from app.models.user import User, AccountStatus
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="faculty_no_pw_redirect@test.edu", password_hash=None,
                     account_status=AccountStatus.PENDING_APPROVAL)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        r = client.get("/auth/approval-status", follow_redirects=False)
        # Should be redirected to create-password because no password exists
        assert r.status_code in (301, 302, 303)
        assert "create-password" in r.headers.get("Location", ""), (
            "PENDING_APPROVAL faculty with no password must be redirected to "
            "/auth/create-password, not /auth/approval-status."
        )

    def test_create_password_accessible_to_pending_approval(self, client, db_session):
        """GET /auth/create-password must return 200 for PENDING_APPROVAL + NULL password."""
        from app.models.user import User, AccountStatus
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="faculty_cp_get@test.edu", password_hash=None,
                     account_status=AccountStatus.PENDING_APPROVAL)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        r = client.get("/auth/create-password")
        assert r.status_code == 200
        assert b"password" in r.data.lower()

    def test_faculty_create_password_stores_hash(self, client, db_session):
        """Submitting create-password for faculty must store a hashed password."""
        from app.models.user import User, AccountStatus
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="faculty_cp_post@test.edu", password_hash=None,
                     account_status=AccountStatus.PENDING_APPROVAL)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        r = client.post("/auth/create-password", data={
            "password":  "facultypassword1",
            "password2": "facultypassword1",
        }, follow_redirects=False)

        # Must redirect to approval-status (not onboarding)
        assert r.status_code in (301, 302, 303)
        assert "approval-status" in r.headers.get("Location", ""), (
            "Faculty must be redirected to /auth/approval-status after password creation, "
            "not /auth/onboarding."
        )

        with client.application.app_context():
            user = _db.session.get(User, uid)
            assert user.password_hash is not None, "Password hash must be set."
            assert user.password_hash != "facultypassword1", "Plaintext must never be stored."

    def test_faculty_account_remains_pending_approval_after_password_set(
        self, client, db_session
    ):
        """Setting a password must NOT change account_status from PENDING_APPROVAL."""
        from app.models.user import User, AccountStatus
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="faculty_status_unchanged@test.edu", password_hash=None,
                     account_status=AccountStatus.PENDING_APPROVAL)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        client.post("/auth/create-password", data={
            "password":  "facultypassword1",
            "password2": "facultypassword1",
        })

        with client.application.app_context():
            user = _db.session.get(User, uid)
            assert user.account_status == AccountStatus.PENDING_APPROVAL, (
                "Setting a password must NOT change account_status. "
                "Faculty remains PENDING_APPROVAL until Principal approves."
            )

    def test_faculty_no_role_appointment_after_password_set(self, client, db_session):
        """Setting a password must NOT grant a FACULTY role_appointment."""
        from app.models.user import User, AccountStatus
        from app.models.rbac import RoleAppointment
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="faculty_no_role_pw@test.edu", password_hash=None,
                     account_status=AccountStatus.PENDING_APPROVAL)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        client.post("/auth/create-password", data={
            "password":  "facultypassword1",
            "password2": "facultypassword1",
        })

        with client.application.app_context():
            appts = RoleAppointment.query.filter_by(user_id=uid).all()
            assert len(appts) == 0, (
                "Creating a password must NOT create a role_appointment. "
                "Faculty role requires Principal approval."
            )

    def test_faculty_logout_then_login_with_new_password(self, client, db_session):
        """
        After setting a password, a faculty user must be able to:
        1. Log out.
        2. Log back in with the new password.
        3. Be redirected to /auth/approval-status.
        """
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        # Create a PENDING_APPROVAL faculty with a password already set
        # (simulating post-password-creation state)
        with client.application.app_context():
            u = User(
                email          = "faculty_relogin@test.edu",
                password_hash  = _hash_password("facultypassword1"),
                account_status = AccountStatus.PENDING_APPROVAL,
            )
            _db.session.add(u)
            _db.session.commit()

        # Log in
        r = client.post("/auth/login", data={
            "email":    "faculty_relogin@test.edu",
            "password": "facultypassword1",
        }, follow_redirects=False)

        assert r.status_code in (301, 302, 303)
        # Must redirect to approval-status (not create-password — password exists)
        assert "approval-status" in r.headers.get("Location", ""), (
            "PENDING_APPROVAL faculty with a password must be redirected to "
            "/auth/approval-status on login, not /auth/create-password."
        )

    def test_faculty_with_password_redirected_away_from_create_password(
        self, client, db_session
    ):
        """
        A PENDING_APPROVAL faculty who already has a password must NOT
        be able to access /auth/create-password (prevents overwrite abuse).
        """
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(
                email          = "faculty_has_pw@test.edu",
                password_hash  = _hash_password("existingpassword1"),
                account_status = AccountStatus.PENDING_APPROVAL,
            )
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        r = client.get("/auth/create-password", follow_redirects=False)
        assert r.status_code in (301, 302, 303), (
            "Faculty with an existing password must be redirected away from "
            "/auth/create-password."
        )

    def test_pending_faculty_cannot_access_dashboard(self, client, db_session):
        """PENDING_APPROVAL faculty must be blocked from the dashboard."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(
                email          = "faculty_no_dash@test.edu",
                password_hash  = _hash_password("facultypassword1"),
                account_status = AccountStatus.PENDING_APPROVAL,
            )
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code in (301, 302, 303), (
            "PENDING_APPROVAL faculty must be redirected from the dashboard."
        )
        assert "approval-status" in r.headers.get("Location", ""), (
            "PENDING_APPROVAL faculty must be redirected to /auth/approval-status."
        )

    def test_pending_faculty_can_reach_approval_status_with_password(
        self, client, db_session
    ):
        """PENDING_APPROVAL faculty with a password set must reach /auth/approval-status."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(
                email          = "faculty_reach_approval@test.edu",
                password_hash  = _hash_password("facultypassword1"),
                account_status = AccountStatus.PENDING_APPROVAL,
            )
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        r = client.get("/auth/approval-status")
        assert r.status_code == 200

    def test_post_login_redirect_sends_null_pw_faculty_to_create_password(
        self, client, db_session
    ):
        """
        _post_login_redirect must send PENDING_APPROVAL + NULL password to
        /auth/create-password.
        """
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            # Simulate logging in as PENDING_APPROVAL faculty with no password
            # by using a temporary password just for authenticate_user,
            # then verify the redirect destination is correct.
            u = User(
                email          = "faculty_redirect_pw@test.edu",
                password_hash  = _hash_password("temppass123!"),
                account_status = AccountStatus.PENDING_APPROVAL,
            )
            _db.session.add(u)
            _db.session.commit()
            # Now clear the password to simulate the post-OTP state
            u.password_hash = None
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        # Accessing any protected page should redirect to create-password
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        assert "create-password" in r.headers.get("Location", ""), (
            "PENDING_APPROVAL faculty with NULL password must be redirected "
            "to /auth/create-password from any protected route."
        )


# ═══════════════════════════════════════════════════════════════════════════
# 18. Open redirect fix — safe redirect validation
# ═══════════════════════════════════════════════════════════════════════════

class TestSafeRedirectValidation:
    """
    Fix 1: Validate the 'next' parameter in the login route to prevent
    open-redirect attacks.
    """

    def test_safe_local_path_accepted(self, app):
        """A simple local path must be accepted by _is_safe_redirect_url."""
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/auth/dashboard") is True

    def test_nested_local_path_accepted(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/admin/institutions") is True

    def test_path_with_query_string_accepted(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/auth/dashboard?ref=test") is True

    def test_none_rejected(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url(None) is False

    def test_empty_string_rejected(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("") is False

    def test_external_http_url_rejected(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("http://evil.com/steal") is False

    def test_external_https_url_rejected(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("https://evil.com/steal") is False

    def test_protocol_relative_url_rejected(self, app):
        """'//evil.com/steal' must be rejected — browsers treat it as https://evil.com/steal."""
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("//evil.com/steal") is False

    def test_javascript_uri_rejected(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("javascript:alert(1)") is False

    def test_data_uri_rejected(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("data:text/html,<script>alert(1)</script>") is False

    def test_relative_path_without_slash_rejected(self, app):
        """A path not starting with '/' must be rejected."""
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("auth/dashboard") is False

    def test_login_with_safe_next_redirects_correctly(self, client, db_session):
        """A valid local next= parameter must be followed after login."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="next_safe@test.edu",
                     password_hash=_hash_password("testpassword1"),
                     account_status=AccountStatus.ACTIVE)
            _db.session.add(u)
            _db.session.commit()

        r = client.post("/auth/login", data={
            "email":    "next_safe@test.edu",
            "password": "testpassword1",
            "next":     "/auth/dashboard",
        }, follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        assert "/auth/dashboard" in r.headers.get("Location", "")

    def test_login_with_external_next_ignores_it(self, client, db_session):
        """An external next= must be ignored — user goes to _post_login_redirect() instead."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="next_bad@test.edu",
                     password_hash=_hash_password("testpassword1"),
                     account_status=AccountStatus.ACTIVE)
            _db.session.add(u)
            _db.session.commit()

        r = client.post("/auth/login", data={
            "email":    "next_bad@test.edu",
            "password": "testpassword1",
            "next":     "https://evil.com/steal",
        }, follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        location = r.headers.get("Location", "")
        assert "evil.com" not in location, (
            "External next= URL must never be followed. "
            f"Got Location: {location}"
        )

    def test_login_with_protocol_relative_next_ignores_it(self, client, db_session):
        """A protocol-relative next= must be ignored."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="next_proto@test.edu",
                     password_hash=_hash_password("testpassword1"),
                     account_status=AccountStatus.ACTIVE)
            _db.session.add(u)
            _db.session.commit()

        r = client.post("/auth/login", data={
            "email":    "next_proto@test.edu",
            "password": "testpassword1",
            "next":     "//evil.com/steal",
        }, follow_redirects=False)
        location = r.headers.get("Location", "")
        assert "evil.com" not in location

    def test_login_with_javascript_next_ignores_it(self, client, db_session):
        """A javascript: next= must be ignored."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="next_js@test.edu",
                     password_hash=_hash_password("testpassword1"),
                     account_status=AccountStatus.ACTIVE)
            _db.session.add(u)
            _db.session.commit()

        r = client.post("/auth/login", data={
            "email":    "next_js@test.edu",
            "password": "testpassword1",
            "next":     "javascript:alert(1)",
        }, follow_redirects=False)
        location = r.headers.get("Location", "")
        assert "javascript" not in location.lower()


# ═══════════════════════════════════════════════════════════════════════════
# 19. POST-only logout
# ═══════════════════════════════════════════════════════════════════════════

class TestBackslashRedirectRejection:
    """
    Backslash-based open-redirect bypass attempts must be rejected.

    Browsers normalise '\\' to '/', so '/\\evil.com' becomes '//evil.com',
    which is a protocol-relative URL pointing off-host.
    """

    def test_single_backslash_after_slash_rejected(self, app):
        """/\\evil.com must be rejected."""
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/\\evil.com") is False

    def test_double_backslash_after_slash_rejected(self, app):
        """/\\\\evil.com must be rejected."""
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/\\\\evil.com") is False

    def test_backslash_in_path_rejected(self, app):
        """/auth\\dashboard must be rejected even mid-path."""
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/auth\\dashboard") is False

    def test_backslash_only_rejected(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("\\") is False

    def test_control_character_in_url_rejected(self, app):
        """URLs containing ASCII control characters must be rejected."""
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/auth\x00dashboard") is False

    def test_newline_in_url_rejected(self, app):
        """Newline injection (header splitting) must be rejected."""
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/auth\ndashboard") is False

    def test_carriage_return_in_url_rejected(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/auth\rdashboard") is False

    def test_tab_in_url_rejected(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/auth\tdashboard") is False

    def test_del_control_char_rejected(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/auth\x7fdashboard") is False

    def test_ordinary_local_path_still_accepted(self, app):
        """Backslash fix must not break ordinary local paths."""
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/auth/dashboard") is True

    def test_local_path_with_query_string_still_accepted(self, app):
        with app.app_context():
            from app.blueprints.auth.routes import _is_safe_redirect_url
            assert _is_safe_redirect_url("/auth/dashboard?ref=home") is True

    def test_login_with_backslash_next_ignored(self, client, db_session):
        """Login with a backslash-based next= must NOT follow the malicious URL."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="bs_next@test.edu",
                     password_hash=_hash_password("testpassword1"),
                     account_status=AccountStatus.ACTIVE)
            _db.session.add(u)
            _db.session.commit()

        r = client.post("/auth/login", data={
            "email":    "bs_next@test.edu",
            "password": "testpassword1",
            "next":     "/\\evil.com",
        }, follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        location = r.headers.get("Location", "")
        assert "evil.com" not in location, (
            "Backslash-based redirect must never be followed. "
            f"Got Location: {location}"
        )

    def test_login_with_double_backslash_next_ignored(self, client, db_session):
        """Login with /\\\\evil.com must NOT follow the malicious URL."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email="bs2_next@test.edu",
                     password_hash=_hash_password("testpassword1"),
                     account_status=AccountStatus.ACTIVE)
            _db.session.add(u)
            _db.session.commit()

        r = client.post("/auth/login", data={
            "email":    "bs2_next@test.edu",
            "password": "testpassword1",
            "next":     "/\\\\evil.com",
        }, follow_redirects=False)
        location = r.headers.get("Location", "")
        assert "evil.com" not in location


class TestPostOnlyLogout:
    """
    Fix 2: Logout must be POST-only to prevent logout CSRF.
    """

    def _make_active_user_session(self, client, db_session, email):
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        with client.application.app_context():
            u = User(email=email,
                     password_hash=_hash_password("testpassword1"),
                     account_status=AccountStatus.ACTIVE)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        return uid

    def test_logout_get_returns_405(self, client, db_session):
        """GET /auth/logout must be rejected with 405 Method Not Allowed."""
        self._make_active_user_session(client, db_session, "logout_get@test.edu")
        r = client.get("/auth/logout")
        assert r.status_code == 405, (
            f"GET /auth/logout must return 405, got {r.status_code}. "
            "Logout must be POST-only to prevent logout CSRF via image tags."
        )

    def test_logout_post_with_csrf_redirects(self, client, db_session):
        """POST /auth/logout (with WTF_CSRF_ENABLED=False in testing) must redirect."""
        self._make_active_user_session(client, db_session, "logout_post@test.edu")
        r = client.post("/auth/logout", follow_redirects=False)
        # Must redirect (to landing page)
        assert r.status_code in (301, 302, 303)

    def test_logout_clears_session(self, client, db_session):
        """After POST /auth/logout, the user must no longer be authenticated."""
        self._make_active_user_session(client, db_session, "logout_session@test.edu")
        client.post("/auth/logout")
        # Subsequent protected request must redirect to login
        r = client.get("/auth/dashboard", follow_redirects=False)
        assert r.status_code in (301, 302, 303)
        assert "login" in r.headers.get("Location", "").lower()

    def test_logout_templates_use_post_forms(self, client, db_session):
        """All status pages must contain a POST form for logout, not a GET link."""
        from app.models.user import User, AccountStatus
        from app.services.auth_service import _hash_password
        from app.extensions import db as _db

        # Check approval-status page
        with client.application.app_context():
            u = User(email="logout_form_check@test.edu",
                     password_hash=_hash_password("testpassword1"),
                     account_status=AccountStatus.PENDING_APPROVAL)
            _db.session.add(u)
            _db.session.commit()
            uid = u.id

        with client.session_transaction() as sess:
            sess["_user_id"] = uid
            sess["_fresh"]   = True

        r = client.get("/auth/approval-status")
        assert r.status_code == 200
        body = r.data.decode()
        # Must have a form with method="post" pointing to the logout route
        assert 'method="post"' in body.lower() or 'method=post' in body.lower(), (
            "approval_status.html must use a POST form for logout."
        )
        # Must NOT have a simple <a href> pointing to logout
        assert '<a href' not in body.lower() or 'logout' not in body[
            body.lower().find('<a href'):body.lower().find('<a href') + 100
        ] if '<a href' in body.lower() else True, (
            "Logout must be a form button, not an anchor tag."
        )

    def test_unauthenticated_logout_get_returns_405(self, client):
        """Even unauthenticated GET to /auth/logout must be 405, not a redirect."""
        r = client.get("/auth/logout")
        assert r.status_code == 405


# ═══════════════════════════════════════════════════════════════════════════
# 20. Password reset eligibility
# ═══════════════════════════════════════════════════════════════════════════

class TestPasswordResetEligibility:
    """
    Fix 3: create_password_reset_token() must permit PENDING_APPROVAL and
    REJECTED accounts in addition to ACTIVE and PENDING_PROFILE.
    SUSPENDED, DEACTIVATED and DELETION_PENDING must remain blocked.
    """

    def _user(self, db_session, email, status, app):
        from app.models.user import User
        from app.services.auth_service import _hash_password
        with app.app_context():
            u = User(email=email,
                     password_hash=_hash_password("testpassword1"),
                     account_status=status)
            db_session.session.add(u)
            db_session.session.commit()
        return email

    def test_active_user_can_reset(self, db_session, app):
        from app.models.user import AccountStatus
        from app.services.auth_service import create_password_reset_token
        with app.app_context():
            self._user(db_session, "reset_active@test.edu", AccountStatus.ACTIVE, app)
            token = create_password_reset_token("reset_active@test.edu")
            assert token is not None

    def test_pending_profile_can_reset(self, db_session, app):
        from app.models.user import AccountStatus
        from app.services.auth_service import create_password_reset_token
        with app.app_context():
            self._user(db_session, "reset_pp@test.edu", AccountStatus.PENDING_PROFILE, app)
            token = create_password_reset_token("reset_pp@test.edu")
            assert token is not None, (
                "PENDING_PROFILE users must be eligible for password reset."
            )

    def test_pending_approval_can_reset(self, db_session, app):
        """Faculty awaiting approval must be able to reset their password."""
        from app.models.user import AccountStatus
        from app.services.auth_service import create_password_reset_token
        with app.app_context():
            self._user(db_session, "reset_pa@test.edu", AccountStatus.PENDING_APPROVAL, app)
            token = create_password_reset_token("reset_pa@test.edu")
            assert token is not None, (
                "PENDING_APPROVAL users must be eligible for password reset so they "
                "can regain access to their approval-status page."
            )

    def test_rejected_user_can_reset(self, db_session, app):
        """REJECTED users must be able to reset to regain access to rejected-status page."""
        from app.models.user import AccountStatus
        from app.services.auth_service import create_password_reset_token
        with app.app_context():
            self._user(db_session, "reset_rej@test.edu", AccountStatus.REJECTED, app)
            token = create_password_reset_token("reset_rej@test.edu")
            assert token is not None, (
                "REJECTED users must be eligible for password reset so they can "
                "reach the rejected-status page after a session expires."
            )

    def test_suspended_cannot_reset(self, db_session, app):
        """SUSPENDED users must be blocked from password reset."""
        from app.models.user import AccountStatus
        from app.services.auth_service import create_password_reset_token
        with app.app_context():
            self._user(db_session, "reset_susp@test.edu", AccountStatus.SUSPENDED, app)
            token = create_password_reset_token("reset_susp@test.edu")
            assert token is None, (
                "SUSPENDED users must not be eligible for password reset."
            )

    def test_deactivated_cannot_reset(self, db_session, app):
        """DEACTIVATED users must be blocked from password reset."""
        from app.models.user import AccountStatus
        from app.services.auth_service import create_password_reset_token
        with app.app_context():
            self._user(db_session, "reset_deact@test.edu", AccountStatus.DEACTIVATED, app)
            token = create_password_reset_token("reset_deact@test.edu")
            assert token is None, (
                "DEACTIVATED users must not be eligible for password reset."
            )

    def test_deletion_pending_cannot_reset(self, db_session, app):
        """DELETION_PENDING users must be blocked from password reset."""
        from app.models.user import AccountStatus
        from app.services.auth_service import create_password_reset_token
        with app.app_context():
            self._user(db_session, "reset_delpend@test.edu", AccountStatus.DELETION_PENDING, app)
            token = create_password_reset_token("reset_delpend@test.edu")
            assert token is None, (
                "DELETION_PENDING users must not be eligible for password reset."
            )

    def test_nonexistent_email_returns_none(self, db_session, app):
        """Non-existent email must return None without revealing whether it exists."""
        from app.services.auth_service import create_password_reset_token
        with app.app_context():
            token = create_password_reset_token("does_not_exist@test.edu")
            assert token is None

    def test_generic_response_on_unknown_email(self, client):
        """
        The forgot-password route must always show the same 'check your email'
        message regardless of whether the email exists (prevents enumeration).
        """
        r1 = client.post("/auth/forgot-password",
                         data={"email": "real_user_unknown@test.edu"},
                         follow_redirects=False)
        r2 = client.post("/auth/forgot-password",
                         data={"email": "definitely_fake_xyz@test.edu"},
                         follow_redirects=False)
        # Both must return the same status (200 with "sent=True" page)
        assert r1.status_code == r2.status_code
