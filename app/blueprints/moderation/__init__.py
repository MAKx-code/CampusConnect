"""CampusConnect — app/blueprints/moderation/__init__.py"""
from flask import Blueprint

moderation_bp = Blueprint("moderation", __name__)

from . import routes  # noqa: E402, F401
