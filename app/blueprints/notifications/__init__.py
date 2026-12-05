"""CampusConnect — app/blueprints/notifications/__init__.py"""
from flask import Blueprint

notifications_bp = Blueprint("notifications", __name__)

from . import routes  # noqa: E402, F401
