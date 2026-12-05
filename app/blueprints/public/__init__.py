"""
CampusConnect — blueprints/public/__init__.py

Public blueprint: landing page, offline fallback, and college discovery
(discovery pages are added in later milestones).
"""

from flask import Blueprint

public_bp = Blueprint(
    "public",
    __name__,
    template_folder="../../templates",
    url_prefix="",
)

from . import routes  # noqa: E402, F401
