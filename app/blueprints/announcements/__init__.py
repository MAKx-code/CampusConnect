"""CampusConnect — app/blueprints/announcements/__init__.py"""
from flask import Blueprint

announcements_bp = Blueprint("announcements", __name__)

from . import routes  # noqa: E402, F401
