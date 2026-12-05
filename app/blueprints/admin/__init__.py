"""CampusConnect — app/blueprints/admin/__init__.py"""

from flask import Blueprint

admin_bp = Blueprint("admin", __name__, template_folder="../../templates/admin")

from . import routes  # noqa: E402, F401 — must come after admin_bp is defined
