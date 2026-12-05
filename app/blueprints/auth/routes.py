"""
CampusConnect — app/blueprints/auth/routes.py

Authentication and registration routes.

Routes
──────
GET  /auth/login                          — login form
POST /auth/login                          — process login
GET  /auth/logout                         — logout

GET  /auth/register                       — role selection (student / faculty)
GET  /auth/register/student               — student registration form
POST /auth/register/student               — submit USN + email → begin OTP flow
GET  /auth/register/faculty               — faculty registration form
POST /auth/register/faculty               — submit employee_id + email → begin OTP flow
GET  /auth/register/faculty/additional    — additional-campus form (must be logged in)
POST /auth/register/faculty/additional    — submit additional-campus claim

GET  /auth/verify-otp                     — OTP entry form
POST /auth/verify-otp                     — submit OTP code
POST /auth/resend-otp                     — resend OTP

GET  /auth/create-password                — initial password creation (PENDING_PROFILE)
POST /auth/create-password                — store hashed password; advance to onboarding

GET  /auth/onboarding                     — student profile completion wizard (M5)
POST /auth/onboarding                     — submit student profile onboarding
GET  /auth/faculty-profiles               — faculty multi-unit profile dashboard
GET  /auth/onboarding/<unit_id>           — faculty profile creation for a unit
POST /auth/onboarding/<unit_id>           — submit faculty profile onboarding
GET  /auth/approval-status                — PENDING_APPROVAL waiting page
GET  /auth/rejected-status                — REJECTED account page

GET  /auth/forgot-password                — request password reset
POST /auth/forgot-password                — send reset link
GET  /auth/reset-password/<token>         — password reset form
POST /auth/reset-password/<token>         — apply new password

Account-state routing logic
───────────────────────────
After OTP verification or login, users are directed based on account_status:
  PENDING_PROFILE  → /auth/create-password  (must set password first)
  PENDING_APPROVAL → /auth/approval-status  (awaiting Principal decision)
  REJECTED         → /auth/rejected-status
  ACTIVE           → /auth/dashboard  (role-based dashboard in M4+)

Route guards (enforced server-side):
  - dashboard_redirect requires account_status == ACTIVE
  - onboarding requires account_status in (PENDING_PROFILE, ACTIVE)
  - create-password requires account_status == PENDING_PROFILE
  - approval-status requires account_status == PENDING_APPROVAL
  - rejected-status requires account_status == REJECTED
  All pending/restricted users attempting protected routes get a redirect,
  not a 401/403, to preserve correct UX flow.
"""

from __future__ import annotations

from flask import (
    render_template, redirect, url_for, request, flash, session,
    current_app, abort,
)
from flask_login import login_user, logout_user, login_required, current_user

from . import auth_bp
from ...extensions import db, limiter
from ...models.user import User, AccountStatus
from ...models.institution import InstitutionalUnit
from ...models.otp import OTPPurpose
from ...services import auth_service


# ── Security helper: safe redirect validation ─────────────────────────────────

def _is_safe_redirect_url(url: str | None) -> bool:
    """
    Return True only if `url` is safe to redirect to after login.

    Safe means:
      - A relative path starting with exactly one '/' (e.g. '/auth/dashboard')
      - No '//' prefix (would be treated as protocol-relative by browsers)
      - No scheme component (no 'http:', 'https:', 'javascript:', etc.)
      - No backslash anywhere in the URL
      - No ASCII control characters (codepoints 0x00–0x1F and 0x7F)
      - Non-empty

    Rejects:
      - External URLs ('https://evil.com/...')
      - Protocol-relative URLs ('//evil.com/...')
      - Data/javascript URIs ('javascript:alert(1)')
      - Backslash-based bypass attempts ('/\\evil.com', '/\\\\evil.com')
        — browsers normalise '\\' to '/', turning '/\\evil.com' into
          '//evil.com' which is protocol-relative and redirects off-host.
      - Control characters and other malformed inputs
      - Empty or None values
    """
    if not url:
        return False
    # Reject backslashes anywhere in the URL — browsers normalise '\' to '/'
    # so '/\evil.com' becomes '//evil.com' (protocol-relative external redirect).
    if "\\" in url:
        return False
    # Reject ASCII control characters (0x00–0x1F and DEL 0x7F)
    if any(ord(ch) <= 0x1F or ord(ch) == 0x7F for ch in url):
        return False
    from urllib.parse import urlparse
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    # Must have no scheme and no netloc (no host component)
    if parsed.scheme or parsed.netloc:
        return False
    # Must begin with a single '/', not '//' (protocol-relative)
    if not url.startswith("/") or url.startswith("//"):
        return False
    return True


# ── Login / Logout ────────────────────────────────────────────────────────────

@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit("20 per minute")
def login():
    if current_user.is_authenticated:
        return redirect(_post_login_redirect())

    error = None
    if request.method == "POST":
        email    = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        try:
            user = auth_service.authenticate_user(email, password)
            login_user(user, remember=False)
            user.last_login_at = __import__("datetime").datetime.now(
                __import__("datetime").timezone.utc
            )
            db.session.commit()
            # Validate the 'next' parameter to prevent open-redirect attacks.
            next_url = request.form.get("next", "").strip()
            if _is_safe_redirect_url(next_url):
                return redirect(next_url)
            return redirect(_post_login_redirect())
        except auth_service.AuthError as exc:
            error = str(exc)

    return render_template("auth/login.html", error=error)


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    """
    POST-only logout endpoint protected by CSRF.
    GET requests are rejected (405 Method Not Allowed) to prevent
    logout CSRF via image tags or link prefetch.
    """
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("public.landing"))


def _post_login_redirect() -> str:
    """
    Return the appropriate post-login URL based on account status.

    For both PENDING_PROFILE and PENDING_APPROVAL users, if no password
    has been set yet (password_hash is NULL), direct them to create-password
    first.  This covers the faculty path where verify_faculty_otp() creates
    the account with PENDING_APPROVAL but no password.
    """
    if not current_user.is_authenticated:
        return url_for("public.landing")
    status = current_user.account_status

    # Password must be created before the user can be directed anywhere useful.
    # Applies to both PENDING_PROFILE (students) and PENDING_APPROVAL (faculty).
    if current_user.password_hash is None and status in (
        AccountStatus.PENDING_PROFILE,
        AccountStatus.PENDING_APPROVAL,
    ):
        return url_for("auth.create_password")

    if status == AccountStatus.PENDING_PROFILE:
        return url_for("auth.create_password")
    if status == AccountStatus.PENDING_APPROVAL:
        return url_for("auth.approval_status")
    if status == AccountStatus.REJECTED:
        return url_for("auth.rejected_status")
    return url_for("auth.dashboard_redirect")


@auth_bp.route("/dashboard")
@login_required
def dashboard_redirect():
    """
    Route ACTIVE users to the appropriate dashboard placeholder.
    Also handles:
      - M5: faculty first-visit profile nudge
      - M10: first-login onboarding wizard intercept
    """
    if current_user.account_status != AccountStatus.ACTIVE:
        return redirect(_post_login_redirect())

    # M10: Onboarding wizard — redirect first-time users who have not yet
    # completed (or skipped) the wizard for any of their active roles.
    # Only intercepts once per session; "Skip for now" sets wizard_deferred.
    from ...services.tutorial_service import (  # noqa: PLC0415
        get_active_wizard_roles, get_or_create_progress,
    )
    # If the user deferred the wizard for this session, skip the intercept.
    if not session.get("wizard_deferred"):
        wizard_roles = get_active_wizard_roles(current_user.id)
        if wizard_roles:
            # Collect incomplete roles
            incomplete_roles = []
            for role in wizard_roles:
                prog = get_or_create_progress(current_user.id, role.value)
                db.session.commit()
                if not prog.wizard_complete:
                    incomplete_roles.append(role)
            if incomplete_roles:
                if len(incomplete_roles) == 1:
                    # Single incomplete role — go directly to that wizard
                    return redirect(url_for("onboarding.wizard",
                                           role_name=incomplete_roles[0].value))
                else:
                    # Multiple incomplete roles — show role selector
                    return redirect(url_for("onboarding.index"))

    # M5: faculty with no profiles at any unit → redirect to faculty-profiles dashboard
    from ...models.profile import FacultyProfile  # noqa: PLC0415
    from ...services.rbac_service import get_active_appointment_any_role  # noqa: PLC0415
    from ...services.profile_service import get_viewer_unit_ids  # noqa: PLC0415

    unit_ids = get_viewer_unit_ids(current_user.id)
    if unit_ids:
        # User holds at least one unit-scoped appointment (faculty / principal / HOD)
        faculty_profiles = FacultyProfile.query.filter_by(user_id=current_user.id).all()
        profile_unit_ids = {fp.unit_id for fp in faculty_profiles}
        # Only nudge if this user has FACULTY appointments (not just principal/HOD)
        from ...services.rbac_service import get_active_appointment  # noqa: PLC0415
        has_faculty_appt = any(
            get_active_appointment(current_user.id, "FACULTY", uid) is not None
            for uid in unit_ids
        )
        if has_faculty_appt:
            # Units with a FACULTY appointment but no profile
            missing = [uid for uid in unit_ids
                       if get_active_appointment(current_user.id, "FACULTY", uid) is not None
                       and uid not in profile_unit_ids]
            if missing and not faculty_profiles:
                # No profiles at all — hard redirect to faculty-profiles dashboard
                return redirect(url_for("auth.faculty_profiles_dashboard"))
            elif missing:
                # Some units missing — non-blocking flash notice
                flash(
                    "You have incomplete profiles for some campuses. "
                    "<a href=\"" + url_for("auth.faculty_profiles_dashboard") + "\">Complete them here</a>.",
                    "info",
                )

    return _role_based_dashboard_redirect()


# ── Registration — role selection ─────────────────────────────────────────────

@auth_bp.route("/register")
def register():
    """Show role selection page."""
    return render_template("auth/register.html")


# ── Student registration ──────────────────────────────────────────────────────

@auth_bp.route("/register/student", methods=["GET", "POST"])
@limiter.limit("10 per hour")
def register_student():
    if request.method == "POST":
        unit_id = request.form.get("unit_id", "").strip()
        usn     = request.form.get("usn", "").strip().upper()
        email   = request.form.get("email", "").strip().lower()

        if not unit_id or not usn or not email or "@" not in email:
            flash("Please fill in all required fields.", "danger")
            return render_template("auth/register_student.html",
                                   units=_get_active_units(), form_data=request.form)

        # Store context in session for OTP step
        session["otp_email"]   = email
        session["otp_purpose"] = OTPPurpose.REGISTRATION.value
        session["otp_unit_id"] = unit_id

        try:
            auth_service.begin_student_registration(unit_id, usn, email)
        except auth_service.RegistrationError:
            flash("We could not send the verification email. Please try again later.", "danger")
            return render_template("auth/register_student.html",
                                   units=_get_active_units(), form_data=request.form)

        # Always show same message regardless of registry match
        flash("If your details are in our records, a verification code has been sent to your email.", "info")
        return redirect(url_for("auth.verify_otp"))

    return render_template("auth/register_student.html",
                           units=_get_active_units(), form_data={})


# ── Faculty registration ──────────────────────────────────────────────────────

@auth_bp.route("/register/faculty", methods=["GET", "POST"])
@limiter.limit("10 per hour")
def register_faculty():
    if request.method == "POST":
        unit_id     = request.form.get("unit_id", "").strip()
        employee_id = request.form.get("employee_id", "").strip().upper()
        email       = request.form.get("email", "").strip().lower()

        if not unit_id or not employee_id or not email or "@" not in email:
            flash("Please fill in all required fields.", "danger")
            return render_template("auth/register_faculty.html",
                                   units=_get_active_units(), form_data=request.form)

        session["otp_email"]   = email
        session["otp_purpose"] = OTPPurpose.FACULTY_REGISTRATION.value
        session["otp_unit_id"] = unit_id

        try:
            auth_service.begin_faculty_registration(unit_id, employee_id, email)
        except auth_service.RegistrationError:
            flash("We could not send the verification email. Please try again later.", "danger")
            return render_template("auth/register_faculty.html",
                                   units=_get_active_units(), form_data=request.form)

        flash("If your details are in our records, a verification code has been sent to your email.", "info")
        return redirect(url_for("auth.verify_otp"))

    return render_template("auth/register_faculty.html",
                           units=_get_active_units(), form_data={})


# ── OTP verification ──────────────────────────────────────────────────────────

@auth_bp.route("/verify-otp", methods=["GET", "POST"])
@limiter.limit("10 per minute")
def verify_otp():
    email   = session.get("otp_email")
    purpose = session.get("otp_purpose")

    if not email or not purpose:
        flash("No active verification session. Please start registration again.", "warning")
        return redirect(url_for("auth.register"))

    if request.method == "POST":
        submitted = request.form.get("otp_code", "").strip()
        try:
            purpose_enum = OTPPurpose(purpose)
            if purpose_enum == OTPPurpose.REGISTRATION:
                user = auth_service.verify_student_otp(email, submitted)
            else:
                user = auth_service.verify_faculty_otp(email, submitted)

            # Clear OTP session keys
            session.pop("otp_email",   None)
            session.pop("otp_purpose", None)
            session.pop("otp_unit_id", None)

            login_user(user, remember=False)
            return redirect(_post_login_redirect())

        except auth_service.OTPError as exc:
            flash(str(exc), "danger")

    return render_template("auth/verify_otp.html", email=email, purpose=purpose)


@auth_bp.route("/resend-otp", methods=["POST"])
@limiter.limit("3 per 5 minutes")
def resend_otp():
    email   = session.get("otp_email")
    purpose = session.get("otp_purpose")
    if not email or not purpose:
        return redirect(url_for("auth.register"))

    try:
        auth_service.resend_otp(email, OTPPurpose(purpose))
        flash("A new verification code has been sent.", "info")
    except Exception:
        flash("Could not resend the code. Please try again.", "danger")

    return redirect(url_for("auth.verify_otp"))


# ── Initial password creation ─────────────────────────────────────────────────

@auth_bp.route("/create-password", methods=["GET", "POST"])
@login_required
def create_password():
    """
    Initial password creation for newly verified users.

    Permitted for:
      - PENDING_PROFILE users (students) who have no password yet
      - PENDING_APPROVAL users (faculty) who have no password yet

    Blocked for:
      - Any user who already has a password_hash (prevents overwrite abuse)
      - Any other account status

    After successful creation:
      - PENDING_PROFILE → /auth/onboarding
      - PENDING_APPROVAL → /auth/approval-status
    """
    status = current_user.account_status

    # Must be a pending account that hasn't set a password yet
    allowed_statuses = (AccountStatus.PENDING_PROFILE, AccountStatus.PENDING_APPROVAL)
    if status not in allowed_statuses:
        return redirect(_post_login_redirect())

    # Block users who already have a password — this route is for initial creation only
    if current_user.password_hash is not None:
        return redirect(_post_login_redirect())

    error = None
    if request.method == "POST":
        password  = request.form.get("password", "")
        password2 = request.form.get("password2", "")
        if len(password) < 10:
            error = "Password must be at least 10 characters."
        elif password != password2:
            error = "Passwords do not match."
        else:
            auth_service.set_password(current_user, password)
            # Route to the correct next step based on account type
            if status == AccountStatus.PENDING_APPROVAL:
                flash("Password set. Your registration is awaiting approval.", "success")
                return redirect(url_for("auth.approval_status"))
            else:
                flash("Password set. Welcome to CampusConnect!", "success")
                return redirect(url_for("auth.onboarding"))

    return render_template("auth/create_password.html", error=error,
                           is_faculty=(status == AccountStatus.PENDING_APPROVAL))


# ── Onboarding + status pages ─────────────────────────────────────────────────

@auth_bp.route("/onboarding", methods=["GET", "POST"])
@login_required
def onboarding():
    """
    Student profile onboarding (M5).
    Accessible to PENDING_PROFILE users (must complete before ACTIVE)
    and ACTIVE users who have no student profile yet.
    """
    from ...models.profile import StudentProfile  # noqa: PLC0415
    from ...services.profile_service import upsert_student_profile, validate_display_name  # noqa: PLC0415
    from ...services.rbac_service import get_active_appointment  # noqa: PLC0415

    status = current_user.account_status
    if status not in (AccountStatus.PENDING_PROFILE, AccountStatus.ACTIVE):
        return redirect(_post_login_redirect())

    # If already has a complete student profile, redirect to dashboard
    existing = StudentProfile.query.filter_by(user_id=current_user.id).first()
    if existing and existing.profile_complete and status == AccountStatus.ACTIVE:
        return redirect(url_for("auth.dashboard_redirect"))

    # Find the student's unit_id from their STUDENT appointment
    from ...models.rbac import RoleAppointment, AppointmentStatus as ApptStatus, Role  # noqa: PLC0415
    from datetime import datetime, timezone  # noqa: PLC0415
    now = datetime.now(timezone.utc)
    student_role = Role.query.filter_by(name="STUDENT").first()
    appt = None
    if student_role:
        appts = (
            RoleAppointment.query
            .filter(
                RoleAppointment.user_id == current_user.id,
                RoleAppointment.role_id == student_role.id,
                RoleAppointment.status == ApptStatus.ACTIVE,
                RoleAppointment.revoked_at.is_(None),
            )
            .all()
        )
        for a in appts:
            eff = a.effective_until
            if eff is not None and eff.tzinfo is None:
                eff = eff.replace(tzinfo=timezone.utc)
            if eff is None or eff > now:
                appt = a
                break

    if appt is None:
        flash("No student registration found for your account. Please contact support.", "danger")
        return redirect(url_for("public.landing"))

    error = None
    if request.method == "POST":
        display_name = request.form.get("display_name", "")
        _, err = validate_display_name(display_name)
        if err:
            error = err
        else:
            try:
                upsert_student_profile(
                    user_id      = current_user.id,
                    unit_id      = appt.unit_id,
                    display_name = display_name,
                    bio          = request.form.get("bio", ""),
                    skills       = request.form.get("skills", ""),
                    interests    = request.form.get("interests", ""),
                    portfolio_url = request.form.get("portfolio_url", ""),
                )
                # Advance status to ACTIVE after profile completion
                if current_user.account_status == AccountStatus.PENDING_PROFILE:
                    current_user.account_status = AccountStatus.ACTIVE
                    db.session.commit()
                flash("Welcome to CampusConnect! Your profile is ready.", "success")
                return redirect(url_for("auth.dashboard_redirect"))
            except ValueError as exc:
                error = str(exc)
            except Exception as exc:
                db.session.rollback()
                error = f"Could not save profile: {exc}"

    return render_template("auth/onboarding_student.html", error=error, existing=existing)


@auth_bp.route("/faculty-profiles")
@login_required
def faculty_profiles_dashboard():
    """
    Faculty multi-unit profile dashboard.
    Shows all units with active FACULTY appointments and profile status.
    """
    if current_user.account_status != AccountStatus.ACTIVE:
        return redirect(_post_login_redirect())

    from ...models.profile import FacultyProfile  # noqa: PLC0415
    from ...services.profile_service import get_viewer_unit_ids  # noqa: PLC0415
    from ...services.rbac_service import get_active_appointment  # noqa: PLC0415
    from ...models.institution import InstitutionalUnit  # noqa: PLC0415

    unit_ids = get_viewer_unit_ids(current_user.id)
    faculty_unit_ids = [
        uid for uid in unit_ids
        if get_active_appointment(current_user.id, "FACULTY", uid) is not None
    ]

    profile_map = {
        fp.unit_id: fp
        for fp in FacultyProfile.query.filter(
            FacultyProfile.user_id == current_user.id,
            FacultyProfile.unit_id.in_(faculty_unit_ids),
        ).all()
    } if faculty_unit_ids else {}

    units = []
    for uid in faculty_unit_ids:
        u = db.session.get(InstitutionalUnit, uid)
        units.append({
            "unit_id": uid,
            "unit_name": u.name if u else uid,
            "profile": profile_map.get(uid),
            "profile_complete": profile_map.get(uid) is not None and profile_map[uid].profile_complete,
        })

    return render_template("auth/faculty_profiles.html", units=units)


@auth_bp.route("/onboarding/<unit_id>", methods=["GET", "POST"])
@login_required
def onboarding_faculty(unit_id: str):
    """
    Faculty profile creation/completion for a specific InstitutionalUnit.
    Must hold an active FACULTY appointment at unit_id.
    """
    if current_user.account_status != AccountStatus.ACTIVE:
        return redirect(_post_login_redirect())

    from ...services.rbac_service import get_active_appointment  # noqa: PLC0415
    from ...services.profile_service import upsert_faculty_profile, validate_display_name  # noqa: PLC0415
    from ...models.profile import FacultyProfile  # noqa: PLC0415

    appt = get_active_appointment(current_user.id, "FACULTY", unit_id)
    if appt is None:
        abort(403)

    existing = FacultyProfile.query.filter_by(
        user_id=current_user.id, unit_id=unit_id
    ).first()

    # Already-complete profile → redirect
    if existing and existing.profile_complete:
        flash("Your profile for this campus is already complete.", "info")
        return redirect(url_for("profile.view_profile", unit_id=unit_id, user_uuid=current_user.id))

    error = None
    if request.method == "POST":
        display_name = request.form.get("display_name", "")
        _, err = validate_display_name(display_name)
        if err:
            error = err
        else:
            try:
                upsert_faculty_profile(
                    user_id            = current_user.id,
                    unit_id            = unit_id,
                    display_name       = display_name,
                    expertise          = request.form.get("expertise", ""),
                    research_interests = request.form.get("research_interests", ""),
                    professional_bio   = request.form.get("professional_bio", ""),
                    portfolio_url      = request.form.get("portfolio_url", ""),
                    self_reported_designation = request.form.get("self_reported_designation", ""),
                )
                flash("Profile created!", "success")
                return redirect(url_for("auth.faculty_profiles_dashboard"))
            except ValueError as exc:
                error = str(exc)
            except Exception as exc:
                db.session.rollback()
                error = f"Could not save profile: {exc}"

    return render_template(
        "auth/onboarding_faculty.html",
        error=error,
        existing=existing,
        unit_id=unit_id,
    )


@auth_bp.route("/approval-status")
@login_required
def approval_status():
    """
    Show pending approval status.

    Guards:
      - Non-PENDING_APPROVAL users are redirected away.
      - PENDING_APPROVAL users with no password are redirected to create-password
        (they must set a password before they can use this page to log back in).
    """
    if current_user.account_status != AccountStatus.PENDING_APPROVAL:
        return redirect(_post_login_redirect())
    # If password has not been set yet, send them to create it first
    if current_user.password_hash is None:
        return redirect(url_for("auth.create_password"))
    return render_template("auth/approval_status.html")


@auth_bp.route("/rejected-status")
@login_required
def rejected_status():
    """Show rejection information. Redirect non-REJECTED users away."""
    if current_user.account_status != AccountStatus.REJECTED:
        return redirect(_post_login_redirect())
    return render_template("auth/rejected_status.html")


# ── Password reset ────────────────────────────────────────────────────────────

@auth_bp.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit("5 per hour")
def forgot_password():
    sent = False
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if email and "@" in email:
            token = auth_service.create_password_reset_token(email)
            if token:
                _send_reset_email(email, token)
        # Always show the same confirmation (prevents email enumeration)
        sent = True
    return render_template("auth/forgot_password.html", sent=sent)


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token: str):
    error = None
    if request.method == "POST":
        password  = request.form.get("password", "")
        password2 = request.form.get("password2", "")
        if len(password) < 10:
            error = "Password must be at least 10 characters."
        elif password != password2:
            error = "Passwords do not match."
        else:
            ok = auth_service.consume_password_reset_token(token, password)
            if ok:
                flash("Your password has been reset. Please log in.", "success")
                return redirect(url_for("auth.login"))
            error = "This reset link is invalid or has expired."

    return render_template("auth/reset_password.html", token=token, error=error)


# ── Additional-campus faculty registration ────────────────────────────────────

@auth_bp.route("/register/faculty/additional", methods=["GET", "POST"])
@login_required
@limiter.limit("5 per hour")
def register_faculty_additional():
    """
    Additional-campus registration for an existing ACTIVE faculty account.
    The user must be logged in.  Their existing User record is reused —
    no new account is created.  Principal approval at the new campus is
    still required before a FACULTY role_appointment is granted there.
    """
    if current_user.account_status != AccountStatus.ACTIVE:
        flash("Only active accounts may register at an additional campus.", "warning")
        return redirect(_post_login_redirect())

    if request.method == "POST":
        unit_id     = request.form.get("unit_id", "").strip()
        employee_id = request.form.get("employee_id", "").strip().upper()
        campus_email= request.form.get("campus_email", "").strip().lower()

        if not unit_id or not employee_id or not campus_email or "@" not in campus_email:
            flash("Please fill in all required fields.", "danger")
            return render_template("auth/register_faculty_additional.html",
                                   units=_get_active_units(), form_data=request.form)

        session["otp_email"]        = campus_email
        session["otp_purpose"]      = OTPPurpose.FACULTY_REGISTRATION.value
        session["otp_unit_id"]      = unit_id
        session["additional_campus"]= True   # flag for verify_otp to use existing user

        try:
            auth_service.begin_additional_campus_registration(
                current_user, unit_id, employee_id, campus_email
            )
        except auth_service.RegistrationError:
            flash("We could not send the verification email. Please try again later.", "danger")
            return render_template("auth/register_faculty_additional.html",
                                   units=_get_active_units(), form_data=request.form)

        flash("If your details are in our records, a verification code has been sent to that email.", "info")
        return redirect(url_for("auth.verify_otp_additional"))

    return render_template("auth/register_faculty_additional.html",
                           units=_get_active_units(), form_data={})


@auth_bp.route("/verify-otp/additional", methods=["GET", "POST"])
@login_required
@limiter.limit("10 per minute")
def verify_otp_additional():
    """OTP verification for the additional-campus flow (existing logged-in user)."""
    campus_email = session.get("otp_email")
    if not campus_email or not session.get("additional_campus"):
        flash("No active additional-campus verification session.", "warning")
        return redirect(url_for("auth.register_faculty_additional"))

    if request.method == "POST":
        submitted = request.form.get("otp_code", "").strip()
        try:
            auth_service.verify_additional_campus_otp_code(
                current_user, campus_email, submitted
            )
            session.pop("otp_email",         None)
            session.pop("otp_purpose",        None)
            session.pop("otp_unit_id",        None)
            session.pop("additional_campus",  None)
            flash(
                "Additional campus verified. Your registration is now awaiting "
                "approval at the new campus.", "success"
            )
            return redirect(url_for("auth.approval_status_additional"))
        except auth_service.OTPError as exc:
            flash(str(exc), "danger")

    return render_template("auth/verify_otp.html",
                           email=campus_email, purpose=OTPPurpose.FACULTY_REGISTRATION.value)


@auth_bp.route("/approval-status/additional")
@login_required
def approval_status_additional():
    """Confirmation page after additional-campus OTP verification."""
    return render_template("auth/approval_status_additional.html")


# ── Principal invitation acceptance ──────────────────────────────────────────

@auth_bp.route("/accept-invitation/<token>", methods=["GET", "POST"])
def accept_principal_invitation(token: str):
    """
    Accept a Principal (or HOD) invitation.

    Flow:
      1. Validate the token against principal_invitations.
      2. The user must be logged in with ACTIVE status.
      3. The email on record for the invitation must match the user's email.
      4. On acceptance:
           - Mark invitation as ACCEPTED.
           - Create role_appointment for PRINCIPAL (or HOD) role.
           - Audit the action.
    """
    from ...models.principal_invitation import PrincipalInvitation, InvitationStatus  # noqa: PLC0415
    import hashlib as _hl  # noqa: PLC0415
    from ...services.rbac_service import create_appointment, RBACError  # noqa: PLC0415
    from ...services import audit_service as _audit  # noqa: PLC0415

    token_hash = _hl.sha256(token.encode()).hexdigest()
    invitation = PrincipalInvitation.query.filter_by(token_hash=token_hash).first()

    error = None
    if not invitation or not invitation.is_valid:
        error = "This invitation link is invalid or has expired."
        return render_template("auth/accept_invitation.html", error=error, invitation=None)

    if request.method == "POST":
        if not current_user.is_authenticated:
            flash("You must be logged in to accept an invitation.", "warning")
            return redirect(url_for("auth.login",
                                    next=url_for("auth.accept_principal_invitation", token=token)))

        if current_user.account_status != AccountStatus.ACTIVE:
            flash("Only active accounts can accept invitations.", "warning")
            return render_template("auth/accept_invitation.html",
                                   invitation=invitation, error=None)

        if current_user.email.lower() != invitation.invitee_email.lower():
            flash(
                "This invitation was sent to a different email address. "
                "Please log in with the correct account.", "danger",
            )
            return render_template("auth/accept_invitation.html",
                                   invitation=invitation, error=None)

        try:
            from datetime import datetime, timezone  # noqa: PLC0415
            now = datetime.now(timezone.utc)
            invitation.status      = InvitationStatus.ACCEPTED
            invitation.accepted_at = now
            invitation.accepted_by = current_user.id

            role_name = invitation.role or "PRINCIPAL"
            create_appointment(
                user_id       = current_user.id,
                role_name     = role_name,
                unit_id       = invitation.unit_id,
                appointed_by  = invitation.created_by,
                department_id = invitation.department_id,
                evidence      = f"Invitation token accepted; invitation_id={invitation.id}",
            )
            _audit.record(
                f"{role_name}_INVITATION_ACCEPTED",
                actor_id    = current_user.id,
                target_type = "PrincipalInvitation",
                target_id   = invitation.id,
                metadata    = {"unit_id": invitation.unit_id},
            )
            db.session.commit()
            flash(
                f"You have successfully accepted the {role_name} appointment. "
                "Welcome!",
                "success",
            )
            return redirect(url_for("auth.dashboard_redirect"))
        except RBACError as exc:
            db.session.rollback()
            flash(f"Could not process invitation: {exc}", "danger")
        except Exception as exc:
            db.session.rollback()
            flash(f"An error occurred: {exc}", "danger")

    return render_template("auth/accept_invitation.html",
                           invitation=invitation, error=error)


# ── Account lifecycle — deactivation (user-initiated, temporary) ───────────────

@auth_bp.route("/account/deactivate", methods=["GET", "POST"])
@login_required
def deactivate_account():
    """
    Temporary user-initiated deactivation.
    Re-authentication (password confirmation) is required.
    """
    from ...services import auth_service as _auth  # noqa: PLC0415

    if current_user.account_status != AccountStatus.ACTIVE:
        flash("Only active accounts can be deactivated.", "warning")
        return redirect(_post_login_redirect())

    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        try:
            _auth.authenticate_user(current_user.email, password)
        except _auth.AuthError:
            error = "Incorrect password."
            return render_template("auth/deactivate_account.html", error=error)

        try:
            current_user.account_status = AccountStatus.DEACTIVATED
            from ...services import audit_service as _audit  # noqa: PLC0415
            _audit.record(
                "ACCOUNT_DEACTIVATED",
                actor_id    = current_user.id,
                target_type = "User",
                target_id   = current_user.id,
                metadata    = {"reason": "User-initiated deactivation"},
            )
            db.session.commit()
            from flask_login import logout_user as _logout  # noqa: PLC0415
            _logout()
            flash("Your account has been deactivated.", "info")
            return redirect(url_for("public.landing"))
        except Exception as exc:
            db.session.rollback()
            flash(f"Error deactivating account: {exc}", "danger")

    return render_template("auth/deactivate_account.html", error=error)


# ── Account lifecycle — deletion request (DEFERRED to M11) ───────────────────
#
# Permanent account deletion has been deferred to Milestone 11 pending
# institutional policy approval and data-retention review.  The routes
# are kept as stubs so existing URLs don't 404, but they do not perform
# any deletion or state change.  The AccountDeletionRequest model and DB
# table are preserved for future use.
#
# See campusconnect-plan.md §R11 for the deferred-feature rationale.

@auth_bp.route("/account/delete", methods=["GET", "POST"])
@login_required
def request_deletion():
    """
    DEFERRED to M11 — permanent deletion not yet available.
    Renders a 'coming soon' notice; no deletion is performed.
    """
    flash(
        "Permanent account deletion is not yet available. "
        "If you need to deactivate your account temporarily, use Account Settings. "
        "Contact support if you have a specific concern.",
        "info",
    )
    return redirect(url_for("auth.dashboard_redirect"))


@auth_bp.route("/account/delete/cancel", methods=["POST"])
@login_required
def cancel_deletion():
    """DEFERRED to M11 — no-op stub; redirects to dashboard."""
    flash("No pending deletion request to cancel.", "info")
    return redirect(url_for("auth.dashboard_redirect"))


@auth_bp.route("/account/deletion-pending")
@login_required
def deletion_pending():
    """DEFERRED to M11 — no users should reach this page through the UI."""
    flash(
        "Permanent account deletion is not yet available.",
        "info",
    )
    return redirect(url_for("auth.dashboard_redirect"))


# ── Account lifecycle — admin suspension ──────────────────────────────────────

@auth_bp.route("/admin/suspend/<user_id>", methods=["POST"])
@login_required
def admin_suspend_user(user_id: str):
    """
    Admin-only: suspend a user account.
    Requires PLATFORM_MANAGE_MODERATION permission.
    """
    from ...services.rbac_service import user_has_permission  # noqa: PLC0415
    from ...services import audit_service as _audit  # noqa: PLC0415

    if not user_has_permission(current_user.id, "PLATFORM_MANAGE_MODERATION"):
        abort(403)

    target = User.query.get_or_404(user_id)
    reason = request.form.get("reason", "").strip() or None

    if target.account_status == AccountStatus.SUSPENDED:
        flash("Account is already suspended.", "info")
        return redirect(request.referrer or url_for("admin.dashboard"))

    try:
        target.account_status = AccountStatus.SUSPENDED
        _audit.record(
            "ACCOUNT_SUSPENDED",
            actor_id    = current_user.id,
            target_type = "User",
            target_id   = user_id,
            metadata    = {"reason": reason},
        )
        db.session.commit()
        flash(f"Account {target.email} suspended.", "success")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error suspending account: {exc}", "danger")

    return redirect(request.referrer or url_for("admin.dashboard"))


@auth_bp.route("/admin/unsuspend/<user_id>", methods=["POST"])
@login_required
def admin_unsuspend_user(user_id: str):
    """Admin-only: lift a suspension."""
    from ...services.rbac_service import user_has_permission  # noqa: PLC0415
    from ...services import audit_service as _audit  # noqa: PLC0415

    if not user_has_permission(current_user.id, "PLATFORM_MANAGE_MODERATION"):
        abort(403)

    target = User.query.get_or_404(user_id)

    if target.account_status != AccountStatus.SUSPENDED:
        flash("Account is not suspended.", "info")
        return redirect(request.referrer or url_for("admin.dashboard"))

    try:
        target.account_status = AccountStatus.ACTIVE
        _audit.record(
            "ACCOUNT_UNSUSPENDED",
            actor_id    = current_user.id,
            target_type = "User",
            target_id   = user_id,
        )
        db.session.commit()
        flash(f"Account {target.email} suspension lifted.", "success")
    except Exception as exc:
        db.session.rollback()
        flash(f"Error lifting suspension: {exc}", "danger")

    return redirect(request.referrer or url_for("admin.dashboard"))


# ── helpers ───────────────────────────────────────────────────────────────────

def _role_based_dashboard_redirect():
    """
    Redirect the current ACTIVE user to the most appropriate real dashboard
    for their highest-priority role.

    Priority order (highest first):
        PLATFORM_ADMIN → /admin/
        PRINCIPAL      → /principal/<unit_id>/dashboard
        HOD            → /hod/<unit_id>/<dept_id>/dashboard
        FACULTY        → /feed/<unit_id>/
        STUDENT        → /feed/<unit_id>/

    If the user holds no recognised appointments, renders the fallback
    placeholder (edge case — should not happen in normal operation).
    """
    from datetime import datetime, timezone  # noqa: PLC0415
    from ...models.rbac import Role, RoleAppointment, AppointmentStatus  # noqa: PLC0415

    now = datetime.now(timezone.utc)

    def _normalise(dt):
        if dt is not None and dt.tzinfo is None:
            from datetime import timezone as _tz  # noqa: PLC0415
            return dt.replace(tzinfo=_tz.utc)
        return dt

    def _active_appts(role_name: str):
        """Return active, non-expired appointments for the user at the given role."""
        role = Role.query.filter_by(name=role_name).first()
        if role is None:
            return []
        appts = (
            RoleAppointment.query
            .filter(
                RoleAppointment.user_id    == current_user.id,
                RoleAppointment.role_id    == role.id,
                RoleAppointment.status     == AppointmentStatus.ACTIVE,
                RoleAppointment.revoked_at.is_(None),
            )
            .all()
        )
        return [
            a for a in appts
            if (_normalise(a.effective_until) is None
                or _normalise(a.effective_until) > now)
        ]

    # 1. Platform Admin
    if _active_appts("PLATFORM_ADMIN"):
        return redirect(url_for("admin.dashboard"))

    # 2. Principal — take first active unit
    principal_appts = _active_appts("PRINCIPAL")
    if principal_appts:
        unit_id = principal_appts[0].unit_id
        return redirect(url_for("principal.dashboard", unit_id=unit_id))

    # 3. HOD — requires unit_id + department_id
    hod_appts = _active_appts("HOD")
    if hod_appts:
        appt = hod_appts[0]
        unit_id = appt.unit_id
        dept_id = appt.department_id
        if dept_id:
            return redirect(url_for("hod.dashboard", unit_id=unit_id, dept_id=dept_id))
        # HOD appointment lacks department_id — fall through to feed
        from ...models.institution import Department  # noqa: PLC0415
        dept = Department.query.filter_by(unit_id=unit_id, active=True).first()
        if dept:
            return redirect(url_for("hod.dashboard", unit_id=unit_id, dept_id=dept.id))

    # 4. Faculty
    faculty_appts = _active_appts("FACULTY")
    if faculty_appts:
        unit_id = faculty_appts[0].unit_id
        return redirect(url_for("dashboard.campus_dashboard", unit_id=unit_id))

    # 5. Student
    student_appts = _active_appts("STUDENT")
    if student_appts:
        unit_id = student_appts[0].unit_id
        return redirect(url_for("dashboard.campus_dashboard", unit_id=unit_id))

    # Fallback — user has no recognised active appointments
    return render_template("auth/dashboard_placeholder.html")


def _get_active_units():
    """Return InstitutionalUnit rows for active institutions (for dropdown)."""
    from ...models.institution import Institution, InstitutionStatus  # noqa: PLC0415
    return (
        InstitutionalUnit.query
        .join(Institution, InstitutionalUnit.institution_id == Institution.id)
        .filter(Institution.status == InstitutionStatus.ACTIVE)
        .order_by(Institution.name, InstitutionalUnit.name)
        .all()
    )


def _send_reset_email(email: str, token: str) -> None:
    """Send the password-reset link by email."""
    try:
        from flask_mail import Message   # type: ignore[import]
        from ...extensions import mail   # noqa: PLC0415
        reset_url = url_for("auth.reset_password", token=token, _external=True)
        msg = Message(
            subject    = "CampusConnect — Password Reset",
            recipients = [email],
            body       = (
                f"Click the link below to reset your password:\n\n{reset_url}\n\n"
                "This link expires in 1 hour and can only be used once.\n"
                "If you did not request a password reset, you can ignore this email."
            ),
            sender     = current_app.config.get("MAIL_DEFAULT_SENDER", "noreply@campusconnect.in"),
        )
        mail.send(msg)
    except Exception:
        pass   # Reset link delivery failure is silently ignored at route level
