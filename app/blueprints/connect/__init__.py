"""CampusConnect — app/blueprints/connect/__init__.py"""
from flask import Blueprint

connect_bp = Blueprint("connect", __name__)

from . import routes  # noqa: E402, F401
