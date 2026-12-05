"""CampusConnect — app/blueprints/messages/__init__.py"""
from flask import Blueprint

messages_bp = Blueprint("messages", __name__)

from . import routes  # noqa: E402, F401
