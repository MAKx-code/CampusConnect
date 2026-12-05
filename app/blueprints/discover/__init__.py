"""CampusConnect — discover blueprint."""
from flask import Blueprint

discover_bp = Blueprint("discover", __name__)

from . import routes  # noqa: E402, F401
