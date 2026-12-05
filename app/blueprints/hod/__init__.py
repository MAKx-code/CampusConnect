"""CampusConnect — app/blueprints/hod/__init__.py"""
from flask import Blueprint

hod_bp = Blueprint("hod", __name__)

from . import routes  # noqa: E402, F401
