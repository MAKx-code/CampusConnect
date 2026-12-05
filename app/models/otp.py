"""
CampusConnect — app/models/otp.py

OTPRecord stores a HMAC-SHA256 hash of the one-time password.
The plaintext OTP is never stored.

Security properties
───────────────────
- otp_hmac  = HMAC-SHA256(key=OTP_PEPPER, msg=otp_plaintext_as_bytes)
- expires_at ≈ now + OTP_EXPIRY_SECONDS (default 300)
- used_at   is set atomically when the OTP is successfully verified OR
              when the attempt limit is hit (making further attempts impossible)
- attempts  is incremented inside a SELECT…FOR UPDATE transaction
- claim_token must match the registry row's current claim_token at the time
  of verification (Blocker B3: resend rotates the claim_token, making
  any in-flight verify against the old OTP row fail)
- registry_uuid is a plain UUID (no DB FK); the purpose field identifies
  which table (student_registry vs faculty_registry) to look up (R13)

OTP purposes
────────────
REGISTRATION          — new student account
FACULTY_REGISTRATION  — new faculty account  
PASSWORD_RESET        — password reset flow
EMAIL_CHANGE          — email change verification (future)
"""

import enum
from datetime import datetime, timezone
from uuid import uuid4

from ..extensions import db


class OTPPurpose(str, enum.Enum):
    REGISTRATION         = "REGISTRATION"
    FACULTY_REGISTRATION = "FACULTY_REGISTRATION"
    PASSWORD_RESET       = "PASSWORD_RESET"
    EMAIL_CHANGE         = "EMAIL_CHANGE"


class OTPRecord(db.Model):
    __tablename__ = "otp_records"

    id           = db.Column(db.String(36),  primary_key=True, default=lambda: str(uuid4()))
    user_id      = db.Column(db.String(36),  db.ForeignKey("users.id"), nullable=True, index=True)
    email        = db.Column(db.String(254), nullable=False, index=True)
    purpose      = db.Column(
        db.Enum(OTPPurpose, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
    )
    otp_hmac     = db.Column(db.String(128), nullable=False)   # hex-encoded HMAC-SHA256
    # Plain UUID reference to the registry row; no DB FK.
    # Which table to look up is determined by `purpose` (R13).
    registry_uuid= db.Column(db.String(36),  nullable=True)
    # Must match registry row's current claim_token at verification time (Blocker B3)
    claim_token  = db.Column(db.String(36),  nullable=True)
    expires_at   = db.Column(db.DateTime(timezone=True), nullable=False)
    used_at      = db.Column(db.DateTime(timezone=True), nullable=True)
    attempts     = db.Column(db.Integer, nullable=False, default=0)
    created_at   = db.Column(
        db.DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    # relationships
    user = db.relationship("User", back_populates="otp_records", foreign_keys=[user_id])

    @property
    def is_expired(self) -> bool:
        # SQLite returns tz-naive datetimes; normalise before comparing.
        exp = self.expires_at
        if exp is not None and exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) >= exp

    @property
    def is_used(self) -> bool:
        return self.used_at is not None

    def __repr__(self) -> str:
        return f"<OTPRecord {self.purpose.value} {self.email} used={self.is_used}>"


class PasswordResetToken(db.Model):
    """
    Time-limited single-use token for password reset.
    Stored as a SHA-256 hash — never the plaintext token.
    """

    __tablename__ = "password_reset_tokens"

    id          = db.Column(db.String(36),  primary_key=True, default=lambda: str(uuid4()))
    user_id     = db.Column(db.String(36),  db.ForeignKey("users.id"), nullable=False, index=True)
    token_hash  = db.Column(db.String(128), nullable=False, unique=True)   # SHA-256 hex
    expires_at  = db.Column(db.DateTime(timezone=True), nullable=False)
    used_at     = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at  = db.Column(
        db.DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    # relationship
    user = db.relationship("User", back_populates="password_reset_tokens")

    @property
    def is_expired(self) -> bool:
        # SQLite returns tz-naive datetimes; normalise before comparing.
        exp = self.expires_at
        if exp is not None and exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) >= exp

    @property
    def is_used(self) -> bool:
        return self.used_at is not None

    def __repr__(self) -> str:
        return f"<PasswordResetToken user={self.user_id} used={self.is_used}>"
