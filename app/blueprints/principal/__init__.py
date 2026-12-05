"""CampusConnect — app/blueprints/principal/__init__.py"""

from flask import Blueprint

principal_bp = Blueprint("principal", __name__)

from . import routes  # noqa: E402, F401
