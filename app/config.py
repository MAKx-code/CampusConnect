"""
CampusConnect — config.py

Defines DevelopmentConfig, ProductionConfig and TestingConfig.

Security hardening in ProductionConfig:
  - Raises RuntimeError at startup if SECRET_KEY or OTP_PEPPER carry the
    CHANGEME- placeholder (Item 8 / plan §17).
  - SESSION_COOKIE_SECURE = True  — cookie only sent over HTTPS.
  - SESSION_COOKIE_HTTPONLY = True — cookie inaccessible to JavaScript.
  - SESSION_COOKIE_SAMESITE left at Flask default ('Lax') — no concrete
    reason to override for a same-origin app.
"""

import os
from dotenv import load_dotenv

load_dotenv()


class BaseConfig:
    """Settings shared by all environments."""

    SECRET_KEY: str = os.environ.get("SECRET_KEY", "CHANGEME-replace-before-production")
    OTP_PEPPER: str = os.environ.get("OTP_PEPPER", "CHANGEME-otp-pepper-replace-before-production")

    # Database
    SQLALCHEMY_DATABASE_URI: str = os.environ.get("DATABASE_URL", "sqlite:///campusconnect.db")
    SQLALCHEMY_TRACK_MODIFICATIONS: bool = False

    # Mail
    MAIL_SERVER: str = os.environ.get("MAIL_SERVER", "sandbox.smtp.mailtrap.io")
    MAIL_PORT: int = int(os.environ.get("MAIL_PORT", 587))
    MAIL_USE_TLS: bool = os.environ.get("MAIL_USE_TLS", "true").lower() == "true"
    MAIL_USERNAME: str | None = os.environ.get("MAIL_USERNAME") or None
    MAIL_PASSWORD: str | None = os.environ.get("MAIL_PASSWORD") or None
    MAIL_DEFAULT_SENDER: str = os.environ.get("MAIL_DEFAULT_SENDER", "noreply@campusconnect.in")
    SUPPORT_EMAIL: str = os.environ.get("SUPPORT_EMAIL", "support@campusconnect.in")

    # OTP / claim settings
    OTP_EXPIRY_SECONDS: int = int(os.environ.get("OTP_EXPIRY_SECONDS", 300))
    MAX_OTP_ATTEMPTS: int = int(os.environ.get("MAX_OTP_ATTEMPTS", 5))
    RESEND_COOLDOWN_SECONDS: int = int(os.environ.get("RESEND_COOLDOWN_SECONDS", 60))
    CLAIM_TTL_SECONDS: int = int(os.environ.get("CLAIM_TTL_SECONDS", 600))

    # Uploads
    UPLOAD_FOLDER: str = os.environ.get("UPLOAD_FOLDER", "uploads")
    MAX_UPLOAD_SIZE_MB: int = int(os.environ.get("MAX_UPLOAD_SIZE_MB", 5))
    MAX_CONTENT_LENGTH: int = MAX_UPLOAD_SIZE_MB * 1024 * 1024

    # Background tasks
    CLEANUP_INTERVAL_SECONDS: int = int(os.environ.get("CLEANUP_INTERVAL_SECONDS", 600))

    # CSRF protection — enabled in all environments; disabled only for automated tests
    WTF_CSRF_ENABLED: bool = True

    # Flask-Limiter
    RATELIMIT_STORAGE_URI: str = "memory://"


class DevelopmentConfig(BaseConfig):
    DEBUG: bool = True
    TESTING: bool = False




class ProductionConfig(BaseConfig):
    DEBUG: bool = False
    TESTING: bool = False

    # Session cookie security hardening — production only.
    # SECURE: cookie is only sent over HTTPS; harmless on localhost is not used for
    #         production, and DevelopmentConfig / TestingConfig do NOT set this.
    # HTTPONLY: prevents JavaScript access to the session cookie (defence-in-depth).
    #           Flask's own default is already True, but we set it explicitly here
    #           so the intent is unambiguous and auditable.
    # SAMESITE: Flask defaults to 'Lax', which is correct for a same-origin app.
    #           No concrete reason to change it; left at Flask default.
    SESSION_COOKIE_SECURE: bool = True
    SESSION_COOKIE_HTTPONLY: bool = True

    def __init__(self) -> None:  # type: ignore[override]
        # Production guard — plan §17, Item 8
        # Read directly from the environment at runtime, not from class-level defaults,
        # so the guard is not fooled by stale module-load-time class attributes.
        secret_key = os.environ.get("SECRET_KEY", "CHANGEME-replace-before-production")
        otp_pepper = os.environ.get("OTP_PEPPER", "CHANGEME-otp-pepper-replace-before-production")
        if secret_key.startswith("CHANGEME-"):
            raise RuntimeError(
                "SECRET_KEY must be replaced before running in production. "
                "It currently starts with 'CHANGEME-'."
            )
        if otp_pepper.startswith("CHANGEME-"):
            raise RuntimeError(
                "OTP_PEPPER must be replaced before running in production. "
                "It currently starts with 'CHANGEME-'."
            )
        # Set the instance attributes so from_object() picks up the runtime values
        self.SECRET_KEY = secret_key
        self.OTP_PEPPER = otp_pepper


class TestingConfig(BaseConfig):
    TESTING: bool = True
    SQLALCHEMY_DATABASE_URI: str = "sqlite:///:memory:"
    WTF_CSRF_ENABLED: bool = False
    RATELIMIT_ENABLED: bool = False    # disable rate limiting in tests

    # Use fast Argon2 parameters in tests (default params are ~30s/hash on dev hardware).
    # Never use these values in production.
    ARGON2_TIME_COST: int = 1
    ARGON2_MEMORY_COST: int = 8
    ARGON2_PARALLELISM: int = 1


config_by_name: dict[str, type[BaseConfig]] = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
    "default": DevelopmentConfig,
}
