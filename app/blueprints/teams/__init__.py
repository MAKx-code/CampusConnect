"""CampusConnect — app/blueprints/teams/__init__.py"""

from flask import Blueprint

teams_bp = Blueprint("teams", __name__)

from . import routes  # noqa: E402, F401
