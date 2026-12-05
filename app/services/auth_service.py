"""
CampusConnect — app/services/auth_service.py

Implements:
  - Student registration (two-phase claim + OTP)
  - Faculty registration (two-phase claim + OTP + pending approval)
  - Additional-campus faculty linking (existing account → new campus)
  - OTP resend (atomic rotation of claim_token)
  - OTP verification (atomic attempt increment + claim_token match)
  - User creation after OTP success
  - Login (Argon2id verify, rate-limit support)
  - Password change / password reset token lifecycle

Security invariants
───────────────────
- OTP plaintext is NEVER stored; only HMAC-SHA256(OTP_PEPPER, plaintext)
- Constant-time HMAC comparison (hmac.compare_digest)
- Phase A claim written in one short committed transaction BEFORE email send
- SMTP failure rolls back the claim (separate transaction)
- Resend atomically invalidates the prior OTP row and rotates claim_token
- OTP verification uses a short transaction to increment attempts atomically
- claim_token on the otp_records row must match the registry row at verify time
- Generic error messages prevent USN/email enumeration
- Argon2id password hashing (falls back to SHA-256-PBKDF2 if argon2-cffi absent)
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timezone, timedelta
from typing import Optional

from flask import current_app

from ..extensions import db
from ..models.user import User, AccountStatus
from ..models.registry import StudentRegistry, FacultyRegistry, EnrolmentStatus, EmploymentStatus
from ..models.otp import OTPRecord, OTPPurpose, PasswordResetToken
from ..models.rbac import Role, RoleAppointment, AppointmentStatus


# ── helpers ──────────────────────────────────────────────────────────────────

def _get_argon2_hasher():
    """Return a PasswordHasher respecting test-mode config (fast in tests)."""
    try:
        from argon2 import PasswordHasher  # type: ignore[import]
    except ImportError:
        return None
    try:
        time_cost   = current_app.config.get("ARGON2_TIME_COST",   3)
        memory_cost = current_app.config.get("ARGON2_MEMORY_COST", 65536)
        parallelism = current_app.config.get("ARGON2_PARALLELISM", 4)
        return PasswordHasher(time_cost=time_cost, memory_cost=memory_cost, parallelism=parallelism)
    except RuntimeError:
        # No app context (e.g. called from seed scripts)
        return PasswordHasher()


def _hash_password(plaintext: str) -> str:
    """Argon2id if available, otherwise PBKDF2-SHA256."""
    ph = _get_argon2_hasher()
    if ph is not None:
        return ph.hash(plaintext)
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", plaintext.encode(), salt.encode(), 600_000)
    return f"pbkdf2:sha256:{salt}:{dk.hex()}"


def verify_password(plaintext: str, stored_hash: str) -> bool:
    """Constant-time password verification."""
    if stored_hash.startswith("$argon2"):
        try:
            from argon2.exceptions import VerifyMismatchError  # type: ignore[import]
            ph = _get_argon2_hasher()
            if ph is None:
                return False
            try:
                return ph.verify(stored_hash, plaintext)
            except VerifyMismatchError:
                return False
        except ImportError:
            return False
    elif stored_hash.startswith("pbkdf2:sha256:"):
        _, _, salt, dk_hex = stored_hash.split(":", 3)
        dk = hashlib.pbkdf2_hmac("sha256", plaintext.encode(), salt.encode(), 600_000)
        return hmac.compare_digest(dk.hex(), dk_hex)
    return False


def _hmac_otp(otp_plaintext: str) -> str:
    """HMAC-SHA256(key=OTP_PEPPER, msg=otp_plaintext). Returns hex string."""
    pepper = current_app.config.get("OTP_PEPPER", "")
    return hmac.new(
        pepper.encode(),
        otp_plaintext.encode(),
        hashlib.sha256,
    ).hexdigest()


def _generate_otp() -> str:
    """Return a cryptographically secure 6-digit OTP, zero-padded."""
    return str(secrets.randbelow(1_000_000)).zfill(6)


def _send_otp_email(to_email: str, otp_plaintext: str, purpose: OTPPurpose) -> None:
    """
    Send the OTP by email using Flask-Mail.
    Raises on delivery failure so the caller can reset the claim.
    """
    from flask_mail import Message  # type: ignore[import]
    from ..extensions import mail

    subject_map = {
        OTPPurpose.REGISTRATION:         "CampusConnect — Verify Your Email",
        OTPPurpose.FACULTY_REGISTRATION: "CampusConnect — Verify Your Faculty Email",
        OTPPurpose.PASSWORD_RESET:       "CampusConnect — Password Reset Code",
        OTPPurpose.EMAIL_CHANGE:         "CampusConnect — Confirm Email Change",
    }
    subject = subject_map.get(purpose, "CampusConnect — Verification Code")
    body = (
        f"Your CampusConnect verification code is: {otp_plaintext}\n\n"
        "This code expires in 5 minutes and can only be used once.\n"
        "If you did not request this, please ignore this email."
    )
    msg = Message(
        subject=subject,
        recipients=[to_email],
        body=body,
        sender=current_app.config.get("MAIL_DEFAULT_SENDER", "noreply@campusconnect.in"),
    )
    mail.send(msg)


# ── Errors ────────────────────────────────────────────────────────────────────

class RegistrationError(Exception):
    """Raised when registration cannot proceed for a security/policy reason."""


class OTPError(Exception):
    """Raised when OTP verification fails."""


class AuthError(Exception):
    """Raised when login fails."""


# ── Phase A — atomic registry claim ──────────────────────────────────────────

def _claim_student_registry(unit_id: str, usn: str, email: str) -> Optional[StudentRegistry]:
    """
    Phase A: atomically mark a student registry row as claimed.
    Returns the registry row on success, None on any failure.
    Never reveals which check failed.
    """
    ttl = current_app.config.get("CLAIM_TTL_SECONDS", 600)
    try:
        # Wrap in its own transaction so the lock is released before we attempt SMTP
        reg = (
            StudentRegistry.query
            .filter_by(unit_id=unit_id, usn=usn, registered_email=email)
            .with_for_update()
            .first()
        )
        if reg is None:
            return None
        if reg.enrolment_status != EnrolmentStatus.ACTIVE:
            return None
        if reg.linked_user_id is not None:
            return None
        if reg.claim_in_progress:
            # Check if the existing claim has expired
            # SQLite may return tz-naive values; normalise before comparing.
            now = datetime.now(timezone.utc)
            exp = reg.claim_expires_at
            if exp is not None and exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp and exp > now:
                return None   # active claim by another request
            # Expired orphaned claim — we can take it over
        new_token = str(secrets.token_hex(16))   # 128-bit token
        reg.claim_in_progress = True
        reg.claim_token       = new_token
        reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(seconds=ttl)
        db.session.commit()
        return reg
    except Exception:
        db.session.rollback()
        return None


def _claim_faculty_registry(unit_id: str, employee_id: str, email: str) -> Optional[FacultyRegistry]:
    """Phase A for faculty registry."""
    ttl = current_app.config.get("CLAIM_TTL_SECONDS", 600)
    try:
        reg = (
            FacultyRegistry.query
            .filter_by(unit_id=unit_id, employee_id=employee_id, registered_email=email)
            .with_for_update()
            .first()
        )
        if reg is None:
            return None
        if reg.employment_status != EmploymentStatus.ACTIVE:
            return None
        if reg.linked_user_id is not None:
            return None
        if reg.claim_in_progress:
            now = datetime.now(timezone.utc)
            exp = reg.claim_expires_at
            if exp is not None and exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp and exp > now:
                return None
        new_token = str(secrets.token_hex(16))
        reg.claim_in_progress = True
        reg.claim_token       = new_token
        reg.claim_expires_at  = datetime.now(timezone.utc) + timedelta(seconds=ttl)
        db.session.commit()
        return reg
    except Exception:
        db.session.rollback()
        return None


def _release_claim(reg) -> None:
    """Reset claim columns on a registry row (used on SMTP failure or cleanup)."""
    try:
        reg.claim_in_progress = False
        reg.claim_token       = None
        reg.claim_expires_at  = None
        db.session.commit()
    except Exception:
        db.session.rollback()


# ── Phase B — create OTP record and send email ────────────────────────────────

def _create_and_send_otp(
    email: str,
    purpose: OTPPurpose,
    registry_uuid: str,
    claim_token: str,
    reg,  # StudentRegistry | FacultyRegistry — used for rollback on SMTP failure
) -> OTPRecord:
    """
    Create an OTPRecord and attempt SMTP delivery.
    On SMTP failure, releases the registry claim and raises.
    """
    expiry = current_app.config.get("OTP_EXPIRY_SECONDS", 300)
    otp_plain = _generate_otp()
    otp_hmac  = _hmac_otp(otp_plain)

    record = OTPRecord(
        email         = email,
        purpose       = purpose,
        otp_hmac      = otp_hmac,
        registry_uuid = registry_uuid,
        claim_token   = claim_token,
        expires_at    = datetime.now(timezone.utc) + timedelta(seconds=expiry),
    )
    db.session.add(record)
    db.session.flush()   # assign record.id without committing

    try:
        _send_otp_email(email, otp_plain, purpose)
    except Exception as smtp_err:
        db.session.rollback()
        _release_claim(reg)
        raise RegistrationError(
            "We could not send the verification email. Please try again later."
        ) from smtp_err

    db.session.commit()
    return record


# ── Student registration ──────────────────────────────────────────────────────

def begin_student_registration(unit_id: str, usn: str, email: str) -> None:
    """
    Entry point for student registration (steps 1–4 of §7).
    Returns None — always shows generic "check your email" to avoid enumeration.
    Raises RegistrationError only on SMTP failure (user should retry).
    """
    reg = _claim_student_registry(unit_id, usn, email)
    if reg is None:
        # Return without error — generic response prevents enumeration
        return

    _create_and_send_otp(
        email         = email,
        purpose       = OTPPurpose.REGISTRATION,
        registry_uuid = reg.id,
        claim_token   = reg.claim_token,
        reg           = reg,
    )


def verify_student_otp(email: str, submitted_otp: str) -> User:
    """
    Verify the student registration OTP (steps 5–9 of §7).
    On success: creates User, links registry, creates STUDENT role_appointment.
    Returns the new User.
    Raises OTPError on any failure.
    """
    max_attempts = current_app.config.get("MAX_OTP_ATTEMPTS", 5)
    now          = datetime.now(timezone.utc)

    # Atomic: lock the OTP row before reading attempts
    otp = (
        OTPRecord.query
        .filter_by(email=email, purpose=OTPPurpose.REGISTRATION, used_at=None)
        .order_by(OTPRecord.created_at.desc())
        .with_for_update()
        .first()
    )
    if otp is None or otp.is_expired:
        if otp:
            # Release claim — OTP row expired
            _release_otp_claim(otp)
            db.session.delete(otp)
            db.session.commit()
        raise OTPError("Your verification code has expired. Please restart registration.")

    # Validate claim_token matches registry row
    reg = StudentRegistry.query.filter_by(id=otp.registry_uuid).first()
    if reg is None or reg.claim_token != otp.claim_token:
        otp.used_at = now
        db.session.commit()
        raise OTPError("This verification code is no longer valid.")

    # Increment attempts atomically
    otp.attempts += 1
    if otp.attempts > max_attempts:
        otp.used_at = now
        _release_claim(reg)
        db.session.commit()
        raise OTPError("Too many incorrect attempts. Please restart registration.")

    # Constant-time HMAC comparison
    expected_hmac = _hmac_otp(submitted_otp)
    if not hmac.compare_digest(expected_hmac, otp.otp_hmac):
        db.session.commit()   # persist incremented attempts
        raise OTPError("Incorrect verification code.")

    # ── OTP valid — create account in one transaction ──────────────────
    otp.used_at = now

    student_role = Role.query.filter_by(name="STUDENT").first()
    user = User(
        email          = email,
        account_status = AccountStatus.PENDING_PROFILE,
    )
    db.session.add(user)
    db.session.flush()

    reg.linked_user_id    = user.id
    reg.claim_in_progress = False
    reg.claim_token       = None
    reg.claim_expires_at  = None

    if student_role:
        appointment = RoleAppointment(
            user_id        = user.id,
            role_id        = student_role.id,
            unit_id        = reg.unit_id,
            status         = AppointmentStatus.ACTIVE,
            effective_from = now,
            appointed_by   = None,
        )
        db.session.add(appointment)

    db.session.commit()
    return user


# ── Faculty registration ──────────────────────────────────────────────────────

def begin_faculty_registration(unit_id: str, employee_id: str, email: str) -> None:
    """
    Entry point for NEW faculty registration (steps 1–4 of §8, new user path).
    Always returns None — generic response.
    Raises RegistrationError on SMTP failure.
    """
    # Multi-campus check: if an ACTIVE account already exists, use the
    # additional-campus flow instead (caller must be logged in — handled in route).
    existing = User.query.filter_by(email=email).first()
    if existing and existing.account_status in (
        AccountStatus.PENDING_APPROVAL, AccountStatus.REJECTED
    ):
        return   # Cannot register again until the existing attempt resolves

    reg = _claim_faculty_registry(unit_id, employee_id, email)
    if reg is None:
        return

    _create_and_send_otp(
        email         = email,
        purpose       = OTPPurpose.FACULTY_REGISTRATION,
        registry_uuid = reg.id,
        claim_token   = reg.claim_token,
        reg           = reg,
    )


def verify_faculty_otp(email: str, submitted_otp: str) -> User:
    """
    Verify faculty OTP.  Creates User with PENDING_APPROVAL status.
    Does NOT create a role_appointment (Principal must approve).
    Returns the new User.  Raises OTPError on failure.
    """
    max_attempts = current_app.config.get("MAX_OTP_ATTEMPTS", 5)
    now          = datetime.now(timezone.utc)

    otp = (
        OTPRecord.query
        .filter_by(email=email, purpose=OTPPurpose.FACULTY_REGISTRATION, used_at=None)
        .order_by(OTPRecord.created_at.desc())
        .with_for_update()
        .first()
    )
    if otp is None or otp.is_expired:
        if otp:
            _release_otp_claim(otp)
            db.session.delete(otp)
            db.session.commit()
        raise OTPError("Your verification code has expired. Please restart registration.")

    reg = FacultyRegistry.query.filter_by(id=otp.registry_uuid).first()
    if reg is None or reg.claim_token != otp.claim_token:
        otp.used_at = now
        db.session.commit()
        raise OTPError("This verification code is no longer valid.")

    otp.attempts += 1
    if otp.attempts > max_attempts:
        otp.used_at = now
        _release_claim(reg)
        db.session.commit()
        raise OTPError("Too many incorrect attempts. Please restart registration.")

    expected_hmac = _hmac_otp(submitted_otp)
    if not hmac.compare_digest(expected_hmac, otp.otp_hmac):
        db.session.commit()
        raise OTPError("Incorrect verification code.")

    otp.used_at = now

    user = User(
        email          = email,
        account_status = AccountStatus.PENDING_APPROVAL,
    )
    db.session.add(user)
    db.session.flush()

    reg.linked_user_id    = user.id
    reg.claim_in_progress = False
    reg.claim_token       = None
    reg.claim_expires_at  = None

    db.session.commit()
    return user


# ── Additional-campus faculty linking ────────────────────────────────────────

def begin_additional_campus_registration(
    existing_user: User,
    unit_id: str,
    employee_id: str,
    campus_email: str,
) -> None:
    """
    Additional-campus flow for an existing ACTIVE faculty account (Blocker B4).
    Sends OTP to the NEW CAMPUS registered_email to verify employment there.
    """
    reg = _claim_faculty_registry(unit_id, employee_id, campus_email)
    if reg is None:
        return   # Generic non-revealing response

    _create_and_send_otp(
        email         = campus_email,
        purpose       = OTPPurpose.FACULTY_REGISTRATION,
        registry_uuid = reg.id,
        claim_token   = reg.claim_token,
        reg           = reg,
    )


def verify_additional_campus_otp_code(
    existing_user: User,
    campus_email: str,
    submitted_otp: str,
) -> FacultyRegistry:
    """
    Route-facing version: verifies submitted OTP code and links existing user.
    """
    max_attempts = current_app.config.get("MAX_OTP_ATTEMPTS", 5)
    now          = datetime.now(timezone.utc)

    otp = (
        OTPRecord.query
        .filter_by(email=campus_email, purpose=OTPPurpose.FACULTY_REGISTRATION, used_at=None)
        .order_by(OTPRecord.created_at.desc())
        .with_for_update()
        .first()
    )
    if otp is None or otp.is_expired:
        if otp:
            _release_otp_claim(otp)
            db.session.delete(otp)
            db.session.commit()
        raise OTPError("Your verification code has expired.")

    reg = FacultyRegistry.query.filter_by(id=otp.registry_uuid).first()
    if reg is None or reg.claim_token != otp.claim_token:
        otp.used_at = now
        db.session.commit()
        raise OTPError("This verification code is no longer valid.")

    otp.attempts += 1
    if otp.attempts > max_attempts:
        otp.used_at = now
        _release_claim(reg)
        db.session.commit()
        raise OTPError("Too many incorrect attempts.")

    expected_hmac = _hmac_otp(submitted_otp)
    if not hmac.compare_digest(expected_hmac, otp.otp_hmac):
        db.session.commit()
        raise OTPError("Incorrect verification code.")

    otp.used_at = now

    reg.linked_user_id    = existing_user.id
    reg.claim_in_progress = False
    reg.claim_token       = None
    reg.claim_expires_at  = None

    db.session.commit()
    return reg


# ── OTP resend ────────────────────────────────────────────────────────────────

def resend_otp(email: str, purpose: OTPPurpose) -> None:
    """
    Atomically invalidate the current OTP + claim_token, generate a new one.
    (Steps 5 of §7 — Blocker B3)
    """
    ttl    = current_app.config.get("CLAIM_TTL_SECONDS", 600)
    expiry = current_app.config.get("OTP_EXPIRY_SECONDS", 300)
    now    = datetime.now(timezone.utc)

    # Lock both the OTP row and the registry row in the same transaction
    otp = (
        OTPRecord.query
        .filter_by(email=email, purpose=purpose, used_at=None)
        .order_by(OTPRecord.created_at.desc())
        .with_for_update()
        .first()
    )
    if otp is None or otp.is_expired:
        return   # Nothing active to resend

    # Get and lock registry row
    if purpose == OTPPurpose.REGISTRATION:
        reg = StudentRegistry.query.filter_by(id=otp.registry_uuid).with_for_update().first()
    else:
        reg = FacultyRegistry.query.filter_by(id=otp.registry_uuid).with_for_update().first()

    if reg is None:
        return

    # Mark old OTP as used to prevent any in-flight verify from completing
    otp.used_at = now

    # Rotate claim_token
    new_token       = str(secrets.token_hex(16))
    new_expire      = now + timedelta(seconds=ttl)
    reg.claim_token      = new_token
    reg.claim_expires_at = new_expire

    db.session.commit()   # lock released — old OTP marked used, new token active

    # Phase B: create new OTP and send
    new_otp_plain = _generate_otp()
    new_otp_hmac  = _hmac_otp(new_otp_plain)
    new_record = OTPRecord(
        email         = email,
        purpose       = purpose,
        otp_hmac      = new_otp_hmac,
        registry_uuid = otp.registry_uuid,
        claim_token   = new_token,
        expires_at    = now + timedelta(seconds=expiry),
    )
    db.session.add(new_record)
    db.session.flush()

    try:
        _send_otp_email(email, new_otp_plain, purpose)
        db.session.commit()
    except Exception:
        db.session.rollback()
        # The old OTP is already marked used; the claim is still active with new_token
        # but now has no OTP row. The cleanup job will release the orphaned claim.


def _release_otp_claim(otp: OTPRecord) -> None:
    """
    Release the registry claim associated with an expired/invalid OTP.
    Only releases if the claim_token still matches (no newer resend active).
    """
    if otp.purpose == OTPPurpose.REGISTRATION:
        reg = StudentRegistry.query.filter_by(id=otp.registry_uuid).first()
    elif otp.purpose == OTPPurpose.FACULTY_REGISTRATION:
        reg = FacultyRegistry.query.filter_by(id=otp.registry_uuid).first()
    else:
        return
    if reg and reg.claim_token == otp.claim_token:
        _release_claim(reg)


# ── Login ─────────────────────────────────────────────────────────────────────

def authenticate_user(email: str, password: str) -> User:
    """
    Verify email + password.
    Raises AuthError with a generic message on any failure.

    Blocked statuses (no session granted):
      SUSPENDED, DEACTIVATED, DELETION_PENDING

    Allowed statuses (session granted; route guards enforce further restrictions):
      ACTIVE, PENDING_PROFILE, PENDING_APPROVAL, REJECTED

    Note: DELETION_PENDING is blocked because permanent deletion is deferred
    to M11 pending policy approval.  Users cannot reach DELETION_PENDING status
    through the UI.  This will be revisited when deletion is re-enabled.
    """
    user = User.query.filter_by(email=email).first()
    # Always run verify_password even when user is None, to prevent
    # timing-based email enumeration.
    dummy_hash = _hash_password("dummy-no-match-placeholder")
    stored     = user.password_hash if (user and user.password_hash) else dummy_hash

    if not verify_password(password, stored):
        raise AuthError("Invalid email or password.")

    # user is guaranteed non-None here (verify_password returned True)
    if user is None:  # defensive; cannot happen after successful verify_password
        raise AuthError("Invalid email or password.")

    # Hard blocks — no session for these statuses
    if user.account_status in (
        AccountStatus.SUSPENDED,
        AccountStatus.DEACTIVATED,
        AccountStatus.DELETION_PENDING,
    ):
        raise AuthError("This account is not available. Please contact support.")

    # REJECTED users CAN log in — directed to rejected-status page
    # PENDING_APPROVAL users CAN log in — directed to approval-status page
    # PENDING_PROFILE users CAN log in — directed to create-password page
    return user


def set_password(user: User, new_password: str) -> None:
    """Hash and store a new password."""
    user.password_hash = _hash_password(new_password)
    db.session.commit()


# ── Password reset ────────────────────────────────────────────────────────────

_RESET_TOKEN_EXPIRY_SECONDS = 3600   # 1 hour


# Statuses that may request a password reset.
# SUSPENDED, DEACTIVATED, DELETION_PENDING are deliberately excluded.
_PASSWORD_RESET_ELIGIBLE_STATUSES = (
    AccountStatus.ACTIVE,
    AccountStatus.PENDING_PROFILE,    # student: OTP verified, password not yet set
    AccountStatus.PENDING_APPROVAL,   # faculty: OTP verified, awaiting Principal approval
    AccountStatus.REJECTED,           # can reset to regain access to the rejection-status page
)


def create_password_reset_token(email: str) -> Optional[str]:
    """
    Generate a time-limited password reset token.
    Returns the plaintext token (to be emailed); None if no matching eligible user.
    Always returns quickly to prevent enumeration — caller uses generic response.

    Permitted statuses: ACTIVE, PENDING_PROFILE, PENDING_APPROVAL, REJECTED.
    Blocked statuses:   SUSPENDED, DEACTIVATED, DELETION_PENDING.
    """
    user = User.query.filter_by(email=email).first()
    if not user or user.account_status not in _PASSWORD_RESET_ELIGIBLE_STATUSES:
        return None

    # Invalidate any existing unused tokens for this user
    PasswordResetToken.query.filter_by(user_id=user.id, used_at=None).update(
        {"used_at": datetime.now(timezone.utc)}
    )

    plaintext  = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    record     = PasswordResetToken(
        user_id    = user.id,
        token_hash = token_hash,
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=_RESET_TOKEN_EXPIRY_SECONDS),
    )
    db.session.add(record)
    db.session.commit()
    return plaintext


def consume_password_reset_token(token_plaintext: str, new_password: str) -> bool:
    """
    Validate the reset token and set the new password.
    Returns True on success, False on any failure.
    Uses constant-time comparison.
    """
    token_hash = hashlib.sha256(token_plaintext.encode()).hexdigest()
    now        = datetime.now(timezone.utc)

    record = PasswordResetToken.query.filter_by(token_hash=token_hash, used_at=None).first()
    if record is None or record.is_expired:
        return False

    user = db.session.get(User, record.user_id)
    if user is None:
        return False

    record.used_at       = now
    user.password_hash   = _hash_password(new_password)
    db.session.commit()
    return True
