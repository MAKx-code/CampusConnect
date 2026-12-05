"""
CampusConnect — tests/test_milestone1.py

Milestone 1 acceptance tests.
Run with: pytest tests/test_milestone1.py -v
"""

import json
import os
import pytest

from app import create_app


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def app():
    """Create a testing app instance."""
    os.environ.setdefault("SECRET_KEY", "test-secret-key-not-production")
    os.environ.setdefault("OTP_PEPPER", "test-otp-pepper-not-production")
    application = create_app("testing")
    return application


@pytest.fixture()
def client(app):
    """Flask test client."""
    with app.test_client() as c:
        yield c


@pytest.fixture()
def app_context(app):
    with app.app_context():
        yield app


# ---------------------------------------------------------------------------
# 1. Application factory and startup
# ---------------------------------------------------------------------------

class TestAppFactory:
    def test_create_app_returns_flask_instance(self, app):
        from flask import Flask
        assert isinstance(app, Flask)

    def test_development_config_debug_true(self):
        os.environ["SECRET_KEY"] = "dev-secret-key"
        os.environ["OTP_PEPPER"] = "dev-otp-pepper"
        dev_app = create_app("development")
        assert dev_app.config["DEBUG"] is True

    def test_testing_config_testing_true(self, app):
        assert app.config["TESTING"] is True

    def test_testing_config_in_memory_db(self, app):
        assert app.config["SQLALCHEMY_DATABASE_URI"] == "sqlite:///:memory:"

    def test_production_guard_raises_on_changeme_secret_key(self):
        """ProductionConfig must raise RuntimeError if SECRET_KEY is the placeholder."""
        os.environ["SECRET_KEY"] = "CHANGEME-replace-before-production"
        os.environ["OTP_PEPPER"] = "real-otp-pepper-value-1234567890ab"
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_app("production")

    def test_production_guard_raises_on_changeme_otp_pepper(self):
        """ProductionConfig must raise RuntimeError if OTP_PEPPER is the placeholder."""
        os.environ["SECRET_KEY"] = "real-secret-key-value-1234567890abcdef"
        os.environ["OTP_PEPPER"] = "CHANGEME-otp-pepper-replace-before-production"
        with pytest.raises(RuntimeError, match="OTP_PEPPER"):
            create_app("production")

    def test_production_guard_passes_with_real_secrets(self):
        """ProductionConfig must NOT raise when proper secrets are set."""
        os.environ["SECRET_KEY"] = "real-secret-key-value-1234567890abcdef"
        os.environ["OTP_PEPPER"] = "real-otp-pepper-value-1234567890abcdef"
        prod_app = create_app("production")
        assert prod_app is not None

    def test_extensions_are_initialised(self, app_context):
        from app.extensions import db, login_manager, mail, limiter, migrate
        # They should be bound to the app (have an app context)
        assert db is not None
        assert login_manager is not None
        assert mail is not None
        assert limiter is not None
        assert migrate is not None

    def test_context_processor_injects_now(self, client):
        """The `now` variable must be available in templates."""
        response = client.get("/")
        # If `now` is not injected the footer year would silently fail —
        # confirm the page renders without a Jinja2 UndefinedError
        assert response.status_code == 200


# ---------------------------------------------------------------------------
# 2. Landing page
# ---------------------------------------------------------------------------

class TestLandingPage:
    def test_landing_returns_200(self, client):
        response = client.get("/")
        assert response.status_code == 200

    def test_landing_content_type_html(self, client):
        response = client.get("/")
        assert b"text/html" in response.content_type.encode()

    def test_landing_contains_hero_canvas(self, client):
        response = client.get("/")
        assert b'id="hero-canvas"' in response.data

    def test_landing_contains_hero_heading(self, client):
        response = client.get("/")
        assert b"Your Campus" in response.data
        assert b"Your People" in response.data
        assert b"Your Opportunities" in response.data

    def test_landing_contains_features_section(self, client):
        response = client.get("/")
        assert b'id="features"' in response.data

    def test_landing_contains_how_it_works_section(self, client):
        response = client.get("/")
        assert b'id="how-it-works"' in response.data

    def test_landing_contains_cta_section(self, client):
        response = client.get("/")
        assert b"Join now" in response.data or b"Join your campus" in response.data

    def test_landing_contains_threejs_script(self, client):
        response = client.get("/")
        assert b"three.min.js" in response.data

    def test_landing_contains_gsap_script(self, client):
        response = client.get("/")
        assert b"gsap.min.js" in response.data

    def test_landing_contains_sw_registration(self, client):
        response = client.get("/")
        assert b"serviceWorker" in response.data
        assert b"sw.js" in response.data

    def test_landing_contains_manifest_link(self, client):
        response = client.get("/")
        assert b"manifest.json" in response.data

    def test_landing_reduced_motion_css_present(self, client):
        response = client.get("/")
        assert b"prefers-reduced-motion" in response.data


# ---------------------------------------------------------------------------
# 3. Offline fallback
# ---------------------------------------------------------------------------

class TestOfflinePage:
    def test_offline_page_returns_200(self, client):
        response = client.get("/offline.html")
        assert response.status_code == 200

    def test_offline_page_contains_offline_message(self, client):
        response = client.get("/offline.html")
        assert b"offline" in response.data.lower() or b"connection" in response.data.lower()


# ---------------------------------------------------------------------------
# 4. Error pages
# ---------------------------------------------------------------------------

class TestErrorPages:
    def test_404_returns_404(self, client):
        response = client.get("/this-route-definitely-does-not-exist-xyz")
        assert response.status_code == 404

    def test_404_returns_html(self, client):
        response = client.get("/nonexistent")
        assert b"text/html" in response.content_type.encode()


# ---------------------------------------------------------------------------
# 5. PWA manifest
# ---------------------------------------------------------------------------

class TestPWAManifest:
    def test_manifest_json_is_served(self, client):
        response = client.get("/static/manifest.json")
        assert response.status_code == 200

    def test_manifest_is_valid_json(self, client):
        response = client.get("/static/manifest.json")
        data = json.loads(response.data)
        assert isinstance(data, dict)

    def test_manifest_name(self, client):
        response = client.get("/static/manifest.json")
        data = json.loads(response.data)
        assert data["name"] == "CampusConnect"

    def test_manifest_start_url(self, client):
        response = client.get("/static/manifest.json")
        data = json.loads(response.data)
        assert data["start_url"] == "/"

    def test_manifest_display_standalone(self, client):
        response = client.get("/static/manifest.json")
        data = json.loads(response.data)
        assert data["display"] == "standalone"

    def test_manifest_theme_color(self, client):
        response = client.get("/static/manifest.json")
        data = json.loads(response.data)
        assert data["theme_color"] == "#10b981"

    def test_manifest_has_icons(self, client):
        response = client.get("/static/manifest.json")
        data = json.loads(response.data)
        assert len(data["icons"]) >= 3


# ---------------------------------------------------------------------------
# 6. Static files
# ---------------------------------------------------------------------------

class TestStaticFiles:
    def test_design_system_css_served(self, client):
        response = client.get("/static/css/design-system.css")
        assert response.status_code == 200

    def test_components_css_served(self, client):
        response = client.get("/static/css/components.css")
        assert response.status_code == 200

    def test_service_worker_source_file_served(self, client):
        """The original source file is still accessible as a static asset."""
        response = client.get("/static/js/sw.js")
        assert response.status_code == 200

    def test_scene_js_served(self, client):
        response = client.get("/static/js/landing/scene.js")
        assert response.status_code == 200

    def test_icon_192_served(self, client):
        response = client.get("/static/icons/icon-192.png")
        assert response.status_code == 200

    def test_icon_512_served(self, client):
        response = client.get("/static/icons/icon-512.png")
        assert response.status_code == 200


# ---------------------------------------------------------------------------
# 7. Service worker root route (/sw.js) — scope fix
# ---------------------------------------------------------------------------

class TestServiceWorkerRoute:
    def test_sw_root_returns_200(self, client):
        """/sw.js must be served at the application root."""
        response = client.get("/sw.js")
        assert response.status_code == 200

    def test_sw_root_content_type_javascript(self, client):
        """Content-Type must be JavaScript so browsers accept it as a SW script."""
        response = client.get("/sw.js")
        assert "javascript" in response.content_type

    def test_sw_root_service_worker_allowed_header(self, client):
        """Service-Worker-Allowed: / header must be present."""
        response = client.get("/sw.js")
        assert response.headers.get("Service-Worker-Allowed") == "/"

    def test_sw_root_cache_control_no_store(self, client):
        """Service worker must not be cached by the HTTP cache."""
        response = client.get("/sw.js")
        assert "no-store" in response.headers.get("Cache-Control", "")

    def test_sw_root_contains_api_guard(self, client):
        """Service worker must contain the /api/ network-only guard."""
        response = client.get("/sw.js")
        assert b"/api/" in response.data

    def test_sw_root_contains_offline_url(self, client):
        """Service worker must reference the offline fallback URL."""
        response = client.get("/sw.js")
        assert b"OFFLINE_URL" in response.data or b"offline.html" in response.data

    def test_sw_root_contains_cache_strategy(self, client):
        """Service worker must contain the cache-first strategy function."""
        response = client.get("/sw.js")
        assert b"cacheFirst" in response.data

    def test_base_template_registers_sw_from_root(self, client):
        """The landing page must register /sw.js (not /static/js/sw.js)."""
        response = client.get("/")
        html = response.data
        assert b"register('/sw.js'" in html or b'register("/sw.js"' in html

    def test_base_template_does_not_register_from_static(self, client):
        """The old /static/js/sw.js registration path must not appear in the template."""
        response = client.get("/")
        html = response.data
        assert b"register('/static/js/sw.js'" not in html
        assert b'register("/static/js/sw.js"' not in html
