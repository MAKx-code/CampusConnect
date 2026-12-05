"""CampusConnect — app/blueprints/opportunities/__init__.py"""
from flask import Blueprint

opportunities_bp = Blueprint("opportunities", __name__)

from . import routes  # noqa: E402, F401
