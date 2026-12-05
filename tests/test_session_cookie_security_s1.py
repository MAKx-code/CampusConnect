"""
CampusConnect — tests/test_session_cookie_security_s1.py

Focused tests for S1 — Production session cookie security hardening.

Tests
─────
S1a — ProductionConfig carries SESSION_COOKIE_SECURE = True at class level.
S1b — ProductionConfig carries SESSION_COOKIE_HTTPONLY = True at class level.
S1c — A Flask app created with ProductionConfig has SESSION_COOKIE_SECURE True.
S1d — A Flask app created with ProductionConfig has SESSION_COOKIE_HTTPONLY True.
S1e — DevelopmentConfig does NOT set SESSION_COOKIE_SECURE (stays at Flask default False).
S1f — TestingConfig does NOT set SESSION_COOKIE_SECURE (stays at Flask default False).
S1g — DevelopmentConfig does NOT set SESSION_COOKIE_HTTPONLY explicitly (inherits BaseConfig).
S1h — ProductionConfig SESSION_COOKIE_SAMESITE is not overridden (stays at Flask default None,
       so Flask itself applies 'Lax').
S1i — ProductionConfig still raises RuntimeError when SECRET_KEY carries CHANGEME- prefix
       (existing guard not broken).
S1j — ProductionConfig still raises RuntimeError when OTP_PEPPER carries CHANGEME- prefix
       (existing guard not broken).
"""

from __future__ import annotations

import os
import pytest

from app.config import (
    BaseConfig,
    DevelopmentConfig,
    ProductionConfig,
    TestingConfig,
    config_by_name,
)


# ── S1a/S1b — Class-level attribute inspection ────────────────────────────────

class TestProductionConfigAttributes:

    def test_s1a_session_cookie_secure_is_true(self):
        """S1a — ProductionConfig.SESSION_COOKIE_SECURE is True at class level."""
        assert getattr(ProductionConfig, "SESSION_COOKIE_SECURE", None) is True, (
            "ProductionConfig must declare SESSION_COOKIE_SECURE = True"
        )

    def test_s1b_session_cookie_httponly_is_true(self):
        """S1b — ProductionConfig.SESSION_COOKIE_HTTPONLY is True at class level."""
        assert getattr(ProductionConfig, "SESSION_COOKIE_HTTPONLY", None) is True, (
            "ProductionConfig must declare SESSION_COOKIE_HTTPONLY = True"
        )

    def test_s1h_samesite_not_overridden(self):
        """S1h — ProductionConfig does not override SESSION_COOKIE_SAMESITE."""
        # It should NOT be set on ProductionConfig directly — Flask default ('Lax') is correct.
        assert "SESSION_COOKIE_SAMESITE" not in ProductionConfig.__dict__, (
            "SESSION_COOKIE_SAMESITE must not be explicitly set on ProductionConfig; "
            "Flask's 'Lax' default is correct."
        )


# ── S1c/S1d — Flask app integration ───────────────────────────────────────────

class TestProductionFlaskAppConfig:
    """
    Instantiate a minimal Flask app with ProductionConfig (requires real
    SECRET_KEY and OTP_PEPPER to pass the production guard).
    """

    @pytest.fixture(scope="class")
    def prod_app(self):
        """Create a Flask app with ProductionConfig using safe non-CHANGEME keys."""
        # Temporarily inject safe keys so the production guard passes.
        original_sk  = os.environ.get("SECRET_KEY")
        original_otp = os.environ.get("OTP_PEPPER")
        os.environ["SECRET_KEY"]  = "test-safe-secret-key-for-s1-verification"
        os.environ["OTP_PEPPER"]  = "test-safe-otp-pepper-for-s1-verification"
        try:
            from flask import Flask
            app = Flask(__name__)
            app.config.from_object(ProductionConfig())
            yield app
        finally:
            # Restore original env state
            if original_sk is None:
                os.environ.pop("SECRET_KEY", None)
            else:
                os.environ["SECRET_KEY"] = original_sk
            if original_otp is None:
                os.environ.pop("OTP_PEPPER", None)
            else:
                os.environ["OTP_PEPPER"] = original_otp

    def test_s1c_flask_app_has_secure_cookie(self, prod_app):
        """S1c — Flask app built with ProductionConfig reports SESSION_COOKIE_SECURE True."""
        assert prod_app.config["SESSION_COOKIE_SECURE"] is True, (
            "Flask app with ProductionConfig must have SESSION_COOKIE_SECURE True"
        )

    def test_s1d_flask_app_has_httponly_cookie(self, prod_app):
        """S1d — Flask app built with ProductionConfig reports SESSION_COOKIE_HTTPONLY True."""
        assert prod_app.config["SESSION_COOKIE_HTTPONLY"] is True, (
            "Flask app with ProductionConfig must have SESSION_COOKIE_HTTPONLY True"
        )


# ── S1e/S1f — Development and Testing configs unchanged ───────────────────────

class TestDevelopmentAndTestingUnchanged:

    def test_s1e_development_no_secure_cookie(self):
        """S1e — DevelopmentConfig does not set SESSION_COOKIE_SECURE."""
        # Must NOT be explicitly True on DevelopmentConfig or BaseConfig.
        assert "SESSION_COOKIE_SECURE" not in DevelopmentConfig.__dict__, (
            "DevelopmentConfig must not set SESSION_COOKIE_SECURE "
            "(would break localhost development)"
        )
        assert "SESSION_COOKIE_SECURE" not in BaseConfig.__dict__, (
            "BaseConfig must not set SESSION_COOKIE_SECURE "
            "(would break localhost and testing)"
        )

    def test_s1f_testing_no_secure_cookie(self):
        """S1f — TestingConfig does not set SESSION_COOKIE_SECURE."""
        assert "SESSION_COOKIE_SECURE" not in TestingConfig.__dict__, (
            "TestingConfig must not set SESSION_COOKIE_SECURE "
            "(would break automated test client)"
        )

    def test_s1g_base_config_no_httponly_override(self):
        """S1g — BaseConfig does not set SESSION_COOKIE_HTTPONLY (Flask default applies)."""
        assert "SESSION_COOKIE_HTTPONLY" not in BaseConfig.__dict__, (
            "BaseConfig must not set SESSION_COOKIE_HTTPONLY; "
            "Flask's True default is sufficient for dev/test"
        )

    def test_s1_config_by_name_production_entry(self):
        """config_by_name maps 'production' to ProductionConfig."""
        assert config_by_name["production"] is ProductionConfig

    def test_s1_config_by_name_development_entry(self):
        """config_by_name maps 'development' to DevelopmentConfig."""
        assert config_by_name["development"] is DevelopmentConfig

    def test_s1_config_by_name_testing_entry(self):
        """config_by_name maps 'testing' to TestingConfig."""
        assert config_by_name["testing"] is TestingConfig


# ── S1i/S1j — Existing production guards still intact ─────────────────────────

class TestExistingProductionGuardsIntact:

    def test_s1i_changeme_secret_key_raises(self):
        """S1i — ProductionConfig.__init__ raises RuntimeError for CHANGEME- SECRET_KEY."""
        original = os.environ.pop("SECRET_KEY", None)
        try:
            with pytest.raises(RuntimeError, match="SECRET_KEY"):
                ProductionConfig()
        finally:
            if original is not None:
                os.environ["SECRET_KEY"] = original

    def test_s1j_changeme_otp_pepper_raises(self):
        """S1j — ProductionConfig.__init__ raises RuntimeError for CHANGEME- OTP_PEPPER."""
        original_sk  = os.environ.get("SECRET_KEY")
        original_otp = os.environ.pop("OTP_PEPPER", None)
        os.environ["SECRET_KEY"] = "safe-key-for-s1j-test"
        try:
            with pytest.raises(RuntimeError, match="OTP_PEPPER"):
                ProductionConfig()
        finally:
            if original_sk is None:
                os.environ.pop("SECRET_KEY", None)
            else:
                os.environ["SECRET_KEY"] = original_sk
            if original_otp is not None:
                os.environ["OTP_PEPPER"] = original_otp

    def test_s1_safe_keys_do_not_raise(self):
        """Safe keys allow ProductionConfig to instantiate without error."""
        original_sk  = os.environ.get("SECRET_KEY")
        original_otp = os.environ.get("OTP_PEPPER")
        os.environ["SECRET_KEY"]  = "safe-production-key-abc123"
        os.environ["OTP_PEPPER"]  = "safe-production-otp-pepper-xyz789"
        try:
            cfg = ProductionConfig()  # must not raise
            assert cfg.SESSION_COOKIE_SECURE is True
            assert cfg.SESSION_COOKIE_HTTPONLY is True
        finally:
            if original_sk is None:
                os.environ.pop("SECRET_KEY", None)
            else:
                os.environ["SECRET_KEY"] = original_sk
            if original_otp is None:
                os.environ.pop("OTP_PEPPER", None)
            else:
                os.environ["OTP_PEPPER"] = original_otp
