"""
CampusConnect — blueprints/public/routes.py

Routes served by the public blueprint (no authentication required).
"""

import os
from flask import render_template, send_from_directory, current_app, make_response, request, flash, redirect, url_for
from flask_login import current_user
from . import public_bp
from ...models.institution import Institution, InstitutionStatus
from ...models.college_request import CollegeRequest, CollegeRequestStatus
from ...services import institution_service
from ...extensions import db


@public_bp.route("/")
def landing():
    """
    Public landing page.

    Authenticated users are redirected to their role-appropriate dashboard
    via the existing auth.dashboard_redirect route, which handles all role
    routing (PLATFORM_ADMIN → admin, PRINCIPAL → principal, HOD → hod,
    FACULTY/STUDENT → dashboard.campus_dashboard).
    """
    if current_user.is_authenticated:
        return redirect(url_for("auth.dashboard_redirect"))
    return render_template("public/landing.html")


@public_bp.route("/offline.html")
def offline():
    """Offline fallback page served by the service worker."""
    return render_template("public/offline.html")


@public_bp.route("/sw.js")
def service_worker():
    """
    Serve the service worker from the application root path (/sw.js).

    The service worker script lives at app/static/js/sw.js, but a service
    worker can only control pages within its own path scope.  Registering
    from /static/js/ would restrict scope to /static/js/ unless the server
    returns Service-Worker-Allowed: / — which Flask's default static
    serving does not do.

    Serving via this route at /sw.js means the script origin is /, so the
    default scope (/) requires no special header.  We still include the
    Service-Worker-Allowed: / header explicitly for clarity and
    forward-compatibility.

    Plan reference: §13 PWA Architecture — service worker, Milestone 1 correction.
    """
    sw_path = os.path.join(current_app.static_folder, "js", "sw.js")
    with open(sw_path, "r", encoding="utf-8") as fh:
        content = fh.read()

    response = make_response(content)
    response.headers["Content-Type"] = "application/javascript; charset=utf-8"
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-store"  # SW must never be cached by HTTP cache
    return response


# ---------------------------------------------------------------------------
# College discovery
# ---------------------------------------------------------------------------

@public_bp.route("/colleges")
def colleges():
    """Public college discovery page — lists active institutions."""
    q = request.args.get("q", "").strip()
    query = Institution.query.filter_by(status=InstitutionStatus.ACTIVE)
    if q:
        query = query.filter(Institution.name.ilike(f"%{q}%"))
    active_colleges = query.order_by(Institution.name).all()
    return render_template("public/colleges.html", colleges=active_colleges, q=q)


@public_bp.route("/colleges/request", methods=["GET", "POST"])
def college_request():
    """Public college request form."""
    if request.method == "POST":
        institution_name  = request.form.get("institution_name", "").strip()
        requester_name    = request.form.get("requester_name", "").strip()
        requester_email   = request.form.get("requester_email", "").strip()

        errors = []
        if not institution_name:
            errors.append("Institution name is required.")
        if not requester_name:
            errors.append("Your name is required.")
        if not requester_email or "@" not in requester_email:
            errors.append("A valid email address is required.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template("public/college_request_form.html", form_data=request.form)

        try:
            institution_service.submit_college_request(
                institution_name=institution_name,
                requester_name=requester_name,
                requester_email=requester_email,
                institution_type=request.form.get("institution_type", "").strip() or None,
                official_website=request.form.get("official_website", "").strip() or None,
                address=request.form.get("address", "").strip() or None,
                city=request.form.get("city", "").strip() or None,
                state=request.form.get("state", "").strip() or None,
                country=request.form.get("country", "India").strip(),
                official_contact_email=request.form.get("official_contact_email", "").strip() or None,
                official_contact_phone=request.form.get("official_contact_phone", "").strip() or None,
                requester_phone=request.form.get("requester_phone", "").strip() or None,
                requester_designation=request.form.get("requester_designation", "").strip() or None,
                reason=request.form.get("reason", "").strip() or None,
            )
            db.session.commit()
            flash(
                "Your request has been submitted. We will review it and contact you shortly.",
                "success",
            )
            return redirect(url_for("public.college_request"))
        except Exception as exc:
            db.session.rollback()
            flash(f"Submission failed. Please try again. ({exc})", "danger")

    return render_template("public/college_request_form.html", form_data={})
