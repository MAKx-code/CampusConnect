"""
CampusConnect — app/__init__.py

Application factory.  Creates and configures a Flask app instance.
"""

from __future__ import annotations

import os

from flask import Flask

from .config import config_by_name
from .extensions import db, login_manager, mail, migrate, limiter, csrf


def create_app(config_name: str | None = None) -> Flask:
    """Create and return a configured Flask application instance."""

    if config_name is None:
        config_name = os.environ.get("FLASK_ENV", "development")
        if config_name not in config_by_name:
            config_name = "default"

    app = Flask(__name__)

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------
    config_class = config_by_name.get(config_name, config_by_name["default"])
    # ProductionConfig validates secrets inside __init__; others are plain classes.
    if config_name == "production":
        config_instance = config_class()  # type: ignore[call-arg]
        app.config.from_object(config_instance)
    else:
        app.config.from_object(config_class)

    # For in-memory SQLite testing, configure StaticPool so all sessions share
    # a single connection — required for data committed in one app_context() to
    # be visible to subsequent HTTP requests made through the test client.
    if app.config.get("TESTING") and "sqlite:///:memory:" in app.config.get(
        "SQLALCHEMY_DATABASE_URI", ""
    ):
        from sqlalchemy.pool import StaticPool  # noqa: PLC0415
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
            "connect_args": {"check_same_thread": False},
            "poolclass": StaticPool,
        }

    # ------------------------------------------------------------------
    # Extensions
    # ------------------------------------------------------------------
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    mail.init_app(app)
    limiter.init_app(app)
    csrf.init_app(app)

    # Flask-Login settings
    login_manager.login_view = "auth.login"  # type: ignore[assignment]
    login_manager.login_message_category = "info"

    @login_manager.user_loader
    def load_user(user_id: str):  # noqa: ANN202
        from .models.user import User  # noqa: PLC0415
        return db.session.get(User, user_id)

    # ------------------------------------------------------------------
    # Context processors
    # ------------------------------------------------------------------
    import datetime  # noqa: PLC0415

    def _to_utc_aware(dt: datetime.datetime) -> datetime.datetime:
        """
        Normalise *dt* to a timezone-aware UTC datetime.

        - Naive  → assumed UTC; attach timezone.utc (no conversion).
        - Aware  → convert to UTC via astimezone(timezone.utc).

        This makes datetime comparisons in templates database-agnostic:
        SQLite returns naive datetimes; PostgreSQL returns aware datetimes.
        Both sides are normalised to aware-UTC before comparing so that
        ``utc_aware(deadline) <= now`` never raises TypeError.
        """
        if dt.tzinfo is None:
            return dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)

    @app.context_processor
    def inject_globals():
        # `now` is aware UTC.  Templates compare deadline values by first
        # calling utc_aware(deadline) so that both sides are aware UTC
        # regardless of whether the DB backend is SQLite (naive) or
        # PostgreSQL (aware).
        return {
            "now": datetime.datetime.now(datetime.timezone.utc),
            "utc_aware": _to_utc_aware,
        }

    @app.context_processor
    def inject_nav_unit_id():
        """
        Injects nav_unit_id into every template so app_base.html can render
        the Connect/Campus sidebar sections on routes that have no unit_id in
        the URL path (e.g. /notifications/, /profile/me).

        Resolution order:
          1. URL path unit_id (the common case — no DB query needed).
          2. First active appointment unit for the authenticated user.
          3. None — public/unauthenticated routes.

        This reuses the same first-appointment fallback used throughout the
        rest of the application for unitless routes.
        """
        from flask import request as _req  # noqa: PLC0415
        from flask_login import current_user as _cu  # noqa: PLC0415
        url_unit_id = (_req.view_args or {}).get("unit_id")
        if url_unit_id:
            return {"nav_unit_id": url_unit_id}
        if _cu.is_authenticated:
            from .services.profile_service import get_viewer_unit_ids  # noqa: PLC0415
            unit_ids = get_viewer_unit_ids(_cu.id)
            return {"nav_unit_id": unit_ids[0] if unit_ids else None}
        return {"nav_unit_id": None}

    # ------------------------------------------------------------------
    # Blueprints
    # ------------------------------------------------------------------
    from .blueprints.public import public_bp                     # noqa: PLC0415
    from .blueprints.admin import admin_bp                       # noqa: PLC0415
    from .blueprints.auth import auth_bp                         # noqa: PLC0415
    from .blueprints.principal import principal_bp               # noqa: PLC0415
    from .blueprints.profile import profile_bp                   # noqa: PLC0415
    from .blueprints.discover import discover_bp                 # noqa: PLC0415
    from .blueprints.connect import connect_bp                   # noqa: PLC0415
    from .blueprints.messages import messages_bp                 # noqa: PLC0415
    from .blueprints.notifications import notifications_bp       # noqa: PLC0415
    from .blueprints.teams import teams_bp                       # noqa: PLC0415
    # Milestone 8
    from .blueprints.feed import feed_bp                         # noqa: PLC0415
    from .blueprints.announcements import announcements_bp       # noqa: PLC0415
    from .blueprints.events import events_bp                     # noqa: PLC0415
    from .blueprints.opportunities import opportunities_bp       # noqa: PLC0415
    from .blueprints.mentorship import mentorship_bp             # noqa: PLC0415
    from .blueprints.moderation import moderation_bp             # noqa: PLC0415
    # Milestone 9
    from .blueprints.hod import hod_bp                           # noqa: PLC0415
    from .blueprints.support import support_bp                   # noqa: PLC0415
    # Milestone 10
    from .blueprints.onboarding import onboarding_bp             # noqa: PLC0415
    # Stage 2 — Dashboard (separate from Feed)
    from .blueprints.dashboard import dashboard_bp               # noqa: PLC0415

    app.register_blueprint(public_bp)
    app.register_blueprint(admin_bp,           url_prefix="/admin")
    app.register_blueprint(auth_bp,            url_prefix="/auth")
    app.register_blueprint(principal_bp,       url_prefix="/principal")
    app.register_blueprint(profile_bp,         url_prefix="/profile")
    app.register_blueprint(discover_bp,        url_prefix="/discover")
    app.register_blueprint(connect_bp,         url_prefix="/connect")
    app.register_blueprint(messages_bp,        url_prefix="/messages")
    app.register_blueprint(notifications_bp,   url_prefix="/notifications")
    app.register_blueprint(teams_bp,           url_prefix="/teams")
    app.register_blueprint(feed_bp,            url_prefix="/feed")
    app.register_blueprint(announcements_bp,   url_prefix="/announcements")
    app.register_blueprint(events_bp,          url_prefix="/events")
    app.register_blueprint(opportunities_bp,   url_prefix="/opportunities")
    app.register_blueprint(mentorship_bp,      url_prefix="/mentorship")
    app.register_blueprint(moderation_bp,      url_prefix="/moderation")
    app.register_blueprint(hod_bp,             url_prefix="/hod")
    app.register_blueprint(support_bp,         url_prefix="/support")
    app.register_blueprint(onboarding_bp,      url_prefix="/onboarding")
    app.register_blueprint(dashboard_bp,       url_prefix="/dashboard")

    # ------------------------------------------------------------------
    # Ensure models are imported so SQLAlchemy / Alembic can see them
    # ------------------------------------------------------------------
    from .models import (  # noqa: PLC0415, F401
        Institution, InstitutionalUnit, Department,
        CollegeRequest, CollegeRequestHistory,
        AuditLog, PrincipalInvitation,
        User, AccountStatus,
        StudentRegistry, FacultyRegistry,
        OTPRecord, PasswordResetToken,
        Role, Permission, RoleAppointment, AppointmentPermissionGrant,
        AccountDeletionRequest,
        StudentProfile, FacultyProfile, ProfileVisibility,
        Connection, Block, Conversation, ConversationMember, Message,
        Notification, NotifType,
        Team, TeamMember, TeamInvitation, TeamJoinRequest, TeamMentorRelationship,
        TeamCategory, RecruitmentStatus, TeamMemberRole,
        InvitationStatus, JoinRequestStatus, MentorRole,
        # Milestone 8
        Post, Comment, Reaction,
        Announcement, Event, Opportunity,
        MentorshipRequest,
        Report, ModerationAction,
        PostVisibility, PostCategory, PostBookmark,
        ModerationStatus, AnnouncementVisibility, EventStatus,
        # Stage 2 — new models
        RegistrationMode, RegistrationStatus, EventRegistration,
        ApplicationStatus, OpportunityApplication,
        OpportunityType, OpportunityStatus,
        MentorshipStatus,
    )
    from .models.support import SupportTicket, TicketReply  # noqa: PLC0415, F401
    from .models.tutorial import TutorialProgress, WizardRole  # noqa: PLC0415, F401

    # ------------------------------------------------------------------
    # CLI commands
    # ------------------------------------------------------------------
    from .cli import register_commands  # noqa: PLC0415
    register_commands(app)

    # ------------------------------------------------------------------
    # Error handlers (registered on the app so they apply globally)
    # ------------------------------------------------------------------
    _register_error_handlers(app)

    return app


def _register_error_handlers(app: Flask) -> None:
    from flask import render_template  # noqa: PLC0415

    @app.errorhandler(404)
    def not_found(error):  # type: ignore[return]
        return render_template("errors/404.html"), 404

    @app.errorhandler(403)
    def forbidden(error):  # type: ignore[return]
        return render_template("errors/403.html"), 403

    @app.errorhandler(500)
    def internal_error(error):  # type: ignore[return]
        return render_template("errors/500.html"), 500
