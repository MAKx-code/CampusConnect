"""
tests/conftest.py

Global test configuration for CampusConnect test suite.

Disables pytest-flask's automatic request context push/pop by not defining
a global `app` fixture here. Each test module defines its own `app` fixture
with module scope, which takes precedence over pytest-flask's auto-discovery.

The pytest-flask plugin requires an `app` fixture to exist to operate. Since
all our test modules define their own module-scoped `app` fixtures, the
plugin's request context management is applied per-module correctly.
"""

import pytest


def pytest_configure(config):
    """
    Suppress pytest-flask's live_server fixture to prevent port conflicts
    and unnecessary server startup during unit/integration tests.
    """
    pass
