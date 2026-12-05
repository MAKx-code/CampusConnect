"""CampusConnect — app/blueprints/mentorship/__init__.py"""
from flask import Blueprint

mentorship_bp = Blueprint("mentorship", __name__)

from . import routes  # noqa: E402, F401
