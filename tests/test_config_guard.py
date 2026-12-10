"""Production start-up guard: refuse public demo secrets when AGNIMARG_ENV=production."""
import pytest

import auth
import config_guard
import sentinel


def _defaults(monkeypatch, signing=True, auth_secret=True):
    monkeypatch.setattr(sentinel, "USING_DEFAULT_SIGNING_KEY", signing)
    monkeypatch.setattr(auth, "USING_DEFAULT_AUTH_SECRET", auth_secret)


def test_local_run_only_reports_problems(monkeypatch):
    monkeypatch.delenv("AGNIMARG_ENV", raising=False)
    _defaults(monkeypatch)
    assert config_guard.problems()
    config_guard.enforce()  # does not raise outside production


def test_production_refuses_default_signing_key(monkeypatch):
    monkeypatch.setenv("AGNIMARG_ENV", "production")
    monkeypatch.setenv("AGNIMARG_ALLOW_DEMO_USERS", "1")
    _defaults(monkeypatch, signing=True, auth_secret=False)
    with pytest.raises(RuntimeError, match="SIGNING_KEY"):
        config_guard.enforce()


def test_production_refuses_default_auth_secret(monkeypatch):
    monkeypatch.setenv("AGNIMARG_ENV", "production")
    monkeypatch.setenv("AGNIMARG_ALLOW_DEMO_USERS", "1")
    _defaults(monkeypatch, signing=False, auth_secret=True)
    with pytest.raises(RuntimeError, match="AUTH_SECRET"):
        config_guard.enforce()


def test_production_refuses_demo_users_unless_acknowledged(monkeypatch):
    monkeypatch.setenv("AGNIMARG_ENV", "production")
    monkeypatch.delenv("AGNIMARG_ALLOW_DEMO_USERS", raising=False)
    _defaults(monkeypatch, signing=False, auth_secret=False)
    with pytest.raises(RuntimeError, match="Demo users"):
        config_guard.enforce()
    monkeypatch.setenv("AGNIMARG_ALLOW_DEMO_USERS", "1")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@h/d")
    config_guard.enforce()


def test_production_requires_a_database(monkeypatch):
    monkeypatch.setenv("AGNIMARG_ENV", "production")
    monkeypatch.setenv("AGNIMARG_ALLOW_DEMO_USERS", "1")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    _defaults(monkeypatch, signing=False, auth_secret=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        config_guard.enforce()


def test_production_requires_login_for_simulate(monkeypatch):
    monkeypatch.setenv("AGNIMARG_ENV", "production")
    assert config_guard.simulate_requires_auth()
    monkeypatch.setenv("AGNIMARG_ENV", "development")
    monkeypatch.delenv("AGNIMARG_REQUIRE_AUTH_SIMULATE", raising=False)
    assert not config_guard.simulate_requires_auth()
